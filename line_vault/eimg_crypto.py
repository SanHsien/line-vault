"""LINE Desktop local `.eimg` cache decryption and automatic per-user key discovery.

Windows LINE Desktop encrypts locally cached media thumbnails/previews (`.eimg`)
with a per-account 16-byte AES-128-ECB key plus PKCS#7 padding. The key is not
hardcoded in `LINE.exe`; it resides in `LINE.exe` private heap memory while the
client is running.

This module provides:
1. `decrypt_eimg_bytes(data, key)`: AES-128-ECB decryption + PKCS#7 unpadding +
   image/media magic validation.
2. `dpapi_protect` / `dpapi_unprotect`: Windows DPAPI (`CryptProtectData` /
   `CryptUnprotectData`) protection so the discovered key is never stored in
   plaintext on disk.
3. `acquire_eimg_key(...)`: automatic per-user key discovery with:
   - Process-wide in-memory cache
   - DPAPI-protected local cache (`<vault_dir>/.line_eimg_key.dpapi`)
   - Fast Pass 1: Windows Heap chunk-aligned 16-byte scan (~0.35s in pure Python)
   - Fallback Pass 2: general 16-byte aligned high-entropy scan (bounded budget)
   - Multi-block cross-validation against >=2 distinct `.eimg` first blocks to
     prevent false positives.
"""

from __future__ import annotations

import collections
import ctypes as ct
import os
import re
import threading
import time
from ctypes import wintypes as wt
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from line_vault.crypto import sniff_media_format

_KEY_LOCK = threading.Lock()
_CACHED_KEYS: dict[str, bytes] = {}
_HEAP_HDR_RE = re.compile(rb"\x00\x80")


class _DataBlob(ct.Structure):
    _fields_ = [
        ("cbData", wt.DWORD),
        ("pbData", ct.POINTER(ct.c_char)),
    ]


class _MemBasicInfo(ct.Structure):
    _fields_ = [
        ("base", ct.c_void_p),
        ("allocation_base", ct.c_void_p),
        ("allocation_protect", wt.DWORD),
        ("region_size", ct.c_size_t),
        ("state", wt.DWORD),
        ("protect", wt.DWORD),
        ("kind", wt.DWORD),
    ]


def _is_valid_media_head(block16: bytes) -> bool:
    """Return True if a decrypted 16-byte first block begins with a known image/media signature."""
    if len(block16) < 12:
        return False
    if block16[0] == 0xFF and block16[1] == 0xD8 and block16[2] == 0xFF:
        return True
    if block16[:8] == b"\x89PNG\r\n\x1a\n":
        return True
    if block16[:6] in (b"GIF87a", b"GIF89a"):
        return True
    if block16[:4] == b"RIFF" and block16[8:12] == b"WEBP":
        return True
    if block16[4:8] == b"ftyp":
        return True
    return False


def decrypt_eimg_bytes(data: bytes, key: bytes) -> bytes | None:
    """Decrypt a LINE `.eimg` payload using AES-128-ECB + PKCS#7 unpadding.

    Returns decrypted plaintext bytes if the result matches a known non-binary
    media format, otherwise returns ``None``.
    """
    if not data or len(data) < 16 or (len(data) % 16) != 0:
        return None
    if not key or len(key) != 16:
        return None

    # Fast header probe before decrypting large files
    dec = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    head16 = dec.update(data[:16])
    if not _is_valid_media_head(head16):
        return None

    plain = head16 + dec.update(data[16:]) + dec.finalize()
    pad = plain[-1]
    if 1 <= pad <= 16 and plain[-pad:] == bytes([pad]) * pad:
        plain = plain[:-pad]

    info = sniff_media_format(plain)
    if info["format"] == "bin":
        return None
    return plain


