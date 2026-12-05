"""Direct on-demand and auto-batch LINE OBS media downloader using active local LINE session.

Uses the already-logged-in `X-Line-Access` and `X-Line-Application` headers held in
running `LINE.exe` process memory (read-only `OpenProcess(0x0410)`). Never performs
unofficial logins, never stores plaintext tokens on disk or in logs, and enforces
strict host allow-listing (`obs.line-apps.com`), per-file size caps, polite sequential
delays, and immediate abort on HTTP 401/403/429.

Disclaimer: Using direct OBS media retrieval is at the user's own risk regarding LINE's
Terms of Service and account policies. Users can disable automatic batch retrieval at
any time in Settings (`obs_auto_download_enabled`).
"""

from __future__ import annotations

import base64
import ctypes as ct
import dataclasses
import json
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from ctypes import wintypes as wt

from line_vault.crypto import sniff_media_format
from line_vault.line_reader import _MemoryInfo, find_line_process_pid

OBS_HOST = "obs.line-apps.com"
MAX_OBS_FILE_BYTES = 128 * 1024 * 1024  # 128 MiB safety cap per file
_SESSION_TTL_S = 1200.0  # 20 minutes in-RAM session cache

_HDR_ACCESS_RE = re.compile(rb"X-Line-Access:\s*(eyJ[A-Za-z0-9_.\-+/=:]{100,1200})")
_APP_HDR_RE = re.compile(rb"DESKTOPWIN\t[0-9.]+\tWINDOWS\t[0-9.]+")

_SESSION_LOCK = threading.Lock()
_CACHED_SESSION: ObsSession | None = None

_PROGRESS_LOCK = threading.Lock()
_BATCH_PROGRESS: dict[str, object] = {
    "running": False,
    "total": 0,
    "completed": 0,
    "downloaded": 0,
    "expired": 0,
    "failed": 0,
    "stopped_reason": "",
    "cancel_requested": False,
}


def get_obs_batch_progress() -> dict[str, object]:
    """Return a snapshot of the current OBS batch download progress."""
    with _PROGRESS_LOCK:
        return dict(_BATCH_PROGRESS)


def request_cancel_obs_batch() -> dict[str, object]:
    """Signal any running OBS batch download loop to pause/stop cleanly."""
    with _PROGRESS_LOCK:
        if _BATCH_PROGRESS.get("running"):
            _BATCH_PROGRESS["cancel_requested"] = True
        return dict(_BATCH_PROGRESS)


def _thrift_compact_varint(value: int) -> bytes:
    out = bytearray()
    v = int(value)
    while True:
        byte = v & 0x7F
        v >>= 7
        if v:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            break
    return bytes(out)


def build_x_talk_meta_header(raw_msg_id: str, chat_id: str) -> str:
    """Build base64-encoded JSON `X-Talk-Meta` header for LINE OBS E2EE (`/r/talk/em/`) requests."""
    if not raw_msg_id or not raw_msg_id.isdigit():
        return ""
    mid_bytes = raw_msg_id.encode("ascii")
    cid_bytes = str(chat_id or "").encode("utf-8")
    # Compact Thrift minimal Message envelope: field 2 (to: binary/str), field 4 (id: binary/str), stop (0x00)
    buf = bytearray()
    if cid_bytes:
        buf.append((2 << 4) | 8)  # field delta +2, type BINARY (8)
        buf.extend(_thrift_compact_varint(len(cid_bytes)))
        buf.extend(cid_bytes)
        buf.append((2 << 4) | 8)  # field delta +2 -> field 4, type BINARY (8)
    else:
        buf.append((4 << 4) | 8)  # field delta +4 -> field 4, type BINARY (8)
    buf.extend(_thrift_compact_varint(len(mid_bytes)))
    buf.extend(mid_bytes)
    buf.append(0x00)
    payload = json.dumps({"message": base64.b64encode(bytes(buf)).decode("ascii")}, separators=(",", ":")).encode(
        "ascii"
    )
    return base64.b64encode(payload).decode("ascii")


