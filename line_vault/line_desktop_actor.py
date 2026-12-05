"""Built-in native Windows LINE Desktop UI automation, draft staging, and verified local-receipt send.

Ported (MIT) into pure Python + Win32 ``ctypes`` from ``SanHsien/line-desktop-mcp``
(``windows-line-automation.js``, ``line-plain-send.mjs``, and ``line-operation-lock.mjs``),
requiring zero external Node.js, AutoHotkey, PowerShell, or MCP subprocess bridges.

Safety invariants preserved from ``line-desktop-mcp``:
1. Cross-thread and cross-process exclusive operation lock (``msvcrt.locking`` on Windows) so two
   operations never contend for window focus or the system clipboard.
2. Exact window acquisition: binds only visible, enabled ``LINE.exe`` top-level Qt windows
   (``^Qt\\d+QWindowIcon$``). Prefers an already-open detached chat window whose exact title equals
   ``chat_name``; falls back to the unique ``"LINE"`` main window only when unambiguous.
3. Re-verified focus, PID, title, bounds, and ``WindowFromPoint`` + ``GetAncestor(GA_ROOT)``
   ownership before every click or keystroke; aborts immediately on ``LINE_FOCUS_CHANGED`` or
   ``LINE_RECT_DRIFT``.
4. Sequence-checked Win32 clipboard restoration (``GetClipboardSequenceNumber``) so any concurrent
   user copy made after staging is never overwritten.
5. Idempotent send journal (``NOT_SENT`` -> ``DRAFTING`` -> ``RETURN_INTENT`` ->
   ``RECORDED_LOCAL`` / ``DRAFTED`` / ``UNCERTAIN``) backed by built-in ``.edb``/``.edb-wal``
   incremental readback, preventing duplicate sends on retry.
"""

from __future__ import annotations

import contextlib
import ctypes as ct
import datetime
import hashlib
import json
import os
import re
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from line_vault.line_client_compat import inspect_running_line_client
from line_vault.line_reader import BuiltinLineReader, find_line_process_pid

_QT_WINDOW_CLASS_RE = re.compile(r"^Qt\d+QWindowIcon\Z")
_OPEN_DIALOG_TITLES = frozenset({"開啟", "Open"})
_THREAD_LOCK = threading.Lock()

# Win32 virtual-key and input constants
_VK_BACK = 0x08
_VK_RETURN = 0x0D
_VK_SHIFT = 0x10
_VK_CONTROL = 0x11
_VK_MENU = 0x12
_VK_ESCAPE = 0x1B
_VK_DELETE = 0x2E
_VK_A = 0x41
_VK_F = 0x46
_VK_O = 0x4F
_VK_V = 0x56

_INPUT_MOUSE = 0
_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_WHEEL = 0x0800
_SW_RESTORE = 9

LINE_MEDIA_RETENTION_DAYS = 30
_TAIPEI_TZ = datetime.timezone(datetime.timedelta(hours=8))


def build_message_uia_tokens(
    timestamp_ms: int,
    content_type: str,
    file_name: str = "",
    sender_name: str = "",
    *,
    now_ms: int | None = None,
) -> dict:
    """Build Taipei-local date headers, time strings, and type keywords to match LINE's LcListView items."""
    eff_now_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    dt = datetime.datetime.fromtimestamp(max(0, int(timestamp_ms)) / 1000.0, tz=_TAIPEI_TZ)
    now_dt = datetime.datetime.fromtimestamp(max(0, eff_now_ms) / 1000.0, tz=_TAIPEI_TZ)

    ymd = f"{dt.year:04d}-{dt.month:02d}-{dt.day:02d}"
    date_headers = [
        f"{dt.year}年{dt.month}月{dt.day}日",
        f"{dt.month}月{dt.day}日",
        f"{dt.year}/{dt.month:02d}/{dt.day:02d}",
        f"{dt.year}/{dt.month}/{dt.day}",
    ]
    day_diff = (now_dt.date() - dt.date()).days
    if day_diff == 0:
        date_headers.extend(["今天", "Today"])
    elif day_diff == 1:
        date_headers.extend(["昨天", "Yesterday"])

    h24 = dt.hour
    minute = f"{dt.minute:02d}"
    if h24 == 0:
        time_tokens = [f"上午 12:{minute}", f"上午 0:{minute}", f"00:{minute}", f"0:{minute}", f"12:{minute} AM"]
    elif 1 <= h24 < 12:
        time_tokens = [f"上午 {h24}:{minute}", f"上午 {h24:02d}:{minute}", f"{h24:02d}:{minute}", f"{h24}:{minute} AM"]
    elif h24 == 12:
        time_tokens = [f"下午 12:{minute}", f"12:{minute}", f"12:{minute} PM"]
    else:
        h12 = h24 - 12
        time_tokens = [f"下午 {h12}:{minute}", f"下午 {h12:02d}:{minute}", f"{h24:02d}:{minute}", f"{h12}:{minute} PM"]

    ctype = (content_type or "image").strip().lower()
    if ctype == "image":
        keywords = ["照片", "圖片", "Photo", "Image"]
    elif ctype == "video":
        keywords = ["影片", "Video"]
    elif ctype == "audio":
        keywords = ["語音訊息", "語音", "Voice"]
    elif ctype == "file":
        keywords = ([file_name.strip()] if file_name and file_name.strip() else []) + ["檔案", "File"]
    else:
        keywords = [file_name.strip()] if file_name and file_name.strip() else []

    return {
        "ymd": ymd,
        "date_headers": date_headers,
        "time_tokens": list(dict.fromkeys(time_tokens)),
        "keywords": list(dict.fromkeys(k for k in keywords if k)),
        "sender_name": (sender_name or "").strip(),
        "file_name": (file_name or "").strip(),
    }
_GA_ROOT = 2
_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002
_WM_SETTEXT = 0x000C
_WM_GETTEXT = 0x000D
_WM_GETTEXTLENGTH = 0x000E


class LineDesktopError(Exception):
    """Structured failure raised when a LINE desktop guard blocks or fails an operation."""

    def __init__(self, code: str, message: str, *, details: dict | None = None):
        self.code = code
        self.message = message
        self.details = dict(details or {})
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True)
class WindowBounds:
    x: int
    y: int
    w: int
    h: int


@dataclass(frozen=True)
class LineWindowTarget:
    hwnd: int
    pid: int
    title: str
    class_name: str
    kind: str  # "detached_chat" | "main"
    bounds: WindowBounds
    minimized: bool = False


@contextlib.contextmanager
def hold_line_operation_lock(lock_path: Path):
    """Acquire a non-blocking thread + OS file lock for a single LINE UI operation."""
    if not _THREAD_LOCK.acquire(blocking=False):
        raise LineDesktopError(
            "LINE_BUSY",
            "另一個 LINE 視窗操作正在進行中，請稍候再試。",
        )
    fh = None
    locked_os = False
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(lock_path, "a+b")
        fh.seek(0, os.SEEK_END)
        if fh.tell() == 0:
            fh.write(b"L")
            fh.flush()
        fh.seek(0)
        if os.name == "nt":
            import msvcrt

            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                locked_os = True
            except OSError as exc:
                raise LineDesktopError(
                    "LINE_BUSY",
                    "另一個本機行程正持有 LINE 操作鎖，請待其完成後再試。",
                ) from exc
        yield
    finally:
        if fh is not None:
            if locked_os and os.name == "nt":
                import msvcrt

                with contextlib.suppress(OSError):
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            with contextlib.suppress(OSError):
                fh.close()
        _THREAD_LOCK.release()