def validate_eimg_key(key: bytes, probe_blocks: list[bytes]) -> bool:
    """Return True iff ``key`` decrypts every 16-byte probe block to a valid media header."""
    if not key or len(key) != 16 or not probe_blocks:
        return False
    ecb = modes.ECB()
    aes_alg = algorithms.AES(key)
    for blk in probe_blocks:
        if len(blk) != 16:
            return False
        p = Cipher(aes_alg, ecb).decryptor().update(blk)
        if not _is_valid_media_head(p):
            return False
    return True


def dpapi_protect(raw: bytes) -> bytes:
    """Encrypt bytes with Windows DPAPI (CurrentUser scope). Returns b'' on non-Windows/error."""
    if os.name != "nt" or not raw:
        return b""
    try:
        crypt32 = ct.WinDLL("crypt32", use_last_error=True)
        kernel32 = ct.WinDLL("kernel32", use_last_error=True)
        crypt32.CryptProtectData.argtypes = [
            ct.POINTER(_DataBlob),
            wt.LPCWSTR,
            ct.c_void_p,
            ct.c_void_p,
            ct.c_void_p,
            wt.DWORD,
            ct.POINTER(_DataBlob),
        ]
        crypt32.CryptProtectData.restype = wt.BOOL
        kernel32.LocalFree.argtypes = [ct.c_void_p]
        kernel32.LocalFree.restype = ct.c_void_p

        buf = ct.create_string_buffer(raw, len(raw))
        in_blob = _DataBlob(len(raw), ct.cast(buf, ct.POINTER(ct.c_char)))
        out_blob = _DataBlob()
        # CRYPTPROTECT_UI_FORBIDDEN = 0x1
        if not crypt32.CryptProtectData(
            ct.byref(in_blob), "LINE-Vault-EIMG", None, None, None, 0x1, ct.byref(out_blob)
        ):
            return b""
        try:
            return ct.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            kernel32.LocalFree(out_blob.pbData)
    except (OSError, AttributeError, ValueError):
        return b""


def dpapi_unprotect(blob: bytes) -> bytes | None:
    """Decrypt Windows DPAPI bytes protected for the current Windows user."""
    if os.name != "nt" or not blob:
        return None
    try:
        crypt32 = ct.WinDLL("crypt32", use_last_error=True)
        kernel32 = ct.WinDLL("kernel32", use_last_error=True)
        crypt32.CryptUnprotectData.argtypes = [
            ct.POINTER(_DataBlob),
            ct.c_void_p,
            ct.c_void_p,
            ct.c_void_p,
            ct.c_void_p,
            wt.DWORD,
            ct.POINTER(_DataBlob),
        ]
        crypt32.CryptUnprotectData.restype = wt.BOOL
        kernel32.LocalFree.argtypes = [ct.c_void_p]
        kernel32.LocalFree.restype = ct.c_void_p

        buf = ct.create_string_buffer(blob, len(blob))
        in_blob = _DataBlob(len(blob), ct.cast(buf, ct.POINTER(ct.c_char)))
        out_blob = _DataBlob()
        if not crypt32.CryptUnprotectData(
            ct.byref(in_blob), None, None, None, None, 0x1, ct.byref(out_blob)
        ):
            return None
        try:
            return ct.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            kernel32.LocalFree(out_blob.pbData)
    except (OSError, AttributeError, ValueError):
        return None