@dataclasses.dataclass(frozen=True)
class ObsSession:
    """In-RAM-only LINE Desktop OBS request headers."""

    access_token: str
    application_header: str
    user_agent: str
    pid: int
    acquired_at: float

    def to_headers(self) -> dict[str, str]:
        return {
            "X-Line-Access": self.access_token,
            "X-Line-Application": self.application_header,
            "User-Agent": self.user_agent,
        }


def clear_cached_obs_session() -> None:
    """Clear in-memory cached OBS session (e.g. after HTTP 401/403)."""
    global _CACHED_SESSION
    with _SESSION_LOCK:
        _CACHED_SESSION = None


def extract_raw_line_message_id(message_id: str) -> str:
    """Extract numeric LINE message ID from vault message_id (e.g. `line_655d966a_643624901374378291`)."""
    mid = str(message_id or "").strip()
    if not mid:
        return ""
    if mid.isdigit() and len(mid) >= 10:
        return mid
    parts = mid.split("_")
    if len(parts) >= 3 and parts[-1].isdigit() and len(parts[-1]) >= 10:
        return parts[-1]
    return ""


def build_obs_candidate_urls(
    raw_msg_id: str,
    chat_id: str,
    *,
    has_e2ee_key: bool = False,
) -> list[str]:
    """Build ordered `obs.line-apps.com` candidate URLs for a numeric LINE message ID."""
    if not raw_msg_id or not raw_msg_id.isdigit():
        return []
    cid = str(chat_id or "").strip()
    is_community = cid.startswith(("m", "s"))
    if is_community:
        return [f"https://{OBS_HOST}/r/g2/m/{raw_msg_id}"]
    if has_e2ee_key:
        return [
            f"https://{OBS_HOST}/r/talk/em/{raw_msg_id}",
            f"https://{OBS_HOST}/r/talk/m/{raw_msg_id}",
        ]
    return [f"https://{OBS_HOST}/r/talk/m/{raw_msg_id}"]


