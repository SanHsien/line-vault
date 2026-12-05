"""Local LINE desktop client build verification (non-blocking compatibility notice).

Ported (MIT) from ``SanHsien/line-desktop-mcp`` ``line_client_compatibility.py`` and
``line_client_builds.json``. Upstream fails closed before reading LINE memory; LINE Vault keeps
syncing but surfaces an explicit "unverified build" notice in the GUI so that a LINE update that
changes the database or key layout is visible instead of silently producing empty syncs.

Only the executable file is hashed (via the stable, no-reparse snapshot reader). No process
memory is touched here and the local path is never included in the public result.
"""

from __future__ import annotations

import ctypes as ct
import os
import re
from pathlib import Path

from line_vault.line_snapshot import SnapshotError, _read_file, _SourceChanged

MAX_CLIENT_BYTES = 128 * 1024 * 1024
_VERSION_RE = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\Z")
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")

# Builds verified upstream (line-desktop-mcp v3.3.9 line_client_builds.json, manifest v1).
VERIFIED_LINE_BUILDS: tuple[dict, ...] = (
    {
        "version": "26.4.2.3957",
        "bytes": 30634432,
        "sha256": "893d899f3b39d9cef59752067166b7e72c6f7021e1841b24b617ab079cf8f2b1",
    },
    {
        "version": "26.5.0.3975",
        "bytes": 30628288,
        "sha256": "efdfc8fc3a5dd59afc9bb561897b8defac59fd212a6775d4400146ae5ccd7040",
    },
    {
        "version": "26.6.0.4004",
        "bytes": 31071680,
        "sha256": "ce2f4b88857db34bfe4c5d9628daa814a42a75cf41540330d21b6ae5e5548447",
    },
)

_CACHE: dict[tuple[str, int, int], dict] = {}


def _validated_builds(builds: tuple[dict, ...] | list[dict]) -> list[dict]:
    accepted: list[dict] = []
    seen: set[tuple[int, str]] = set()
    for build in builds:
        if (
            not isinstance(build, dict)
            or set(build) != {"version", "bytes", "sha256"}
            or not isinstance(build["version"], str)
            or not _VERSION_RE.fullmatch(build["version"])
            or not isinstance(build["bytes"], int)
            or not 1 <= build["bytes"] <= MAX_CLIENT_BYTES
            or not isinstance(build["sha256"], str)
            or not _SHA256_RE.fullmatch(build["sha256"])
        ):
            raise ValueError("invalid LINE build manifest entry")
        identity = (build["bytes"], build["sha256"])
        if identity in seen:
            raise ValueError("duplicate LINE build manifest entry")
        seen.add(identity)
        accepted.append(dict(build))
    return accepted


def process_image_path(pid: int) -> Path | None:
    """Return the full executable path of ``pid`` (Windows only), or None."""
    if os.name != "nt" or not pid:
        return None
    try:
        from ctypes import wintypes as wt

        kernel = ct.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        kernel.OpenProcess.restype = wt.HANDLE
        kernel.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ct.POINTER(wt.DWORD)]
        kernel.QueryFullProcessImageNameW.restype = wt.BOOL
        kernel.CloseHandle.argtypes = [wt.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            size = wt.DWORD(32768)
            buf = ct.create_unicode_buffer(size.value)
            if not kernel.QueryFullProcessImageNameW(handle, 0, buf, ct.byref(size)):
                return None
            return Path(buf.value)
        finally:
            kernel.CloseHandle(handle)
    except (OSError, AttributeError, ValueError):
        return None


def file_version(path: Path) -> str:
    """Return the ``a.b.c.d`` fixed file version from the PE version resource, or ``""``."""
    if os.name != "nt":
        return ""
    try:
        from ctypes import wintypes as wt

        version = ct.WinDLL("version")
        version.GetFileVersionInfoSizeW.argtypes = [wt.LPCWSTR, ct.POINTER(wt.DWORD)]
        version.GetFileVersionInfoSizeW.restype = wt.DWORD
        version.GetFileVersionInfoW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.c_void_p]
        version.GetFileVersionInfoW.restype = wt.BOOL
        version.VerQueryValueW.argtypes = [ct.c_void_p, wt.LPCWSTR, ct.POINTER(ct.c_void_p), ct.POINTER(wt.UINT)]
        version.VerQueryValueW.restype = wt.BOOL
        dummy = wt.DWORD(0)
        size = version.GetFileVersionInfoSizeW(str(path), ct.byref(dummy))
        if not size:
            return ""
        buf = ct.create_string_buffer(size)
        if not version.GetFileVersionInfoW(str(path), 0, size, buf):
            return ""
        ptr = ct.c_void_p()
        length = wt.UINT(0)
        if not version.VerQueryValueW(buf, "\\", ct.byref(ptr), ct.byref(length)) or length.value < 52:
            return ""
        fixed = (ct.c_uint32 * 13).from_address(ptr.value)
        if fixed[0] != 0xFEEF04BD:
            return ""
        ms, ls = fixed[2], fixed[3]
        return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"
    except (OSError, AttributeError, ValueError):
        return ""