def collect_eimg_probe_blocks(
    cache_root: Path | None = None,
    extra_blocks: list[bytes] | None = None,
    max_files: int = 400,
) -> list[bytes]:
    """Collect up to 3 distinct encrypted 16-byte first blocks from `.eimg` files."""
    counts: collections.Counter[bytes] = collections.Counter()
    if extra_blocks:
        for blk in extra_blocks:
            if isinstance(blk, (bytes, bytearray)) and len(blk) == 16 and not _is_valid_media_head(bytes(blk)):
                counts[bytes(blk)] += 100

    if cache_root is None:
        local_appdata = os.environ.get("LOCALAPPDATA", "")
        if local_appdata:
            cand = Path(local_appdata) / "LINE" / "Cache"
            if cand.is_dir():
                cache_root = cand

    if cache_root is not None and cache_root.is_dir():
        inspected = 0
        try:
            for p in cache_root.rglob("*.eimg"):
                if not p.is_file():
                    continue
                try:
                    sz = p.stat().st_size
                    if sz < 32 or (sz % 16) != 0:
                        continue
                    with open(p, "rb") as f:
                        head = f.read(16)
                    if len(head) == 16 and not _is_valid_media_head(head):
                        counts[head] += 1
                        inspected += 1
                except OSError:
                    continue
                if len(counts) >= 2 and inspected >= 60:
                    break
                if inspected >= max_files:
                    break
        except OSError:
            pass

    return [blk for blk, _ in counts.most_common(3)]


def _scan_process_for_eimg_key(
    pid: int,
    probe_blocks: list[bytes],
    *,
    max_seconds: float = 12.0,
) -> bytes | None:
    """Scan running LINE.exe private memory for the 16-byte AES-128-ECB `.eimg` key."""
    if os.name != "nt" or not pid or not probe_blocks:
        return None

    cA = probe_blocks[0]
    cB = probe_blocks[1] if len(probe_blocks) >= 2 else None
    cC = probe_blocks[2] if len(probe_blocks) >= 3 else None

    kernel = ct.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    kernel.OpenProcess.restype = wt.HANDLE
    kernel.CloseHandle.argtypes = [wt.HANDLE]
    kernel.VirtualQueryEx.argtypes = [wt.HANDLE, ct.c_void_p, ct.POINTER(_MemBasicInfo), ct.c_size_t]
    kernel.VirtualQueryEx.restype = ct.c_size_t
    kernel.ReadProcessMemory.argtypes = [
        wt.HANDLE,
        ct.c_void_p,
        ct.c_void_p,
        ct.c_size_t,
        ct.POINTER(ct.c_size_t),
    ]
    kernel.ReadProcessMemory.restype = wt.BOOL

    handle = kernel.OpenProcess(0x0400 | 0x0010, False, int(pid))
    if not handle:
        return None

    t0 = time.monotonic()
    ecb = modes.ECB()
    aes_cls = algorithms.AES
    cipher_cls = Cipher
    set_fn = set

    def _matches(k: bytes) -> bool:
        d = cipher_cls(aes_cls(k), ecb).decryptor()
        pA = d.update(cA)
        if not _is_valid_media_head(pA):
            return False
        if cB is not None:
            pB = d.update(cB)
            if not _is_valid_media_head(pB):
                return False
        if cC is not None:
            pC = d.update(cC)
            if not _is_valid_media_head(pC):
                return False
        return True

    try:
        regions: list[tuple[int, int]] = []
        addr = 0
        while addr < 0x7FFFFFFF0000:
            info = _MemBasicInfo()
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
                regions.append((int(info.base or 0), int(info.region_size)))
            addr = nxt

        # Pass 1: Windows Heap chunk-aligned 16-byte allocations (~0.35s across full process)
        for base, rsize in regions:
            if time.monotonic() - t0 > max_seconds * 0.6:
                break
            buf = ct.create_string_buffer(rsize)
            rec = ct.c_size_t()
            if not kernel.ReadProcessMemory(handle, ct.c_void_p(base), buf, rsize, ct.byref(rec)):
                continue
            raw = bytes(buf.raw[: rec.value])
            n = len(raw)
            for match in _HEAP_HDR_RE.finditer(raw):
                off = match.end()
                if (off & 15) != 0 or off + 16 > n:
                    continue
                if (raw[off + 6] == 0 and raw[off + 7] == 0) or (raw[off + 14] == 0 and raw[off + 15] == 0):
                    continue
                cand = raw[off : off + 16]
                if len(set_fn(cand)) < 11:
                    continue
                if _matches(cand):
                    return cand

        # Pass 2: Fallback general 16-byte aligned high-entropy scan within remaining time budget
        for base, rsize in regions:
            if time.monotonic() - t0 > max_seconds:
                break
            if rsize > 4 * 1024 * 1024:
                continue
            buf = ct.create_string_buffer(rsize)
            rec = ct.c_size_t()
            if not kernel.ReadProcessMemory(handle, ct.c_void_p(base), buf, rsize, ct.byref(rec)):
                continue
            raw = bytes(buf.raw[: rec.value])
            n = len(raw) - 16
            for off in range(0, n + 1, 16):
                if (raw[off + 6] == 0 and raw[off + 7] == 0) or (raw[off + 14] == 0 and raw[off + 15] == 0):
                    continue
                cand = raw[off : off + 16]
                if len(set_fn(cand)) < 11:
                    continue
                if _matches(cand):
                    return cand
    finally:
        kernel.CloseHandle(handle)
    return None


