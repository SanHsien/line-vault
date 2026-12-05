"""Tests for LINE Desktop local `.eimg` AES-128-ECB decryption and self-healing."""

from __future__ import annotations

import os
import threading
import urllib.request
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from line_vault.archiver import MediaArchiver
from line_vault.db import VaultDB
from line_vault.eimg_crypto import (
    decrypt_eimg_bytes,
    dpapi_protect,
    dpapi_unprotect,
    validate_eimg_key,
)
from line_vault.server import create_server


def _encrypt_eimg_aes128_ecb(plain: bytes, key: bytes) -> bytes:
    pad_len = 16 - (len(plain) % 16)
    padded = plain + bytes([pad_len]) * pad_len
    enc = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return enc.update(padded) + enc.finalize()


def _sample_jpeg(tag: bytes = b"A") -> bytes:
    return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + tag * 32 + b"\xff\xd9"


def _sample_png() -> bytes:
    return bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
        "890000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082"
    )


def test_decrypt_eimg_bytes_roundtrip_and_validation():
    key = bytes(range(0x10, 0x20))
    wrong_key = bytes(range(0x20, 0x30))

    jpg = _sample_jpeg(b"X")
    png = _sample_png()
    c_jpg = _encrypt_eimg_aes128_ecb(jpg, key)
    c_png = _encrypt_eimg_aes128_ecb(png, key)

    assert decrypt_eimg_bytes(c_jpg, key) == jpg
    assert decrypt_eimg_bytes(c_png, key) == png
    assert decrypt_eimg_bytes(c_jpg, wrong_key) is None
    assert decrypt_eimg_bytes(c_jpg[:-1], key) is None
    assert decrypt_eimg_bytes(c_jpg, b"short") is None

    assert validate_eimg_key(key, [c_jpg[:16], c_png[:16]]) is True
    assert validate_eimg_key(wrong_key, [c_jpg[:16], c_png[:16]]) is False


def test_dpapi_roundtrip_on_windows():
    if os.name != "nt":
        return
    secret = bytes(range(0xA0, 0xB0))
    blob = dpapi_protect(secret)
    assert blob and blob != secret
    assert dpapi_unprotect(blob) == secret


def test_archiver_decrypts_eimg_thumbnail(tmp_path: Path):
    key = bytes(range(0x31, 0x41))
    jpg = _sample_jpeg(b"T")
    enc_thumb = tmp_path / "sample.eimg"
    enc_thumb.write_bytes(_encrypt_eimg_aes128_ecb(jpg, key))

    vault_dir = tmp_path / "vault"
    db = VaultDB(vault_dir / "vault.db")
    archiver = MediaArchiver(vault_dir, db)
    try:
        res = archiver.scan_and_archive_line_cache(
            chat_id="c_test_eimg",
            message_id="m_eimg_1",
            cache_root=tmp_path,
            thumb_path=enc_thumb,
            eimg_key=key,
        )
        assert res["status"] == "cached_pending"
        rel = res["media"]["vault_rel_path"]
        saved = (vault_dir / rel).read_bytes()
        assert saved == jpg
    finally:
        db.close()


def test_server_self_heals_legacy_encrypted_eimg_thumbnail(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost,::1")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost,::1")

    key = bytes(range(0x51, 0x61))
    jpg = _sample_jpeg(b"H")
    c_jpg = _encrypt_eimg_aes128_ecb(jpg, key)

    vault_dir = tmp_path / "vault_heal"
    media_dir = vault_dir / "media" / "c_heal"
    media_dir.mkdir(parents=True, exist_ok=True)
    enc_file = media_dir / "m_heal_thumb.jpg"
    enc_file.write_bytes(c_jpg)

    server = create_server(vault_dir=vault_dir, host="127.0.0.1", port=0, enable_auto_updater=False)
    server.db.upsert_chat("c_heal", "Test Heal Chat", "group")
    server.db.upsert_message("m_heal", "c_heal", "u1", "Alice", 1796000000000, "image", media_status="cached_pending")
    server.db.register_media(
        media_id="m_heal_thumb",
        message_id="m_heal",
        chat_id="c_heal",
        media_type="image",
        file_name="thumb.jpg",
        mime_type="image/jpeg",
        format_name="jpeg",
        size_bytes=len(c_jpg),
        sha256="0" * 64,
        vault_rel_path="media/c_heal/m_heal_thumb.jpg",
        source_role="thumbnail",
    )

    monkeypatch.setattr("line_vault.eimg_crypto.acquire_eimg_key", lambda **kwargs: key)

    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/media/file/m_heal_thumb", timeout=5) as resp:
            assert resp.status == 200
            assert resp.headers.get("Content-Type") == "image/jpeg"
            body = resp.read()
            assert body == jpg
        # Verify file on disk was atomically self-healed to plaintext JPEG
        assert enc_file.read_bytes() == jpg
    finally:
        server.shutdown()
        server.server_close()
        server.db.close()