def acquire_line_obs_session(
    pid: int | None = None,
    *,
    force_refresh: bool = False,
    max_seconds: float = 8.0,
) -> ObsSession | None:
    """Locate active `X-Line-Access` & `X-Line-Application` from running `LINE.exe` RAM."""
    global _CACHED_SESSION
    if os.name != "nt":
        return None

    eff_pid = pid if pid is not None else find_line_process_pid()
    if not eff_pid:
        return None

    now = time.monotonic()
    with _SESSION_LOCK:
        if (
            not force_refresh
            and _CACHED_SESSION is not None
            and _CACHED_SESSION.pid == eff_pid
            and (now - _CACHED_SESSION.acquired_at) < _SESSION_TTL_S
        ):
            return _CACHED_SESSION

        kernel = ct.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        kernel.OpenProcess.restype = wt.HANDLE
        kernel.CloseHandle.argtypes = [wt.HANDLE]
        kernel.VirtualQueryEx.argtypes = [wt.HANDLE, ct.c_void_p, ct.POINTER(_MemoryInfo), ct.c_size_t]
        kernel.VirtualQueryEx.restype = ct.c_size_t
        kernel.ReadProcessMemory.argtypes = [
            wt.HANDLE,
            ct.c_void_p,
            ct.c_void_p,
            ct.c_size_t,
            ct.POINTER(ct.c_size_t),
        ]
        kernel.ReadProcessMemory.restype = wt.BOOL

        handle = kernel.OpenProcess(0x0400 | 0x0010, False, int(eff_pid))
        if not handle:
            return None

        best_tok: str | None = None
        best_app = "DESKTOPWIN\t26.6.0.4004\tWINDOWS\t10.0.26300"
        t0 = time.monotonic()
        addr = 0
        try:
            while addr < 0x7FFFFFFF0000 and (time.monotonic() - t0) < max_seconds:
                info = _MemoryInfo()
                if not kernel.VirtualQueryEx(handle, ct.c_void_p(addr), ct.byref(info), ct.sizeof(info)):
                    break
                nxt = int(info.base or 0) + int(info.region_size)
                if nxt <= addr:
                    break
                prot = info.protect & 0xFF
                if (
                    info.state == 0x1000
                    and info.kind == 0x20000
                    and prot in (2, 4, 8)
                    and not (info.protect & 0x100)
                    and 4096 <= info.region_size <= 32 * 1024 * 1024
                ):
                    buf = ct.create_string_buffer(info.region_size)
                    rec = ct.c_size_t()
                    if kernel.ReadProcessMemory(handle, ct.c_void_p(info.base or 0), buf, info.region_size, ct.byref(rec)):
                        raw = bytes(buf.raw[: rec.value])
                        if b"X-Line-Access:" in raw and b"X-Line-Application:" in raw:
                            m_app = _APP_HDR_RE.search(raw)
                            if m_app:
                                best_app = m_app.group().decode("ascii", errors="ignore")
                            for m_tok in _HDR_ACCESS_RE.finditer(raw):
                                cand = m_tok.group(1).decode("ascii", errors="ignore")
                                if len(cand) >= 400:
                                    best_tok = cand
                                    break
                        if best_tok:
                            break
                addr = nxt
        finally:
            kernel.CloseHandle(handle)

        if not best_tok:
            return None

        ver_parts = best_app.split("\t")
        ver = ver_parts[1] if len(ver_parts) >= 2 else "26.6.0.4004"
        sess = ObsSession(
            access_token=best_tok,
            application_header=best_app,
            user_agent=f"Line/{ver}",
            pid=int(eff_pid),
            acquired_at=time.monotonic(),
        )
        _CACHED_SESSION = sess
        return sess