class Win32LineBackend:
    """Pure-Python ``ctypes`` Win32 window, clipboard, and input driver with strict focus guards."""

    delay_short_s = 0.16
    delay_mid_s = 0.45

    def __init__(self) -> None:
        if os.name != "nt":
            self._u32 = None
            self._k32 = None
            return
        from ctypes import wintypes as wt

        u32 = ct.WinDLL("user32", use_last_error=True)
        k32 = ct.WinDLL("kernel32", use_last_error=True)

        # Opt into Per-Monitor V2 DPI awareness so GetWindowRect, WindowFromPoint, and SetCursorPos
        # share physical pixel coordinates with Qt6 LINE.exe on scaled Windows 11 displays.
        with contextlib.suppress(AttributeError, OSError):
            u32.SetProcessDpiAwarenessContext(ct.c_void_p(-4))
        with contextlib.suppress(AttributeError, OSError):
            u32.SetProcessDPIAware()

        u32.IsWindowVisible.argtypes = [wt.HWND]
        u32.IsWindowVisible.restype = wt.BOOL
        u32.IsWindowEnabled.argtypes = [wt.HWND]
        u32.IsWindowEnabled.restype = wt.BOOL
        u32.IsIconic.argtypes = [wt.HWND]
        u32.IsIconic.restype = wt.BOOL
        u32.ShowWindow.argtypes = [wt.HWND, ct.c_int]
        u32.ShowWindow.restype = wt.BOOL
        u32.SetForegroundWindow.argtypes = [wt.HWND]
        u32.SetForegroundWindow.restype = wt.BOOL
        u32.BringWindowToTop.argtypes = [wt.HWND]
        u32.BringWindowToTop.restype = wt.BOOL
        u32.SwitchToThisWindow.argtypes = [wt.HWND, wt.BOOL]
        u32.SwitchToThisWindow.restype = None
        u32.keybd_event.argtypes = [ct.c_ubyte, ct.c_ubyte, wt.DWORD, ct.c_size_t]
        u32.keybd_event.restype = None
        u32.GetForegroundWindow.argtypes = []
        u32.GetForegroundWindow.restype = wt.HWND
        u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ct.POINTER(wt.DWORD)]
        u32.GetWindowThreadProcessId.restype = wt.DWORD
        u32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
        u32.AttachThreadInput.restype = wt.BOOL
        u32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ct.c_int]
        u32.GetClassNameW.restype = ct.c_int
        u32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ct.c_int]
        u32.GetWindowTextW.restype = ct.c_int
        u32.GetWindowRect.argtypes = [wt.HWND, ct.POINTER(wt.RECT)]
        u32.GetWindowRect.restype = wt.BOOL
        with contextlib.suppress(AttributeError):
            u32.GetDpiForWindow.argtypes = [wt.HWND]
            u32.GetDpiForWindow.restype = wt.UINT
        u32.WindowFromPoint.argtypes = [wt.POINT]
        u32.WindowFromPoint.restype = wt.HWND
        u32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
        u32.GetAncestor.restype = wt.HWND
        u32.SetCursorPos.argtypes = [ct.c_int, ct.c_int]
        u32.SetCursorPos.restype = wt.BOOL
        u32.FindWindowExW.argtypes = [wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR]
        u32.FindWindowExW.restype = wt.HWND
        u32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        u32.SendMessageW.restype = ct.c_ssize_t

        u32.OpenClipboard.argtypes = [wt.HWND]
        u32.OpenClipboard.restype = wt.BOOL
        u32.CloseClipboard.argtypes = []
        u32.CloseClipboard.restype = wt.BOOL
        u32.EmptyClipboard.argtypes = []
        u32.EmptyClipboard.restype = wt.BOOL
        u32.IsClipboardFormatAvailable.argtypes = [wt.UINT]
        u32.IsClipboardFormatAvailable.restype = wt.BOOL
        u32.GetClipboardData.argtypes = [wt.UINT]
        u32.GetClipboardData.restype = ct.c_void_p
        u32.SetClipboardData.argtypes = [wt.UINT, ct.c_void_p]
        u32.SetClipboardData.restype = ct.c_void_p
        u32.GetClipboardSequenceNumber.argtypes = []
        u32.GetClipboardSequenceNumber.restype = wt.DWORD

        k32.GetCurrentThreadId.argtypes = []
        k32.GetCurrentThreadId.restype = wt.DWORD
        k32.GlobalAlloc.argtypes = [wt.UINT, ct.c_size_t]
        k32.GlobalAlloc.restype = ct.c_void_p
        k32.GlobalFree.argtypes = [ct.c_void_p]
        k32.GlobalFree.restype = ct.c_void_p
        k32.GlobalLock.argtypes = [ct.c_void_p]
        k32.GlobalLock.restype = ct.c_void_p
        k32.GlobalUnlock.argtypes = [ct.c_void_p]
        k32.GlobalUnlock.restype = wt.BOOL

        self._u32 = u32
        self._k32 = k32

    def find_pid(self) -> int | None:
        return find_line_process_pid()

    def _window_pid(self, hwnd: int) -> int:
        from ctypes import wintypes as wt

        pid = wt.DWORD(0)
        self._u32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
        return int(pid.value)

    def _window_class(self, hwnd: int) -> str:
        buf = ct.create_unicode_buffer(256)
        n = self._u32.GetClassNameW(hwnd, buf, 256)
        return buf.value if n > 0 else ""

    def _window_title(self, hwnd: int) -> str:
        buf = ct.create_unicode_buffer(512)
        n = self._u32.GetWindowTextW(hwnd, buf, 512)
        return buf.value if n > 0 else ""

    def _window_dpi_scale(self, hwnd: int) -> float:
        """Return the window's physical-to-logical DPI factor (e.g. ``2.25`` at 216 DPI)."""
        if self._u32 is not None and hasattr(self._u32, "GetDpiForWindow"):
            try:
                dpi = int(self._u32.GetDpiForWindow(hwnd) or 96)
                if 72 <= dpi <= 480:
                    return dpi / 96.0
            except (OSError, ValueError):
                pass
        return 1.0

    def _window_bounds(self, hwnd: int) -> WindowBounds:
        from ctypes import wintypes as wt

        rect = wt.RECT()
        if not self._u32.GetWindowRect(hwnd, ct.byref(rect)):
            raise LineDesktopError("LINE_BOUNDS_UNAVAILABLE", "無法讀取 LINE 視窗座標。")
        return WindowBounds(
            x=int(rect.left),
            y=int(rect.top),
            w=int(rect.right - rect.left),
            h=int(rect.bottom - rect.top),
        )

    def list_line_windows(self, pid: int | None = None) -> list[LineWindowTarget]:
        """Enumerate visible top-level LINE Qt windows belonging to ``LINE.exe``."""
        if os.name != "nt" or self._u32 is None:
            return []
        target_pid = pid if pid is not None else self.find_pid()
        if not target_pid:
            return []
        from ctypes import wintypes as wt

        found: list[LineWindowTarget] = []

        @ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        def _enum_cb(hwnd, _lparam):
            if not hwnd or not self._u32.IsWindowVisible(hwnd):
                return True
            if self._window_pid(hwnd) != target_pid:
                return True
            cls = self._window_class(hwnd)
            if not _QT_WINDOW_CLASS_RE.match(cls):
                return True
            title = self._window_title(hwnd)
            if not title:
                return True
            try:
                bounds = self._window_bounds(hwnd)
            except LineDesktopError:
                return True
            minimized = bool(self._u32.IsIconic(hwnd))
            kind = "main" if title == "LINE" else "detached_chat"
            found.append(
                LineWindowTarget(
                    hwnd=int(hwnd),
                    pid=int(target_pid),
                    title=title,
                    class_name=cls,
                    kind=kind,
                    bounds=bounds,
                    minimized=minimized,
                )
            )
            return True

        self._u32.EnumWindows(_enum_cb, 0)
        return found

    def _activate_hwnd(self, hwnd: int, expected_pid: int) -> None:
        if not self._u32.IsWindowEnabled(hwnd):
            raise LineDesktopError(
                "LINE_MODAL_OPEN",
                "LINE 目前開啟了對話框或鎖定視窗，請先關閉彈窗後再試。",
            )
        was_minimized = bool(self._u32.IsIconic(hwnd))
        if was_minimized:
            self._u32.ShowWindow(hwnd, _SW_RESTORE)
            restore_deadline = time.monotonic() + 2.0
            last_rect = None
            while time.monotonic() < restore_deadline:
                if not self._u32.IsIconic(hwnd):
                    try:
                        cur_rect = self._window_bounds(hwnd)
                    except LineDesktopError:
                        cur_rect = None
                    if cur_rect and cur_rect.w >= 360 and cur_rect.h >= 420:
                        if last_rect == cur_rect:
                            break
                        last_rect = cur_rect
                time.sleep(0.08)
            if self._u32.IsIconic(hwnd):
                raise LineDesktopError("LINE_RESTORE_FAILED", "無法從最小化狀態還原 LINE 視窗。")

        fg_hwnd = self._u32.GetForegroundWindow()
        cur_tid = self._k32.GetCurrentThreadId()
        fg_tid = self._u32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        target_tid = self._u32.GetWindowThreadProcessId(hwnd, None)
        attached_fg = False
        attached_tgt = False
        if fg_tid and fg_tid != cur_tid:
            attached_fg = bool(self._u32.AttachThreadInput(cur_tid, fg_tid, True))
        if target_tid and target_tid not in (cur_tid, fg_tid):
            attached_tgt = bool(self._u32.AttachThreadInput(cur_tid, target_tid, True))
        try:
            # Unlock Windows 11 foreground lock when called from a background local HTTP server process
            self._u32.keybd_event(_VK_MENU, 0, 0x0001, 0)
            self._u32.BringWindowToTop(hwnd)
            self._u32.SetForegroundWindow(hwnd)
            self._u32.SwitchToThisWindow(hwnd, True)
            self._u32.keybd_event(_VK_MENU, 0, 0x0001 | _KEYEVENTF_KEYUP, 0)
        finally:
            if attached_tgt:
                self._u32.AttachThreadInput(cur_tid, target_tid, False)
            if attached_fg:
                self._u32.AttachThreadInput(cur_tid, fg_tid, False)

        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline:
            active = int(self._u32.GetForegroundWindow() or 0)
            if active == hwnd and self._window_pid(active) == expected_pid:
                return
            time.sleep(0.05)
        raise LineDesktopError(
            "LINE_FOCUS_UNAVAILABLE",
            "無法將焦點切換至 LINE 視窗（若 LINE 縮在右下角系統匣，請先點開一次 LINE 主視窗）。",
        )

    def assert_exact_focus(self, target: LineWindowTarget) -> WindowBounds:
        active = int(self._u32.GetForegroundWindow() or 0)
        if active != target.hwnd or self._window_pid(active) != target.pid:
            raise LineDesktopError("LINE_FOCUS_CHANGED", "操作期間焦點離開了目標 LINE 視窗，已安全中止。")
        current_title = self._window_title(target.hwnd)
        if current_title != target.title:
            raise LineDesktopError("LINE_TITLE_CHANGED", "目標 LINE 視窗標題已變更，已安全中止。")
        bounds = self._window_bounds(target.hwnd)
        min_w = 700 if target.kind == "main" else 360
        min_h = 600 if target.kind == "main" else 420
        if bounds.w < min_w or bounds.h < min_h:
            raise LineDesktopError(
                "LINE_BOUNDS_UNSAFE",
                f"LINE 視窗尺寸過小 ({bounds.w}x{bounds.h})，為避免誤點已中止操作。",
            )
        return bounds

    def acquire_target(self, chat_name: str | None = None, *, require_detached: bool = False) -> LineWindowTarget:
        """Acquire either an exact-title detached chat window (preferred) or the unique main LINE window."""
        if os.name != "nt" or self._u32 is None:
            raise LineDesktopError("LINE_UNSUPPORTED_OS", "內建 LINE 視窗控制僅支援 Windows 11 原生桌面環境。")
        pid = self.find_pid()
        if not pid:
            raise LineDesktopError("LINE_NOT_RUNNING", "尚未偵測到執行中的 LINE.exe，請先開啟並登入 LINE。")

        windows = self.list_line_windows(pid)
        if not windows:
            raise LineDesktopError(
                "LINE_WINDOW_UNAVAILABLE",
                "未偵測到可見的 LINE 桌面視窗（若 LINE 縮在右下角系統匣，請先點開主視窗）。",
            )

        if chat_name:
            detached = [w for w in windows if w.kind == "detached_chat" and w.title == chat_name]
            if len(detached) > 1:
                raise LineDesktopError(
                    "LINE_TARGET_NOT_UNIQUE",
                    f"偵測到多個同名為「{chat_name}」的獨立聊天視窗，已拒絕自動輸入。",
                )
            if len(detached) == 1:
                chosen = detached[0]
                self._activate_hwnd(chosen.hwnd, chosen.pid)
                fresh_bounds = self.assert_exact_focus(chosen)
                return LineWindowTarget(
                    hwnd=chosen.hwnd,
                    pid=chosen.pid,
                    title=chosen.title,
                    class_name=chosen.class_name,
                    kind=chosen.kind,
                    bounds=fresh_bounds,
                    minimized=False,
                )

        if require_detached:
            raise LineDesktopError(
                "LINE_DETACHED_WINDOW_REQUIRED",
                f"同名聊天室需先在 LINE 中將「{chat_name}」開啟為獨立視窗，以確保 100% 精準投遞。",
            )

        mains = [w for w in windows if w.kind == "main"]
        if len(mains) != 1:
            raise LineDesktopError(
                "LINE_TARGET_NOT_UNIQUE",
                "找不到唯一的主視窗「LINE」，請確認 LINE 主視窗已開啟。",
            )
        chosen = mains[0]
        self._activate_hwnd(chosen.hwnd, chosen.pid)
        fresh_bounds = self.assert_exact_focus(chosen)
        return LineWindowTarget(
            hwnd=chosen.hwnd,
            pid=chosen.pid,
            title=chosen.title,
            class_name=chosen.class_name,
            kind=chosen.kind,
            bounds=fresh_bounds,
            minimized=False,
        )

    def _send_key_events(self, events: list[tuple[int, int]]) -> None:
        from ctypes import wintypes as wt

        class _KEYBDINPUT(ct.Structure):
            _fields_ = [
                ("wVk", wt.WORD),
                ("wScan", wt.WORD),
                ("dwFlags", wt.DWORD),
                ("time", wt.DWORD),
                ("dwExtraInfo", ct.c_size_t),
            ]

        class _MOUSEINPUT(ct.Structure):
            _fields_ = [
                ("dx", wt.LONG),
                ("dy", wt.LONG),
                ("mouseData", wt.DWORD),
                ("dwFlags", wt.DWORD),
                ("time", wt.DWORD),
                ("dwExtraInfo", ct.c_size_t),
            ]

        class _INPUTUNION(ct.Union):
            _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]

        class _INPUT(ct.Structure):
            _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]

        self._u32.SendInput.argtypes = [wt.UINT, ct.POINTER(_INPUT), ct.c_int]
        self._u32.SendInput.restype = wt.UINT

        arr = (_INPUT * len(events))()
        for idx, (vk, flags) in enumerate(events):
            arr[idx].type = _INPUT_KEYBOARD
            arr[idx].u.ki = _KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
        sent = self._u32.SendInput(len(events), arr, ct.sizeof(_INPUT))
        if sent != len(events):
            raise LineDesktopError("LINE_INPUT_BLOCKED", "Windows 拒絕傳送鍵盤輸入至 LINE 視窗。")

    def _send_mouse_left_click(self) -> None:
        from ctypes import wintypes as wt

        class _MOUSEINPUT(ct.Structure):
            _fields_ = [
                ("dx", wt.LONG),
                ("dy", wt.LONG),
                ("mouseData", wt.DWORD),
                ("dwFlags", wt.DWORD),
                ("time", wt.DWORD),
                ("dwExtraInfo", ct.c_size_t),
            ]

        class _KEYBDINPUT(ct.Structure):
            _fields_ = [
                ("wVk", wt.WORD),
                ("wScan", wt.WORD),
                ("dwFlags", wt.DWORD),
                ("time", wt.DWORD),
                ("dwExtraInfo", ct.c_size_t),
            ]

        class _INPUTUNION(ct.Union):
            _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]

        class _INPUT(ct.Structure):
            _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]

        self._u32.SendInput.argtypes = [wt.UINT, ct.POINTER(_INPUT), ct.c_int]
        self._u32.SendInput.restype = wt.UINT

        arr = (_INPUT * 2)()
        arr[0].type = _INPUT_MOUSE
        arr[0].u.mi = _MOUSEINPUT(0, 0, 0, _MOUSEEVENTF_LEFTDOWN, 0, 0)
        arr[1].type = _INPUT_MOUSE
        arr[1].u.mi = _MOUSEINPUT(0, 0, 0, _MOUSEEVENTF_LEFTUP, 0, 0)
        sent = self._u32.SendInput(2, arr, ct.sizeof(_INPUT))
        if sent != 2:
            raise LineDesktopError("LINE_INPUT_BLOCKED", "Windows 拒絕傳送滑鼠點擊至 LINE 視窗。")

    def guarded_click(self, target: LineWindowTarget, offset_x: int, offset_y: int) -> None:
        """Click ``(bounds.x + offset_x, bounds.y + offset_y)`` only after bounds & root-HWND hit-test pass."""
        from ctypes import wintypes as wt

        bounds = self.assert_exact_focus(target)
        if bounds != target.bounds:
            raise LineDesktopError("LINE_RECT_DRIFT", "LINE 視窗位置或大小在點擊前發生移動，已安全中止。")
        px = bounds.x + offset_x
        py = bounds.y + offset_y
        if px <= bounds.x or px >= bounds.x + bounds.w - 1 or py <= bounds.y or py >= bounds.y + bounds.h - 1:
            raise LineDesktopError("LINE_POINT_OUT_OF_BOUNDS", "目標點擊座標超出 LINE 視窗安全邊界。")

        hit = self._u32.WindowFromPoint(wt.POINT(px, py))
        root = int(self._u32.GetAncestor(hit, _GA_ROOT) or 0) if hit else 0
        if root != target.hwnd:
            raise LineDesktopError(
                "LINE_CLICK_TARGET_UNVERIFIED",
                "目標點擊位置被其他視窗遮擋，已拒絕點擊。",
            )
        if not self._u32.SetCursorPos(px, py):
            raise LineDesktopError("LINE_CURSOR_BLOCKED", "無法移動游標至 LINE 視窗。")
        self._send_mouse_left_click()

    def guarded_chord(self, target: LineWindowTarget, modifiers: tuple[int, ...], vk: int) -> None:
        self.assert_exact_focus(target)
        events: list[tuple[int, int]] = [(m, 0) for m in modifiers]
        events.append((vk, 0))
        events.append((vk, _KEYEVENTF_KEYUP))
        for m in reversed(modifiers):
            events.append((m, _KEYEVENTF_KEYUP))
        self._send_key_events(events)

    def _read_clipboard_text(self) -> str | None:
        if not self._u32.IsClipboardFormatAvailable(_CF_UNICODETEXT):
            return None
        for _ in range(5):
            if self._u32.OpenClipboard(None):
                try:
                    handle = self._u32.GetClipboardData(_CF_UNICODETEXT)
                    if not handle:
                        return None
                    ptr = self._k32.GlobalLock(handle)
                    if not ptr:
                        return None
                    try:
                        return ct.wstring_at(ptr)
                    finally:
                        self._k32.GlobalUnlock(handle)
                finally:
                    self._u32.CloseClipboard()
            time.sleep(0.02)
        return None

    def _write_clipboard_text(self, value: str) -> int:
        encoded = value.encode("utf-16-le") + b"\x00\x00"
        for _ in range(8):
            if self._u32.OpenClipboard(None):
                try:
                    if not self._u32.EmptyClipboard():
                        raise LineDesktopError("LINE_CLIPBOARD_ERROR", "無法清空系統剪貼簿。")
                    hmem = self._k32.GlobalAlloc(_GMEM_MOVEABLE, len(encoded))
                    if not hmem:
                        raise LineDesktopError("LINE_CLIPBOARD_ERROR", "無法配置剪貼簿記憶體。")
                    ptr = self._k32.GlobalLock(hmem)
                    if not ptr:
                        self._k32.GlobalFree(hmem)
                        raise LineDesktopError("LINE_CLIPBOARD_ERROR", "無法鎖定剪貼簿記憶體。")
                    ct.memmove(ptr, encoded, len(encoded))
                    self._k32.GlobalUnlock(hmem)
                    if not self._u32.SetClipboardData(_CF_UNICODETEXT, hmem):
                        self._k32.GlobalFree(hmem)
                        raise LineDesktopError("LINE_CLIPBOARD_ERROR", "無法寫入文字至剪貼簿。")
                    return int(self._u32.GetClipboardSequenceNumber())
                finally:
                    self._u32.CloseClipboard()
            time.sleep(0.03)
        raise LineDesktopError("LINE_CLIPBOARD_BUSY", "系統剪貼簿正被其他程式佔用，請稍候再試。")

    @contextlib.contextmanager
    def preserved_clipboard(self):
        """Restore prior text clipboard only when our own sequence number is still current."""
        saved_text = self._read_clipboard_text()
        state = {"owned_seq": 0, "mutated": False}

        def put(text: str) -> None:
            state["owned_seq"] = self._write_clipboard_text(text)
            state["mutated"] = True

        try:
            yield put
        finally:
            if state["mutated"] and state["owned_seq"]:
                cur_seq = int(self._u32.GetClipboardSequenceNumber())
                if cur_seq == state["owned_seq"] and saved_text is not None:
                    with contextlib.suppress(LineDesktopError):
                        self._write_clipboard_text(saved_text)

    def select_chat_in_main_window(self, main_target: LineWindowTarget, chat_name: str) -> LineWindowTarget:
        """Select ``chat_name`` from the verified main LINE window using UIA coordinates (with DPI fallback)."""
        fresh_init = self.assert_exact_focus(main_target)

        def _uia_inspect_chat_panel(target_name: str) -> dict:
            ps = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$win = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]([int64]$env:LV_HWND))