def acquire_eimg_key(
    cache_root: Path | None = None,
    vault_dir: Path | None = None,
    pid: int | None = None,
    probe_blocks: list[bytes] | None = None,
    max_seconds: float = 12.0,
) -> bytes | None:
    """Acquire and DPAPI-cache the current LINE account's 16-byte AES-128-ECB `.eimg` key."""
    cache_id = str(vault_dir.resolve()) if vault_dir is not None else "default"
    dpapi_path = (vault_dir / ".line_eimg_key.dpapi") if vault_dir is not None else None
    fast_probes = [
        bytes(b)
        for b in (probe_blocks or [])
        if isinstance(b, (bytes, bytearray)) and len(b) == 16 and not _is_valid_media_head(bytes(b))
    ]

    with _KEY_LOCK:
        # 1. Fast in-memory cache check (avoid filesystem walk when caller supplied a probe block)
        mem_key = _CACHED_KEYS.get(cache_id)
        if mem_key and fast_probes and validate_eimg_key(mem_key, fast_probes[:2]):
            return mem_key

        # 2. Fast DPAPI disk cache check before walking LINE Cache
        if dpapi_path is not None and dpapi_path.is_file() and fast_probes:
            try:
                unprot = dpapi_unprotect(dpapi_path.read_bytes())
                if unprot and len(unprot) == 16 and validate_eimg_key(unprot, fast_probes[:2]):
                    _CACHED_KEYS[cache_id] = unprot
                    return unprot
            except OSError:
                pass

        probes = collect_eimg_probe_blocks(cache_root=cache_root, extra_blocks=probe_blocks)
        if not probes:
            return None

        if mem_key and validate_eimg_key(mem_key, probes[:2]):
            return mem_key

        if dpapi_path is not None and dpapi_path.is_file():
            try:
                unprot = dpapi_unprotect(dpapi_path.read_bytes())
                if unprot and len(unprot) == 16 and validate_eimg_key(unprot, probes[:2]):
                    _CACHED_KEYS[cache_id] = unprot
                    return unprot
            except OSError:
                pass

        # 3. Live LINE.exe process memory discovery (requires >=2 probes when available)
        if os.name != "nt":
            return None
        eff_pid = pid
        if eff_pid is None:
            from line_vault.line_reader import find_line_process_pid

            eff_pid = find_line_process_pid()
        if not eff_pid:
            return None

        # Require at least 2 distinct blocks if possible to guarantee negligible false positives
        key = _scan_process_for_eimg_key(eff_pid, probes, max_seconds=max_seconds)
        if key and len(key) == 16:
            _CACHED_KEYS[cache_id] = key
            if dpapi_path is not None:
                blob = dpapi_protect(key)
                if blob:
                    try:
                        dpapi_path.parent.mkdir(parents=True, exist_ok=True)
                        dpapi_path.write_bytes(blob)
                    except OSError:
                        pass
            return key
    return None