def default_line_exe_candidates() -> list[Path]:
    local = os.environ.get("LOCALAPPDATA", "")
    if not local:
        return []
    base = Path(local) / "LINE" / "bin"
    return [base / "current" / "LINE.exe", base / "LineLauncher.exe"][:1]


def verify_client_build(
    exe_path: Path | str,
    *,
    builds: tuple[dict, ...] | list[dict] = VERIFIED_LINE_BUILDS,
) -> dict:
    """Hash ``exe_path`` and compare it with the verified manifest.

    Returns a public dict without the local path:
    ``{"found", "verified", "version", "file_version", "sha256", "size_bytes", "code"}``.
    """
    accepted = _validated_builds(builds)
    result = {
        "found": False,
        "verified": False,
        "version": "",
        "file_version": "",
        "sha256": "",
        "size_bytes": 0,
        "code": "LINE_CLIENT_NOT_FOUND",
    }
    path = Path(exe_path)
    try:
        st = path.stat()
    except OSError:
        return result
    builds_sig = tuple((b["version"], b["bytes"], b["sha256"]) for b in accepted)
    cache_key = (os.path.normcase(str(path)), int(st.st_size), int(st.st_mtime_ns), builds_sig)
    cached = _CACHE.get(cache_key)
    if cached is not None:
        return dict(cached)

    try:
        observed = _read_file(path, optional=False, keep_data=False, max_bytes=MAX_CLIENT_BYTES)
    except (SnapshotError, _SourceChanged, OSError):
        result["found"] = True
        result["code"] = "LINE_BUILD_UNREADABLE"
        return result
    if observed.digest is None or observed.size is None:
        result["found"] = True
        result["code"] = "LINE_BUILD_UNREADABLE"
        return result

    digest = observed.digest.hex()
    result.update(
        {
            "found": True,
            "sha256": digest,
            "size_bytes": int(observed.size),
            "file_version": file_version(path),
            "code": "LINE_BUILD_UNVERIFIED",
        }
    )
    for build in accepted:
        if build["bytes"] == observed.size and build["sha256"] == digest:
            result.update({"verified": True, "version": build["version"], "code": "LINE_BUILD_VERIFIED"})
            break
    if not result["version"]:
        result["version"] = result["file_version"]
    _CACHE[cache_key] = dict(result)
    return result


def inspect_running_line_client(pid: int | None = None) -> dict:
    """Locate the running (or installed) LINE.exe and verify its build."""
    if pid is None:
        from line_vault.line_reader import find_line_process_pid

        pid = find_line_process_pid()
    candidates: list[Path] = []
    running_path = process_image_path(pid) if pid else None
    if running_path is not None:
        candidates.append(running_path)
    candidates.extend(default_line_exe_candidates())
    for candidate in candidates:
        if candidate.is_file():
            info = verify_client_build(candidate)
            info["running"] = bool(pid)
            return info
    return {
        "found": False,
        "verified": False,
        "version": "",
        "file_version": "",
        "sha256": "",
        "size_bytes": 0,
        "code": "LINE_CLIENT_NOT_FOUND",
        "running": bool(pid),
    }