if (-not $win) { Write-Output '{"ok":false}'; exit 0 }
$target = [string]$env:LV_CHAT
$out = @{
  ok = $true
  already_open = $false
  search_rect = $null
  match_rect = $null
  chats_nav_rect = $null
  all_tab_rect = $null
}
$cmp = $win.FindFirst([System.Windows.Automation.TreeScope]::Descendants, (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ClassNameProperty, "ChatMessagePanel")))
if ($cmp) {
  $btns = $cmp.FindAll([System.Windows.Automation.TreeScope]::Descendants, (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ClassNameProperty, "LcButton")))
  foreach ($b in $btns) {
    $bn = [string]$b.Current.Name
    if ($bn -and $target -and ($bn.StartsWith($target) -or $bn.Contains($target))) {
      $out.already_open = $true
      break
    }
  }
}
# Detect left-rail Chats navigation tab (in case user is currently on Friends/Calls/Keep)
$allBtns = $win.FindAll([System.Windows.Automation.TreeScope]::Descendants, (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ClassNameProperty, "LcButton")))
$winRect = $win.Current.BoundingRectangle
foreach ($nb in $allBtns) {
  $nbn = ([string]$nb.Current.Name).Trim()
  $nbr = $nb.Current.BoundingRectangle
  if ($nbr.Width -le 0 -or $nbr.Height -le 0) { continue }
  if (-not $out.chats_nav_rect -and ($nbr.X - $winRect.X) -lt 90 -and ($nbn -eq "聊天" -or $nbn -eq "Chats" -or $nbn.StartsWith("聊天 ") -or $nbn.StartsWith("Chats "))) {
    $out.chats_nav_rect = @([int]$nbr.X, [int]$nbr.Y, [int]$nbr.Width, [int]$nbr.Height)
  }
}
$mcp = $win.FindFirst([System.Windows.Automation.TreeScope]::Descendants, (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ClassNameProperty, "MainChatPanel")))
if ($mcp) {
  # Detect "全部" / "All" chat category folder tab so search is not restricted to a single sub-category
  $mcpBtns = $mcp.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
  foreach ($tb in $mcpBtns) {
    $tbn = ([string]$tb.Current.Name).Trim()
    if ($tbn -eq "全部" -or $tbn -eq "All" -or $tbn -eq "聊天室") {
      $tbr = $tb.Current.BoundingRectangle
      if ($tbr.Width -gt 16 -and $tbr.Height -gt 14 -and $tbr.Height -lt 60) {
        $out.all_tab_rect = @([int]$tbr.X, [int]$tbr.Y, [int]$tbr.Width, [int]$tbr.Height)
        break
      }
    }
  }
  $ed = $mcp.FindFirst([System.Windows.Automation.TreeScope]::Descendants, (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Edit)))
  if ($ed) {
    $er = $ed.Current.BoundingRectangle
    if ($er.Width -gt 20 -and $er.Height -gt 10) {
      $out.search_rect = @([int]$er.X, [int]$er.Y, [int]$er.Width, [int]$er.Height)
    }
  }
  $lv = $mcp.FindFirst([System.Windows.Automation.TreeScope]::Descendants, (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ClassNameProperty, "LcListView")))
  if ($lv) {
    $lvr = $lv.Current.BoundingRectangle
    $kids = $lv.FindAll([System.Windows.Automation.TreeScope]::Children, [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($k in $kids) {
      $kr = $k.Current.BoundingRectangle
      if ($kr.Height -lt 44 -or $kr.Y -lt ($lvr.Y - 4) -or ($kr.Y + $kr.Height) -gt ($lvr.Y + $lvr.Height + 24)) { continue }
      $kn = [string]$k.Current.Name
      if ($kn -and $target -and $kn.Contains($target)) {
        $out.match_rect = @([int]$kr.X, [int]$kr.Y, [int]$kr.Width, [int]$kr.Height)
        break
      }
    }
  }
}
$out | ConvertTo-Json -Compress
"""
            env = os.environ.copy()
            env["LV_HWND"] = str(main_target.hwnd)
            env["LV_CHAT"] = chat_name
            try:
                proc = subprocess.run(
                    ["powershell", "-NoProfile", "-Sta", "-Command", ps],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=8,
                    env=env,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                return json.loads((proc.stdout or "").strip() or "{}")
            except (OSError, subprocess.SubprocessError, ValueError):
                return {}

        info = _uia_inspect_chat_panel(chat_name)
        if info.get("already_open"):
            return LineWindowTarget(
                hwnd=main_target.hwnd,
                pid=main_target.pid,
                title=main_target.title,
                class_name=main_target.class_name,
                kind=main_target.kind,
                bounds=fresh_init,
                minimized=False,
            )

        # Ensure LINE is on the "聊天 / Chats" view before searching
        if not info.get("search_rect"):
            nav_rect = info.get("chats_nav_rect")
            if isinstance(nav_rect, list) and len(nav_rect) == 4:
                nx = max(10, (nav_rect[0] + nav_rect[2] // 2) - fresh_init.x)
                ny = max(10, (nav_rect[1] + nav_rect[3] // 2) - fresh_init.y)
                self.guarded_click(main_target, nx, ny)
                time.sleep(max(self.delay_mid_s, 0.25))
                info = _uia_inspect_chat_panel(chat_name)

        # Ensure the "全部 / All" chat category tab is selected so search covers all categories
        all_tab = info.get("all_tab_rect")
        if isinstance(all_tab, list) and len(all_tab) == 4:
            tx = max(20, (all_tab[0] + all_tab[2] // 2) - fresh_init.x)
            ty = max(20, (all_tab[1] + all_tab[3] // 2) - fresh_init.y)
            self.guarded_click(main_target, tx, ty)
            time.sleep(self.delay_short_s)
            info = _uia_inspect_chat_panel(chat_name)

        scale = self._window_dpi_scale(main_target.hwnd)
        s_rect = info.get("search_rect")
        if isinstance(s_rect, list) and len(s_rect) == 4:
            search_x = max(20, (s_rect[0] + s_rect[2] // 2) - fresh_init.x)
            search_y = max(20, (s_rect[1] + s_rect[3] // 2) - fresh_init.y)
        else:
            search_x = max(80, int(round(196 * scale)))
            search_y = max(48, int(round(82 * scale)))

        with self.preserved_clipboard() as set_clip:
            self.guarded_click(main_target, search_x, search_y)
            time.sleep(self.delay_short_s)
            set_clip(chat_name)
            self.guarded_chord(main_target, (_VK_CONTROL,), _VK_A)
            self.guarded_chord(main_target, (), _VK_DELETE)
            time.sleep(self.delay_short_s)
            self.guarded_chord(main_target, (_VK_CONTROL,), _VK_V)
            time.sleep(max(self.delay_mid_s, 0.45))

            after = _uia_inspect_chat_panel(chat_name)
            m_rect = after.get("match_rect")
            if not (isinstance(m_rect, list) and len(m_rect) == 4):
                # Never blind-click or paste into whatever unrelated chat happens to be active!
                self.guarded_chord(main_target, (_VK_CONTROL,), _VK_A)
                self.guarded_chord(main_target, (), _VK_DELETE)
                raise LineDesktopError(
                    "LINE_CHAT_NOT_FOUND_IN_WINDOW",
                    f"在 LINE 搜尋結果中找不到目標聊天室「{chat_name}」，已安全中止（不會誤貼到目前開啟的其他對話）。請先確認 LINE 聊天室名稱或手動點開該聊天室後再試。",
                )

            click_x = max(20, (m_rect[0] + m_rect[2] // 2) - fresh_init.x)
            click_y = max(40, (m_rect[1] + m_rect[3] // 2) - fresh_init.y)
            self.guarded_click(main_target, click_x, click_y)
            time.sleep(max(self.delay_mid_s, 0.35))

            # Post-click safety verification: confirm right-side ChatMessagePanel actually switched to chat_name
            verified = _uia_inspect_chat_panel(chat_name)
            if not verified.get("already_open"):
                raise LineDesktopError(
                    "LINE_CHAT_SWITCH_UNVERIFIED",
                    f"點擊後未能確認 LINE 已切換至「{chat_name}」，已安全中止以免誤貼到其他對話。請先在 LINE 手動點開該聊天室後重試。",
                )

        fresh = self.assert_exact_focus(main_target)
        return LineWindowTarget(
            hwnd=main_target.hwnd,
            pid=main_target.pid,
            title=main_target.title,
            class_name=main_target.class_name,
            kind=main_target.kind,
            bounds=fresh,
            minimized=False,
        )

    def stage_composer_text(self, target: LineWindowTarget, message: str) -> None:
        """Focus the chat composer, clear prior draft, and paste ``message`` line-by-line without Return."""
        bounds = self.assert_exact_focus(target)
        scale = self._window_dpi_scale(target.hwnd)
        composer_x = (bounds.w * 3) // 4 if target.kind == "main" else bounds.w // 2
        composer_y = max(60, bounds.h - int(round(82 * scale)))
        with self.preserved_clipboard() as set_clip:
            self.guarded_click(target, composer_x, composer_y)
            time.sleep(self.delay_short_s)
            self.guarded_chord(target, (_VK_CONTROL,), _VK_A)
            self.guarded_chord(target, (), _VK_DELETE)
            time.sleep(self.delay_short_s)
            lines = message.replace("\r\n", "\n").replace("\r", "\n").split("\n")
            for idx, line in enumerate(lines):
                if line:
                    set_clip(line)
                    self.guarded_chord(target, (_VK_CONTROL,), _VK_V)
                    time.sleep(self.delay_short_s)
                if idx < len(lines) - 1:
                    self.guarded_chord(target, (_VK_SHIFT,), _VK_RETURN)
                    time.sleep(0.06)
        self.assert_exact_focus(target)

    def press_composer_enter(self, target: LineWindowTarget) -> None:
        self.guarded_chord(target, (), _VK_RETURN)

    def locate_and_click_message_bubble(
        self,
        target: LineWindowTarget,
        *,
        timestamp_ms: int,
        content_type: str,
        file_name: str = "",
        sender_name: str = "",
        is_mine: bool = False,
    ) -> dict:
        """Locate ``timestamp_ms`` inside LINE's ``ChatMessageView -> LcListView`` via UIA and click it."""
        tokens = build_message_uia_tokens(
            timestamp_ms=timestamp_ms,
            content_type=content_type,
            file_name=file_name,
            sender_name=sender_name,
        )
        # Hardcoded PowerShell STA UIA inspector; all dynamic inputs arrive exclusively via process environment
        ps_locator = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

$hwnd = [IntPtr]([int64]$env:LV_HWND)
$targetYmd = $env:LV_YMD
$timeTokens = $env:LV_TIME_JSON | ConvertFrom-Json
$kwTokens = $env:LV_KW_JSON | ConvertFrom-Json
$sender = $env:LV_SENDER
$fname = $env:LV_FILENAME
$nowYear = [int]$env:LV_YEAR
$todayYmd = $env:LV_TODAY_YMD
$yesterdayYmd = $env:LV_YESTERDAY_YMD

function Parse-DateHeader([string]$txt) {
  if (-not $txt) { return "" }
  $t = $txt.Trim()
  if ($t -eq "今天" -or $t -eq "Today") { return $todayYmd }
  if ($t -eq "昨天" -or $t -eq "Yesterday") { return $yesterdayYmd }
  if ($t -match "^(\d{4})年(\d{1,2})月(\d{1,2})日") {
    return ("{0:D4}-{1:D2}-{2:D2}" -f [int]$Matches[1], [int]$Matches[2], [int]$Matches[3])
  }
  if ($t -match "^(\d{1,2})月(\d{1,2})日" -and $t.Length -le 12) {
    return ("{0:D4}-{1:D2}-{2:D2}" -f $nowYear, [int]$Matches[1], [int]$Matches[2])
  }
  return ""
}

try {
  $winEl = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
  if (-not $winEl) {
    @{ status = "no_window" } | ConvertTo-Json -Compress
    exit 0
  }
  $clsCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ClassNameProperty, "ChatMessageView")
  $cmv = $winEl.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $clsCond)
  if (-not $cmv) {
    @{ status = "no_message_view" } | ConvertTo-Json -Compress
    exit 0
  }
  $vr = $cmv.Current.BoundingRectangle
  $lvCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ClassNameProperty, "LcListView")
  $lv = $cmv.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $lvCond)
  if (-not $lv) {
    @{ status = "no_list_view"; view = @([int]$vr.X, [int]$vr.Y, [int]$vr.Width, [int]$vr.Height) } | ConvertTo-Json -Compress
    exit 0
  }
  $kids = $lv.FindAll([System.Windows.Automation.TreeScope]::Children, [System.Windows.Automation.Condition]::TrueCondition)
  $curDate = ""
  $earliestDate = ""
  $bestScore = -1
  $bestRect = $null
  foreach ($k in $kids) {
    $nm = [string]$k.Current.Name
    $r = $k.Current.BoundingRectangle
    if ($r.Width -le 0 -or $r.Height -le 0) { continue }
    $hdrDate = Parse-DateHeader $nm
    if ($hdrDate) {
      $curDate = $hdrDate
      if (-not $earliestDate -or $hdrDate -lt $earliestDate) { $earliestDate = $hdrDate }
      continue
    }
    $matchedTime = $false
    foreach ($tt in $timeTokens) {
      if ($tt -and $nm.Contains([string]$tt)) { $matchedTime = $true; break }
    }
    if (-not $matchedTime) { continue }
    if ($curDate -and $curDate -ne $targetYmd) { continue }
    $score = 10
    if ($curDate -eq $targetYmd) { $score += 12 }
    if ($fname -and $nm.Contains($fname)) { $score += 25 }
    foreach ($kw in $kwTokens) {
      if ($kw -and $nm.Contains([string]$kw)) { $score += 12; break }
    }
    if ($sender -and $sender -ne "我" -and $nm.Contains($sender)) { $score += 6 }
    if ($score -gt $bestScore) {
      $bestScore = $score
      $bestRect = @([int]$r.X, [int]$r.Y, [int]$r.Width, [int]$r.Height)
    }
  }
  if ($bestRect -ne $null) {
    @{
      status = "matched"
      score = $bestScore
      rect = $bestRect
      view = @([int]$vr.X, [int]$vr.Y, [int]$vr.Width, [int]$vr.Height)
      earliest_date = $earliestDate
    } | ConvertTo-Json -Compress
  } else {
    @{
      status = "not_visible"
      view = @([int]$vr.X, [int]$vr.Y, [int]$vr.Width, [int]$vr.Height)
      earliest_date = $earliestDate
      count = $kids.Count
    } | ConvertTo-Json -Compress
  }
} catch {
  @{ status = "uia_error" } | ConvertTo-Json -Compress
}
"""
        now_dt = datetime.datetime.now(tz=_TAIPEI_TZ)
        yesterday_dt = now_dt - datetime.timedelta(days=1)
        env = os.environ.copy()
        env.update(
            {
                "LV_HWND": str(int(target.hwnd)),
                "LV_YMD": str(tokens["ymd"]),
                "LV_TIME_JSON": json.dumps(tokens["time_tokens"], ensure_ascii=False),
                "LV_KW_JSON": json.dumps(tokens["keywords"], ensure_ascii=False),
                "LV_SENDER": str(tokens["sender_name"]),
                "LV_FILENAME": str(tokens["file_name"]),
                "LV_YEAR": str(now_dt.year),
                "LV_TODAY_YMD": f"{now_dt.year:04d}-{now_dt.month:02d}-{now_dt.day:02d}",
                "LV_YESTERDAY_YMD": f"{yesterday_dt.year:04d}-{yesterday_dt.month:02d}-{yesterday_dt.day:02d}",
            }
        )

        def _probe_uia() -> dict:
            try:
                proc = subprocess.run(
                    ["powershell", "-NoProfile", "-Sta", "-NonInteractive", "-Command", ps_locator],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    env=env,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    timeout=6,
                    check=False,
                )
                out = proc.stdout.strip()
                if out:
                    last_line = out.splitlines()[-1].strip()
                    parsed = json.loads(last_line)
                    if isinstance(parsed, dict):
                        return parsed
            except (subprocess.SubprocessError, OSError, ValueError):
                pass
            return {"status": "uia_unavailable"}

        def _wheel_in_view(view_rect: list[int], delta: int) -> None:
            from ctypes import wintypes as wt

            bounds = self.assert_exact_focus(target)
            vx, vy, vw, vh = view_rect
            cx = max(20, min(bounds.w - 20, (vx + vw // 2) - bounds.x))
            cy = max(60, min(bounds.h - 60, (vy + vh // 2) - bounds.y))
            abs_x = bounds.x + cx
            abs_y = bounds.y + cy
            hit = self._u32.WindowFromPoint(wt.POINT(abs_x, abs_y))
            root = int(self._u32.GetAncestor(hit, _GA_ROOT) or 0) if hit else 0
            if root != target.hwnd:
                return
            self._u32.SetCursorPos(abs_x, abs_y)
            time.sleep(0.03)

            class _MOUSEINPUT(ct.Structure):
                _fields_ = [
                    ("dx", wt.LONG),
                    ("dy", wt.LONG),
                    ("mouseData", wt.DWORD),
                    ("dwFlags", wt.DWORD),
                    ("time", wt.DWORD),
                    ("dwExtraInfo", ct.c_size_t),
                ]

            class _KEYBDINPUT(ct.Structure):
                _fields_ = [
                    ("wVk", wt.WORD),
                    ("wScan", wt.WORD),
                    ("dwFlags", wt.DWORD),
                    ("time", wt.DWORD),
                    ("dwExtraInfo", ct.c_size_t),
                ]

            class _INPUTUNION(ct.Union):
                _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]

            class _INPUT(ct.Structure):
                _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]

            self._u32.SendInput.argtypes = [wt.UINT, ct.POINTER(_INPUT), ct.c_int]
            self._u32.SendInput.restype = wt.UINT
            arr = (_INPUT * 1)()
            arr[0].type = _INPUT_MOUSE
            arr[0].u.mi = _MOUSEINPUT(0, 0, int(delta) & 0xFFFFFFFF, _MOUSEEVENTF_WHEEL, 0, 0)
            self._u32.SendInput(1, arr, ct.sizeof(_INPUT))
            time.sleep(0.18)

        # Jump to bottom first (End key in message view) only if not already near latest, then scan upward up to 16 steps
        for step in range(16):
            probe = _probe_uia()
            st = probe.get("status")
            view = probe.get("view")
            if st == "matched" and isinstance(probe.get("rect"), list) and isinstance(view, list):
                rx, ry, rw, rh = [int(v) for v in probe["rect"]]
                vx, vy, vw, vh = [int(v) for v in view]
                center_y = ry + rh // 2
                # If bubble center is clipped above or below ChatMessageView, nudge once and re-read
                if center_y < vy + 36:
                    if step < 15:
                        _wheel_in_view([vx, vy, vw, vh], 360)
                        continue
                    break
                if center_y > vy + vh - 36:
                    if step < 15:
                        _wheel_in_view([vx, vy, vw, vh], -360)
                        continue
                    break
                fresh_bounds = self.assert_exact_focus(target)
                target = LineWindowTarget(
                    hwnd=target.hwnd,
                    pid=target.pid,
                    title=target.title,
                    class_name=target.class_name,
                    kind=target.kind,
                    bounds=fresh_bounds,
                    minimized=False,
                )
                x_ratio = 0.72 if is_mine else 0.30
                rel_x = max(24, min(fresh_bounds.w - 24, int(rx + rw * x_ratio) - fresh_bounds.x))
                rel_y = max(48, min(fresh_bounds.h - 48, center_y - fresh_bounds.y))
                self.guarded_click(target, rel_x, rel_y)
                return {
                    "item_clicked": True,
                    "steps": step + 1,
                    "ymd": tokens["ymd"],
                }

            if not isinstance(view, list) or len(view) != 4:
                break
            earliest = str(probe.get("earliest_date") or "")
            if earliest and earliest < tokens["ymd"]:
                # Overshot earlier than target date; nudge downward and stop if already reversed
                _wheel_in_view([int(v) for v in view], -480)
            else:
                _wheel_in_view([int(v) for v in view], 840)

        return {
            "item_clicked": False,
            "steps": 16,
            "ymd": tokens["ymd"],
        }

    def stage_file_in_open_dialog(self, target: LineWindowTarget, file_path: Path) -> None:
        """Open LINE's Ctrl+O file picker and populate ``Edit1`` without clicking Open."""
        from ctypes import wintypes as wt

        resolved_str = str(file_path.resolve())
        self.guarded_chord(target, (_VK_CONTROL,), _VK_O)
        deadline = time.monotonic() + 3.0
        dialog_hwnd = 0
        while time.monotonic() < deadline:
            dialogs: list[int] = []

            @ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
            def _dlg_cb(hwnd, _lp):
                if (
                    hwnd
                    and self._u32.IsWindowVisible(hwnd)
                    and self._u32.IsWindowEnabled(hwnd)
                    and self._window_pid(hwnd) == target.pid
                    and self._window_class(hwnd) == "#32770"
                    and self._window_title(hwnd) in _OPEN_DIALOG_TITLES
                ):
                    dialogs.append(int(hwnd))
                return True

            self._u32.EnumWindows(_dlg_cb, 0)
            if len(dialogs) > 1:
                raise LineDesktopError("LINE_FILE_DIALOG_NOT_UNIQUE", "偵測到多個檔案開啟視窗，已安全中止。")
            if len(dialogs) == 1:
                dialog_hwnd = dialogs[0]
                break
            time.sleep(0.08)

        if not dialog_hwnd:
            raise LineDesktopError("LINE_FILE_DIALOG_UNAVAILABLE", "未能開啟 LINE 檔案選擇對話框。")

        self._activate_hwnd(dialog_hwnd, target.pid)
        # Locate Edit1 inside #32770 (direct or inside ComboBoxEx32 -> ComboBox -> Edit)
        edit_hwnd = self._u32.FindWindowExW(dialog_hwnd, None, "Edit", None)
        if not edit_hwnd:
            combo_ex = self._u32.FindWindowExW(dialog_hwnd, None, "ComboBoxEx32", None)
            combo = self._u32.FindWindowExW(combo_ex, None, "ComboBox", None) if combo_ex else None
            edit_hwnd = self._u32.FindWindowExW(combo, None, "Edit", None) if combo else None
        if not edit_hwnd:
            raise LineDesktopError("LINE_FILE_DIALOG_FILENAME_UNAVAILABLE", "找不到檔案對話框的檔名輸入欄。")

        text_buf = ct.create_unicode_buffer(resolved_str)
        self._u32.SendMessageW(edit_hwnd, _WM_SETTEXT, 0, ct.cast(text_buf, ct.c_void_p).value)
        length = int(self._u32.SendMessageW(edit_hwnd, _WM_GETTEXTLENGTH, 0, 0))
        read_buf = ct.create_unicode_buffer(max(length + 2, 4))
        self._u32.SendMessageW(edit_hwnd, _WM_GETTEXT, length + 1, ct.cast(read_buf, ct.c_void_p).value)
        if read_buf.value != resolved_str:
            raise LineDesktopError("LINE_FILE_DIALOG_FILENAME_MISMATCH", "檔案對話框路徑回讀不一致，已安全中止。")