def _fetch_obs_bytes(
    url: str,
    session: ObsSession,
    *,
    extra_headers: dict[str, str] | None = None,
    timeout_s: float = 25.0,
    max_bytes: int = MAX_OBS_FILE_BYTES,
) -> tuple[int, bytes, str]:
    """Fetch bytes from `obs.line-apps.com` with strict host check and streaming size cap."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != OBS_HOST:
        raise ValueError(f"Disallowed OBS URL: {url}")

    headers = session.to_headers()
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            clen_hdr = resp.headers.get("Content-Length")
            if clen_hdr and clen_hdr.isdigit() and int(clen_hdr) > max_bytes:
                return 413, b"", ""
            ct_hdr = str(resp.headers.get("Content-Type") or "")
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    return 413, b"", ""
                chunks.append(chunk)
            return int(resp.status), b"".join(chunks), ct_hdr
    except urllib.error.HTTPError as exc:
        return int(exc.code), b"", ""
    except (OSError, TimeoutError):
        return 0, b"", ""


def download_and_archive_obs_media(
    archiver,
    *,
    message_id: str,
    chat_id: str,
    content_type: str = "image",
    file_name: str = "",
    key_material: str | None = None,
    session: ObsSession | None = None,
    fetcher=None,
) -> dict:
    """Download one pending media item from LINE OBS and permanently archive it in the vault."""
    if archiver.db.has_original_media(message_id):
        return {"status": "already_archived", "message_id": message_id}

    raw_mid = extract_raw_line_message_id(message_id)
    if not raw_mid:
        return {"status": "unsupported_id", "message_id": message_id}

    eff_sess = session or acquire_line_obs_session()
    if eff_sess is None:
        return {"status": "no_session", "message_id": message_id, "error": "找不到執行中的 LINE 工作階段"}

    urls = build_obs_candidate_urls(raw_mid, chat_id, has_e2ee_key=bool(key_material))
    if not urls:
        return {"status": "unsupported_id", "message_id": message_id}

    fetch_fn = fetcher or _fetch_obs_bytes
    talk_meta = build_x_talk_meta_header(raw_mid, chat_id)
    last_http = 0
    for url in urls:
        if fetcher is not None:
            status, raw_bytes, ct_hdr = fetch_fn(url, eff_sess)
        else:
            extra_hdrs = {"X-Talk-Meta": talk_meta} if ("/em/" in url and talk_meta) else None
            status, raw_bytes, ct_hdr = _fetch_obs_bytes(url, eff_sess, extra_headers=extra_hdrs)
        last_http = status
        if status in (401, 403):
            clear_cached_obs_session()
            return {"status": "auth_error", "http_status": status, "message_id": message_id}
        if status == 429:
            return {"status": "rate_limited", "http_status": 429, "message_id": message_id}
        if status == 413:
            return {"status": "too_large", "http_status": 413, "message_id": message_id}
        if status != 200 or not raw_bytes:
            continue

        # Reject HTML error pages masquerading as 200
        if ct_hdr.lower().startswith("text/html") or raw_bytes[:15].lstrip().lower().startswith(b"<!doctype html"):
            continue

        # Decrypt E2EE payload if keyMaterial was provided
        if key_material:
            try:
                rec = archiver.archive_encrypted_bytes(
                    message_id=message_id,
                    chat_id=chat_id,
                    encrypted_data=raw_bytes,
                    material_b64=str(key_material),
                    fallback_filename=file_name or None,
                    source_role="original",
                )
                return {"status": "archived", "message_id": message_id, "media": rec, "source": "obs_e2ee"}
            except (ValueError, OSError, sqlite3.Error):
                # Fall through in case OBS returned plaintext bytes
                pass

        info = sniff_media_format(raw_bytes, file_name or None)
        if info["format"] == "bin" and content_type in ("image", "video", "audio"):
            continue

        # Persist verified plaintext original directly through archiver
        safe_msg = re.sub(r"[^A-Za-z0-9._\-]", "_", message_id)[:80]
        sha10 = info["sha256"][:10]
        ext = info["ext"]
        eff_name = file_name or f"{safe_msg}_{sha10}{ext}"
        if ext and not eff_name.lower().endswith(ext.lower()):
            eff_name = f"{eff_name}{ext}"

        chat_folder = archiver._resolve_media_folder(
            chat_id,
            message_id=message_id,
            media_type=info["media_type"] if info["media_type"] != "file" else content_type,
            source_role="original",
        )
        storage_root = archiver._get_storage_root().resolve()
        dest_file = (chat_folder / f"{safe_msg}_{sha10}{ext}").resolve()
        if storage_root not in dest_file.parents:
            raise ValueError("Resolved destination escapes configured vault storage root")
        dest_file.write_bytes(raw_bytes)
        try:
            rel_path = dest_file.relative_to(archiver.vault_dir.resolve()).as_posix()
        except ValueError:
            rel_path = str(dest_file)
        media_id = f"m_{safe_msg}_{sha10[:8]}"

        rec = archiver.db.register_media(
            media_id=media_id,
            message_id=message_id,
            chat_id=chat_id,
            media_type=info["media_type"] if info["media_type"] != "file" else content_type,
            file_name=eff_name,
            mime_type=info["mime_type"],
            format_name=info["format"],
            size_bytes=info["size_bytes"],
            sha256=info["sha256"],
            vault_rel_path=rel_path,
            source_role="original",
        )
        return {"status": "archived", "message_id": message_id, "media": rec, "source": "obs"}

    if last_http in (404, 410):
        return {"status": "expired", "http_status": last_http, "message_id": message_id}
    return {"status": "failed", "http_status": last_http, "message_id": message_id}


def batch_download_pending_obs_media(
    archiver,
    *,
    chat_id: str | None = None,
    max_items: int = 50,
    delay_s: float = 0.35,
    retention_days: int = 30,
    key_material_map: dict[str, str] | None = None,
    session: ObsSession | None = None,
    fetcher=None,
) -> dict:
    """Politely batch-download recent pending media originals within LINE's retention window."""
    eff_sess = session or acquire_line_obs_session()
    if eff_sess is None:
        return {
            "status": "no_session",
            "downloaded": 0,
            "already_archived": 0,
            "expired": 0,
            "failed": 0,
            "stopped_reason": "no_line_session",
        }

    cutoff_ms = int(time.time() * 1000) - max(1, retention_days) * 86400 * 1000
    params: list[object] = [cutoff_ms]
    chat_clause = ""
    if chat_id:
        chat_clause = "AND chat_id = ?"
        params.append(chat_id)
    params.append(max(1, int(max_items)))

    with archiver.db._lock:
        rows = archiver.db._conn.execute(
            f"""
            SELECT message_id, chat_id, content_type, file_name, timestamp_ms
            FROM messages
            WHERE content_type IN ('image', 'video', 'audio', 'file')
              AND media_status IN ('pending', 'cached_pending', 'none')
              AND timestamp_ms >= ?
              {chat_clause}
            ORDER BY timestamp_ms DESC
            LIMIT ?;
            """,
            tuple(params),
        ).fetchall()

    downloaded = 0
    already_archived = 0
    expired = 0
    failed = 0
    stopped_reason = ""
    km_map = key_material_map or {}
    total_rows = len(rows)

    with _PROGRESS_LOCK:
        _BATCH_PROGRESS.update({
            "running": total_rows > 0,
            "total": total_rows,
            "completed": 0,
            "downloaded": 0,
            "expired": 0,
            "failed": 0,
            "stopped_reason": "",
            "cancel_requested": False,
        })

    try:
        for idx, row in enumerate(rows):
            with _PROGRESS_LOCK:
                if _BATCH_PROGRESS.get("cancel_requested"):
                    stopped_reason = "cancelled_by_user"
                    break
            msg_id = str(row["message_id"])
            c_id = str(row["chat_id"])
            c_type = str(row["content_type"] or "image")
            fname = str(row["file_name"] or "")
            if not extract_raw_line_message_id(msg_id):
                with _PROGRESS_LOCK:
                    _BATCH_PROGRESS["completed"] = idx + 1
                continue

            res = download_and_archive_obs_media(
                archiver,
                message_id=msg_id,
                chat_id=c_id,
                content_type=c_type,
                file_name=fname,
                key_material=km_map.get(msg_id),
                session=eff_sess,
                fetcher=fetcher,
            )
            st = res.get("status")
            if st == "archived":
                downloaded += 1
            elif st == "already_archived":
                already_archived += 1
            elif st == "expired":
                expired += 1
            elif st in ("auth_error", "rate_limited"):
                stopped_reason = str(st)
                with _PROGRESS_LOCK:
                    _BATCH_PROGRESS.update({
                        "completed": idx + 1,
                        "downloaded": downloaded,
                        "expired": expired,
                        "failed": failed,
                        "stopped_reason": stopped_reason,
                    })
                break
            else:
                failed += 1

            with _PROGRESS_LOCK:
                _BATCH_PROGRESS.update({
                    "completed": idx + 1,
                    "downloaded": downloaded,
                    "expired": expired,
                    "failed": failed,
                })

            if delay_s > 0 and idx + 1 < total_rows:
                time.sleep(delay_s)
    finally:
        with _PROGRESS_LOCK:
            _BATCH_PROGRESS["running"] = False
            _BATCH_PROGRESS["stopped_reason"] = stopped_reason
            _BATCH_PROGRESS["cancel_requested"] = False

    return {
        "status": "ok",
        "inspected": total_rows,
        "downloaded": downloaded,
        "already_archived": already_archived,
        "expired": expired,
        "failed": failed,
        "stopped_reason": stopped_reason,
    }
