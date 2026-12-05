"""Tests for LINE OBS direct media downloader (`line_vault.obs_downloader`) and API endpoint."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from line_vault.archiver import MediaArchiver
from line_vault.db import VaultDB
from line_vault.obs_downloader import (
    ObsSession,
    batch_download_pending_obs_media,
    build_obs_candidate_urls,
    download_and_archive_obs_media,
    extract_raw_line_message_id,
)
from line_vault.server import create_server


def _sample_jpeg() -> bytes:
    return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + b"Z" * 48 + b"\xff\xd9"


def _fake_session() -> ObsSession:
    return ObsSession(
        access_token="eyJ" + "A" * 450,
        application_header="DESKTOPWIN\t26.6.0.4004\tWINDOWS\t10.0.26300",
        user_agent="Line/26.6.0.4004",
        pid=1234,
        acquired_at=time.monotonic(),
    )


def test_extract_raw_line_message_id_and_urls():
    assert extract_raw_line_message_id("line_655d966a_643624901374378291") == "643624901374378291"
    assert extract_raw_line_message_id("643624901374378291") == "643624901374378291"
    assert extract_raw_line_message_id("msg_txt_abc123") == ""

    assert build_obs_candidate_urls("643624901374378291", "c12345") == [
        "https://obs.line-apps.com/r/talk/m/643624901374378291"
    ]
    assert build_obs_candidate_urls("643624901374378291", "u12345", has_e2ee_key=True) == [
        "https://obs.line-apps.com/r/talk/em/643624901374378291",
        "https://obs.line-apps.com/r/talk/m/643624901374378291",
    ]
    assert build_obs_candidate_urls("643629833926214135", "m6c45506c576ebf3287a6adbf89d6b6fb") == [
        "https://obs.line-apps.com/r/g2/m/643629833926214135"
    ]


def test_download_and_batch_obs_media(tmp_path: Path):
    vault_dir = tmp_path / "vault_obs"
    db = VaultDB(vault_dir / "vault.db")
    archiver = MediaArchiver(vault_dir, db)
    now_ms = int(time.time() * 1000)
    jpg = _sample_jpeg()
    try:
        db.upsert_chat("c_group1", "專案群", "group")
        db.upsert_message(
            "line_00000001_643624901374378291",
            "c_group1",
            "u1",
            "Alice",
            now_ms - 3600_000,
            "image",
            media_status="cached_pending",
        )
        db.upsert_message(
            "line_00000001_643624901374378292",
            "c_group1",
            "u1",
            "Alice",
            now_ms - 7200_000,
            "image",
            media_status="pending",
        )
        db.upsert_message(
            "line_00000001_643624901374378293",
            "c_group1",
            "u1",
            "Alice",
            now_ms - 10800_000,
            "image",
            media_status="pending",
        )

        def fake_fetch(url: str, sess: ObsSession):
            if url.endswith("8291"):
                return 200, jpg, "image/jpeg"
            if url.endswith("8292"):
                return 404, b"", ""
            return 429, b"", ""

        res = batch_download_pending_obs_media(
            archiver,
            chat_id="c_group1",
            max_items=10,
            delay_s=0.0,
            session=_fake_session(),
            fetcher=fake_fetch,
        )
        assert res["status"] == "ok"
        assert res["downloaded"] == 1
        assert res["expired"] == 1
        assert res["stopped_reason"] == "rate_limited"
        assert db.has_original_media("line_00000001_643624901374378291") is True

        # Calling single download again on already-archived item is a no-op
        res_dup = download_and_archive_obs_media(
            archiver,
            message_id="line_00000001_643624901374378291",
            chat_id="c_group1",
            session=_fake_session(),
            fetcher=fake_fetch,
        )
        assert res_dup["status"] == "already_archived"
    finally:
        db.close()


def test_http_download_original_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost,::1")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost,::1")

    jpg = _sample_jpeg()
    vault_dir = tmp_path / "vault_http_obs"
    server = create_server(vault_dir=vault_dir, host="127.0.0.1", port=0, enable_auto_updater=False)
    server.db.upsert_chat("c_http1", "測試群", "group")
    server.db.upsert_message(
        "line_00000002_643624901374378999",
        "c_http1",
        "u1",
        "Bob",
        int(time.time() * 1000) - 1000,
        "image",
        media_status="cached_pending",
    )

    monkeypatch.setattr("line_vault.obs_downloader.acquire_line_obs_session", lambda **kw: _fake_session())
    monkeypatch.setattr("line_vault.obs_downloader._fetch_obs_bytes", lambda url, sess, **kw: (200, jpg, "image/jpeg"))

    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/media/download-original",
            data=json.dumps({"message_id": "line_00000002_643624901374378999", "chat_id": "c_http1"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            assert data["success"] is True
            assert data["status"] == "archived"
            assert data["media"]["source_role"] == "original"
            assert data["media"]["size_bytes"] == len(jpg)

        # Verify /api/status exposes obs_progress and /api/obs/cancel responds cleanly
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5) as r_st:
            st_data = json.loads(r_st.read().decode("utf-8"))
            assert "obs_progress" in st_data
            assert st_data["obs_progress"]["running"] is False

        req_cancel = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/obs/cancel",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_cancel, timeout=5) as r_can:
            can_data = json.loads(r_can.read().decode("utf-8"))
            assert can_data["success"] is True

        # Verify modular static assets are served
        for asset in ("/lightbox.js", "/settings_tabs.js"):
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{asset}", timeout=5) as r_js:
                assert r_js.status == 200
                assert len(r_js.read()) > 500
    finally:
        server.shutdown()
        server.server_close()
        server.db.close()


def test_build_x_talk_meta_header_produces_valid_base64_json():
    import base64

    from line_vault.obs_downloader import build_x_talk_meta_header

    hdr = build_x_talk_meta_header("643624901374378291", "u1234567890abcdef")
    assert hdr
    decoded = json.loads(base64.b64decode(hdr).decode("ascii"))
    assert "message" in decoded
    inner = base64.b64decode(decoded["message"])
    assert b"643624901374378291" in inner
    assert b"u1234567890abcdef" in inner
    assert build_x_talk_meta_header("not_numeric", "u123") == ""