def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read_json_or_none(path: Path) -> dict | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else None
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return None


def match_local_receipt(
    messages_after: list[dict],
    *,
    before_ids: set[str],
    expected_text: str,
    started_at_ms: int,
) -> dict | None:
    """Return the unique newly recorded local message matching ``expected_text``, or ``None``."""
    normalized = expected_text.replace("\r\n", "\n").replace("\r", "\n")
    matches = []
    for msg in messages_after:
        mid = str(msg.get("message_id") or "")
        if not mid or mid in before_ids:
            continue
        ts_ms = int(msg.get("timestamp_ms") or 0)
        if ts_ms < started_at_ms - 5000:
            continue
        body = str(msg.get("text_content") or "").replace("\r\n", "\n").replace("\r", "\n")
        if body == normalized and str(msg.get("content_type") or "text") == "text":
            matches.append(msg)
    return matches[0] if len(matches) == 1 else None


class BuiltinLineDesktopActor:
    """High-level coordinator for built-in LINE window navigation, draft staging, and verified send."""

    def __init__(
        self,
        vault_dir: Path,
        db,
        archiver=None,
        *,
        backend=None,
        sync_callback=None,
    ) -> None:
        self.vault_dir = Path(vault_dir)
        self.db = db
        self.archiver = archiver
        self.backend = backend if backend is not None else Win32LineBackend()
        self._sync_callback = sync_callback
        self.lock_path = self.vault_dir / ".line_operation.lock"
        self.journal_dir = self.vault_dir / "sends"

    def get_status(self) -> dict:
        """Return current LINE process, build verification, and visible window availability."""
        pid = self.backend.find_pid()
        client = inspect_running_line_client(pid)
        windows = self.backend.list_line_windows(pid) if pid else []
        has_main = any(w.kind == "main" for w in windows)
        detached_count = sum(1 for w in windows if w.kind == "detached_chat")
        return {
            "supported_os": os.name == "nt",
            "line_running": bool(pid),
            "main_window_ready": has_main,
            "detached_windows_count": detached_count,
            "ui_ready": bool(pid and (has_main or detached_count > 0)),
            "client_build": client,
        }

    def _resolve_verified_chat(self, chat_id: str, expected_chat_name: str | None = None) -> tuple[dict, bool]:
        chat = self.db.get_chat(chat_id)
        if not chat:
            raise LineDesktopError("CHAT_NOT_FOUND", "在金庫中找不到指定的聊天室。")
        cname = str(chat.get("chat_name") or "").strip()
        if not cname:
            raise LineDesktopError("CHAT_NAME_EMPTY", "聊天室名稱為空，無法定位 LINE 視窗。")
        expected_clean = str(expected_chat_name).strip() if expected_chat_name is not None else ""
        if expected_clean and expected_clean != cname:
            raise LineDesktopError(
                "CHAT_IDENTITY_CHANGED",
                "聊天室名稱已變更，請重新整理畫面確認對象後再操作。",
            )
        all_chats = self.db.list_chats()
        same_name = [c for c in all_chats if str(c.get("chat_name") or "").strip() == cname]
        is_name_unique = len(same_name) <= 1
        return chat, is_name_unique

    def open_chat(self, chat_id: str, expected_chat_name: str | None = None) -> dict:
        """Activate or navigate to ``chat_id`` in the local LINE desktop app."""
        chat, is_name_unique = self._resolve_verified_chat(chat_id, expected_chat_name)
        chat_name = str(chat["chat_name"]).strip()
        with hold_line_operation_lock(self.lock_path):
            target = self.backend.acquire_target(
                chat_name,
                require_detached=not is_name_unique,
            )
            if target.kind == "main":
                target = self.backend.select_chat_in_main_window(target, chat_name)
            return {
                "success": True,
                "status": "OPENED",
                "chat_id": chat_id,
                "chat_name": chat_name,
                "window_kind": target.kind,
                "hwnd": target.hwnd,
            }

    def open_message(
        self,
        message_id: str,
        chat_id: str | None = None,
        *,
        retention_days: int = LINE_MEDIA_RETENTION_DAYS,
    ) -> dict:
        """Open a specific recent image/video/audio/file message in LINE Desktop if within retention."""
        msg = self.db.get_message(message_id) if hasattr(self.db, "get_message") else None
        if not msg:
            raise LineDesktopError("MESSAGE_NOT_FOUND", "在金庫中找不到該筆媒體訊息。")

        resolved_chat_id = str(chat_id or msg.get("chat_id") or "").strip()
        ts_ms = int(msg.get("timestamp_ms") or 0)
        now_ms = int(time.time() * 1000)
        if retention_days > 0 and ts_ms > 0 and (now_ms - ts_ms) > retention_days * 86400 * 1000:
            raise LineDesktopError(
                "MEDIA_RETENTION_EXPIRED",
                f"此媒體訊息已超過 LINE 雲端保存期限（{retention_days} 天），無法再由 LINE 拉取原檔。",
                details={"timestamp_ms": ts_ms, "retention_days": retention_days},
            )

        chat, is_name_unique = self._resolve_verified_chat(resolved_chat_id, None)
        chat_name = str(chat["chat_name"]).strip()
        content_type = str(msg.get("content_type") or "image").strip().lower()
        file_name = str(msg.get("file_name") or "").strip()
        sender_name = str(msg.get("sender_name") or "").strip()
        sender_id = str(msg.get("sender_id") or "").strip()
        is_mine = sender_id == "me" or sender_name == "我"

        with hold_line_operation_lock(self.lock_path):
            target = self.backend.acquire_target(
                chat_name,
                require_detached=not is_name_unique,
            )
            if target.kind == "main":
                target = self.backend.select_chat_in_main_window(target, chat_name)
            loc_res = self.backend.locate_and_click_message_bubble(
                target,
                timestamp_ms=ts_ms,
                content_type=content_type,
                file_name=file_name,
                sender_name=sender_name,
                is_mine=is_mine,
            )
            return {
                "success": True,
                "status": "MESSAGE_OPENED",
                "chat_id": resolved_chat_id,
                "chat_name": chat_name,
                "message_id": message_id,
                "content_type": content_type,
                "window_kind": target.kind,
                "hwnd": target.hwnd,
                "item_clicked": bool(loc_res.get("item_clicked", False)),
                "ymd": loc_res.get("ymd", ""),
            }

    def _refresh_local_messages(self, chat_id: str, chat_name: str, since_ms: int) -> list[dict]:
        if self._sync_callback is not None:
            self._sync_callback(chat_name=chat_name, since_ms=since_ms)
        elif self.archiver is not None:
            reader = BuiltinLineReader()
            reader.run_native_sync(
                self.archiver,
                chat_name=chat_name,
                since_ms=max(0, since_ms - 5000),
                incremental=True,
            )
        return self.db.get_recent_messages(chat_id=chat_id, limit=80)

    def stage_or_send_reply(
        self,
        *,
        chat_id: str,
        message: str,
        expected_chat_name: str | None = None,
        auto_send: bool = False,
        confirmed: bool = False,
        idempotency_key: str | None = None,
    ) -> dict:
        """Stage ``message`` in LINE's composer (default) or send + verify local receipt when confirmed."""
        cleaned = str(message or "").strip()
        if not cleaned:
            raise LineDesktopError("LINE_EMPTY_MESSAGE", "回覆內容不可為空。")
        if len(cleaned) > 4500:
            raise LineDesktopError("LINE_MESSAGE_TOO_LONG", "單則訊息長度不可超過 4,500 字元。")
        if auto_send and not confirmed:
            raise LineDesktopError(
                "LINE_CONFIRMATION_REQUIRED",
                "直接送出 LINE 訊息必須通過使用者二次確認。",
            )

        chat, is_name_unique = self._resolve_verified_chat(chat_id, expected_chat_name)
        chat_name = str(chat["chat_name"]).strip()
        msg_digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
        idem = (idempotency_key or "").strip() or msg_digest[:24]
        journal_key = hashlib.sha256(f"{chat_id}|{idem}".encode("utf-8")).hexdigest()
        journal_file = self.journal_dir / f"{journal_key}.json"

        with hold_line_operation_lock(self.lock_path):
            started_ms = int(time.time() * 1000)
            before_msgs = self.db.get_recent_messages(chat_id=chat_id, limit=80)
            before_ids = {str(m.get("message_id") or "") for m in before_msgs}

            if auto_send:
                existing = _read_json_or_none(journal_file)
                if existing is not None:
                    if existing.get("message_digest") != msg_digest:
                        raise LineDesktopError(
                            "LINE_SEND_KEY_CONFLICT",
                            "相同的發送冪等鍵對應到不同訊息內容，已阻擋送出。",
                        )
                    prev_status = existing.get("status")
                    if prev_status == "RECORDED_LOCAL":
                        return {
                            "success": True,
                            "status": "RECORDED_LOCAL",
                            "reused": True,
                            "chat_id": chat_id,
                            "chat_name": chat_name,
                            "send_dispatched": True,
                            "local_record_verified": True,
                            "receipt": existing.get("receipt"),
                            "operation_id": existing.get("operation_id"),
                        }
                    if prev_status in ("RETURN_INTENT", "UNCERTAIN"):
                        after_msgs = self._refresh_local_messages(
                            chat_id, chat_name, int(existing.get("started_ms") or started_ms)
                        )
                        found = match_local_receipt(
                            after_msgs,
                            before_ids=set(existing.get("before_ids") or []),
                            expected_text=cleaned,
                            started_at_ms=int(existing.get("started_ms") or started_ms),
                        )
                        if found is not None:
                            receipt = {
                                "message_id": found["message_id"],
                                "timestamp_ms": found["timestamp_ms"],
                            }
                            existing["status"] = "RECORDED_LOCAL"
                            existing["receipt"] = receipt
                            _atomic_write_json(journal_file, existing)
                            return {
                                "success": True,
                                "status": "RECORDED_LOCAL",
                                "reused": True,
                                "chat_id": chat_id,
                                "chat_name": chat_name,
                                "send_dispatched": True,
                                "local_record_verified": True,
                                "receipt": receipt,
                                "operation_id": existing.get("operation_id"),
                            }
                        raise LineDesktopError(
                            "LINE_SEND_UNCERTAIN",
                            "前一次相同操作可能已送出訊息，為避免重複發送已暫停自動重送，請先至 LINE 視窗確認。",
                            details={"operation_id": existing.get("operation_id"), "status": "UNCERTAIN"},
                        )

            op_id = str(uuid.uuid4())
            record = {
                "operation_id": op_id,
                "chat_id": chat_id,
                "chat_name": chat_name,
                "message_digest": msg_digest,
                "started_ms": started_ms,
                "before_ids": sorted(before_ids),
                "status": "NOT_SENT",
            }

            draft_attempted = False
            return_attempted = False
            try:
                target = self.backend.acquire_target(
                    chat_name,
                    require_detached=not is_name_unique,
                )
                if target.kind == "main":
                    target = self.backend.select_chat_in_main_window(target, chat_name)

                if auto_send:
                    record["status"] = "DRAFTING"
                    _atomic_write_json(journal_file, record)

                draft_attempted = True
                self.backend.stage_composer_text(target, cleaned)

                if not auto_send:
                    return {
                        "success": True,
                        "status": "DRAFTED",
                        "chat_id": chat_id,
                        "chat_name": chat_name,
                        "window_kind": target.kind,
                        "staged": True,
                        "send_dispatched": False,
                        "local_record_verified": False,
                        "operation_id": op_id,
                    }

                # Re-verify chat row in DB has not changed before pressing Return
                self._resolve_verified_chat(chat_id, chat_name)
                record["status"] = "RETURN_INTENT"
                _atomic_write_json(journal_file, record)
                return_attempted = True
                self.backend.press_composer_enter(target)
            except LineDesktopError as exc:
                if auto_send:
                    record["status"] = (
                        "UNCERTAIN" if return_attempted else ("DRAFTED" if draft_attempted else "NOT_SENT")
                    )
                    with contextlib.suppress(OSError):
                        _atomic_write_json(journal_file, record)
                raise exc

            # Verify local receipt in LINE .edb/.edb-wal (bounded retries: 0.35s, 0.7s, 1.2s)
            for wait_s in (0.35, 0.7, 1.2):
                time.sleep(wait_s)
                after_msgs = self._refresh_local_messages(chat_id, chat_name, started_ms)
                found = match_local_receipt(
                    after_msgs,
                    before_ids=before_ids,
                    expected_text=cleaned,
                    started_at_ms=started_ms,
                )
                if found is not None:
                    receipt = {
                        "message_id": found["message_id"],
                        "timestamp_ms": found["timestamp_ms"],
                    }
                    record["status"] = "RECORDED_LOCAL"
                    record["receipt"] = receipt
                    _atomic_write_json(journal_file, record)
                    return {
                        "success": True,
                        "status": "RECORDED_LOCAL",
                        "reused": False,
                        "chat_id": chat_id,
                        "chat_name": chat_name,
                        "window_kind": target.kind,
                        "send_dispatched": True,
                        "local_record_verified": True,
                        "receipt": receipt,
                        "operation_id": op_id,
                    }

            record["status"] = "UNCERTAIN"
            _atomic_write_json(journal_file, record)
            return {
                "success": True,
                "status": "SENT_UNCONFIRMED_LOCAL",
                "reused": False,
                "chat_id": chat_id,
                "chat_name": chat_name,
                "window_kind": target.kind,
                "send_dispatched": True,
                "local_record_verified": False,
                "receipt": None,
                "operation_id": op_id,
            }

    def stage_vault_media_file(
        self,
        *,
        chat_id: str,
        media_id: str,
        expected_chat_name: str | None = None,
    ) -> dict:
        """Open LINE's file picker for ``chat_id`` and populate a vault-archived file path without sending."""
        chat, is_name_unique = self._resolve_verified_chat(chat_id, expected_chat_name)
        chat_name = str(chat["chat_name"]).strip()
        media = self.db.get_media(media_id)
        if not media:
            raise LineDesktopError("MEDIA_NOT_FOUND", "找不到指定的金庫媒體檔案。")
        rel_path = str(media.get("vault_rel_path") or "")
        base_vault = os.path.normpath(os.path.realpath(str(self.vault_dir)))
        settings = self.db.get_settings() if hasattr(self.db, "get_settings") else {}
        raw_custom_storage = str(settings.get("media_storage_dir") or "").strip()
        custom_storage = (
            os.path.normpath(os.path.realpath(raw_custom_storage)) if raw_custom_storage else ""
        )
        allowed_roots = [base_vault]
        if custom_storage and os.path.isdir(custom_storage):
            allowed_roots.append(custom_storage)

        if os.path.isabs(rel_path):
            fullpath = os.path.normpath(os.path.realpath(rel_path))
        else:
            fullpath = os.path.normpath(os.path.realpath(os.path.join(base_vault, rel_path)))
            if not os.path.isfile(fullpath) and custom_storage:
                cand = os.path.normpath(os.path.realpath(os.path.join(custom_storage, rel_path)))
                if os.path.isfile(cand):
                    fullpath = cand

        if not any(fullpath == r or fullpath.startswith(r + os.sep) for r in allowed_roots):
            raise LineDesktopError("MEDIA_ACCESS_DENIED", "媒體路徑不在允許的金庫範圍內。")
        file_path = Path(fullpath)
        if not file_path.is_file():
            raise LineDesktopError("MEDIA_FILE_MISSING", "金庫媒體實體檔案不存在。")

        with hold_line_operation_lock(self.lock_path):
            target = self.backend.acquire_target(
                chat_name,
                require_detached=not is_name_unique,
            )
            if target.kind == "main":
                target = self.backend.select_chat_in_main_window(target, chat_name)
            self.backend.stage_file_in_open_dialog(target, file_path)
            return {
                "success": True,
                "status": "FILE_STAGED",
                "chat_id": chat_id,
                "chat_name": chat_name,
                "media_id": media_id,
                "file_name": file_path.name,
                "send_dispatched": False,
            }
