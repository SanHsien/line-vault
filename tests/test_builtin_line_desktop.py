"""Tests for built-in LINE snapshot capture, client build check, and Win32 desktop actor."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import struct
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from line_vault.archiver import MediaArchiver
from line_vault.db import VaultDB
from line_vault.line_client_compat import verify_client_build
from line_vault.line_desktop_actor import (
    BuiltinLineDesktopActor,
    LineDesktopError,
    LineWindowTarget,
    WindowBounds,
    hold_line_operation_lock,
)
from line_vault.line_reader import (
    _md5,
    _page_iv,
    decrypt_edb_and_wal_to_sqlite_with_meta,
    derive_edb_key,
    open_sqlite_from_bytes,
)
from line_vault.line_snapshot import SnapshotError, _wal_checksum, capture_snapshot, validate_wal
from line_vault.server import create_server


def _encrypt_wx_page(plain_page: bytes, base_key: bytes, page_no: int) -> bytes:
    key = _md5(base_key + struct.pack("<I", page_no) + b"sAlT")
    enc = Cipher(algorithms.AES(key), modes.CBC(_page_iv(page_no))).encryptor()
    if page_no == 1:
        body = plain_page[16:]
        ct_body = enc.update(body) + enc.finalize()
        return b"wxSQLite" + ct_body[:8] + plain_page[16:24] + ct_body[8:]
    return enc.update(plain_page) + enc.finalize()


def _build_wal_bytes(
    frames: list[tuple[int, int, bytes]],
    *,
    page_size: int = 4096,
    salt1: int = 0x11223344,
    salt2: int = 0x55667788,
    trailing_raw: bytes = b"",
) -> bytes:
    header_prefix = struct.pack(">IIIIII", 0x377F0682, 3_007_000, page_size, 0, salt1, salt2)
    c1, c2 = _wal_checksum(header_prefix, big_endian=False)
    out = bytearray(header_prefix + struct.pack(">II", c1, c2))
    for pno, commit_pages, payload in frames:
        f_prefix = struct.pack(">II", pno, commit_pages)
        c1, c2 = _wal_checksum(f_prefix + payload, big_endian=False, state=(c1, c2))
        f_hdr = struct.pack(">IIIIII", pno, commit_pages, salt1, salt2, c1, c2)
        out.extend(f_hdr)
        out.extend(payload)
    out.extend(trailing_raw)
    return bytes(out)


def test_snapshot_capture_validates_committed_wal_and_discards_stale_tail(tmp_path: Path):
    sql_path = tmp_path / "plain.sqlite"
    conn = sqlite3.connect(str(sql_path))
    conn.execute("PRAGMA page_size = 4096")
    conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, val TEXT)")
    conn.execute("INSERT INTO items VALUES (1, 'v1')")
    conn.commit()
    conn.close()
    v1_bytes = sql_path.read_bytes()

    conn = sqlite3.connect(str(sql_path))
    conn.execute("UPDATE items SET val = 'v2_from_committed_wal' WHERE id = 1")
    conn.commit()
    conn.close()
    v2_bytes = sql_path.read_bytes()

    base_key = derive_edb_key(b"0123456789abcdef0123456789abcdef")
    num_pages = len(v1_bytes) // 4096
    edb_buf = bytearray()
    for pno in range(1, num_pages + 1):
        off = (pno - 1) * 4096
        edb_buf.extend(_encrypt_wx_page(v1_bytes[off : off + 4096], base_key, pno))

    edb_path = tmp_path / "chat.edb"
    edb_path.write_bytes(bytes(edb_buf))

    # Build a WAL containing committed v2 pages + an uncommitted frame + a stale salt_mismatch frame
    wal_frames: list[tuple[int, int, bytes]] = []
    v2_pages = len(v2_bytes) // 4096
    for pno in range(1, v2_pages + 1):
        off = (pno - 1) * 4096
        enc_p = _encrypt_wx_page(v2_bytes[off : off + 4096], base_key, pno)
        commit_flag = v2_pages if pno == v2_pages else 0
        wal_frames.append((pno, commit_flag, enc_p))

    # Append a stale-salt frame at the tail (should be discarded cleanly without corrupting page 2)
    stale_hdr = struct.pack(">IIIIII", 2, 0, 0xDEADBEEF, 0xCAFEBABE, 0, 0)
    stale_tail = stale_hdr + (b"\xAA" * 4096)
    wal_bytes = _build_wal_bytes(wal_frames, trailing_raw=stale_tail)
    (tmp_path / "chat.edb-wal").write_bytes(wal_bytes)

    decrypted, meta = decrypt_edb_and_wal_to_sqlite_with_meta(edb_path, base_key)
    assert meta["sourceStable"] is True
    assert meta["wal"]["sourceState"] == "committed"
    assert meta["wal"]["committedFrames"] == v2_pages
    assert meta["wal"]["tailReason"] == "salt_mismatch"
    assert meta["wal"]["tailBytesDiscarded"] == len(stale_tail)

    for use_fallback in (False, True):
        with open_sqlite_from_bytes(decrypted, force_tempfile=use_fallback) as mem:
            row = mem.execute("SELECT val FROM items WHERE id = 1").fetchone()
            assert row == ("v2_from_committed_wal",)


def test_snapshot_reports_invalid_wal_instead_of_silently_hiding_it(tmp_path: Path):
    sql_path = tmp_path / "plain2.sqlite"
    conn = sqlite3.connect(str(sql_path))
    conn.execute("PRAGMA page_size = 4096")
    conn.execute("CREATE TABLE t (x TEXT)")
    conn.execute("INSERT INTO t VALUES ('ok')")
    conn.commit()
    conn.close()
    raw_sql = sql_path.read_bytes()

    base_key = derive_edb_key(b"fedcba9876543210fedcba9876543210")
    edb_buf = bytearray()
    for pno in range(1, len(raw_sql) // 4096 + 1):
        off = (pno - 1) * 4096
        edb_buf.extend(_encrypt_wx_page(raw_sql[off : off + 4096], base_key, pno))

    edb_path = tmp_path / "corrupt_wal.edb"
    edb_path.write_bytes(bytes(edb_buf))
    (tmp_path / "corrupt_wal.edb-wal").write_bytes(b"NOT_A_VALID_WAL_HEADER_AT_ALL_0123456789")

    with pytest.raises(SnapshotError) as exc_info:
        validate_wal(b"short", 4096)
    assert exc_info.value.code == "WAL_HEADER_INVALID"

    _, committed_wal, meta = capture_snapshot(edb_path, tolerate_invalid_wal=True)
    assert committed_wal is None
    assert meta["wal"]["sourceState"] == "invalid"
    assert meta["wal"]["error"] == "WAL_HEADER_INVALID"


def test_client_build_manifest_verification_and_privacy(tmp_path: Path):
    fake_exe = tmp_path / "LINE.exe"
    payload = b"MZ" + b"\x90" * 510
    fake_exe.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()

    unverified = verify_client_build(fake_exe)
    assert unverified["found"] is True
    assert unverified["verified"] is False
    assert unverified["code"] == "LINE_BUILD_UNVERIFIED"
    assert str(fake_exe) not in json.dumps(unverified)

    custom_builds = ({"version": "26.9.0.1", "bytes": len(payload), "sha256": digest},)
    verified = verify_client_build(fake_exe, builds=custom_builds)
    assert verified["verified"] is True
    assert verified["version"] == "26.9.0.1"
    assert verified["code"] == "LINE_BUILD_VERIFIED"


class _FakeDesktopBackend:
    """Deterministic in-memory mock for Win32LineBackend."""

    def __init__(self) -> None:
        self.pid: int | None = 42424
        self.windows: list[LineWindowTarget] = [
            LineWindowTarget(
                hwnd=1001,
                pid=42424,
                title="LINE",
                class_name="Qt653QWindowIcon",
                kind="main",
                bounds=WindowBounds(100, 100, 1024, 768),
            )
        ]
        self.calls: list[tuple] = []

    def find_pid(self) -> int | None:
        return self.pid

    def list_line_windows(self, pid: int | None = None) -> list[LineWindowTarget]:
        return list(self.windows)

    def acquire_target(self, chat_name: str | None = None, *, require_detached: bool = False) -> LineWindowTarget:
        if not self.pid:
            raise LineDesktopError("LINE_NOT_RUNNING", "LINE not running")
        if chat_name:
            detached = [w for w in self.windows if w.kind == "detached_chat" and w.title == chat_name]
            if len(detached) == 1:
                self.calls.append(("acquire_detached", chat_name))
                return detached[0]
        if require_detached:
            raise LineDesktopError("LINE_DETACHED_WINDOW_REQUIRED", "Detached window required")
        mains = [w for w in self.windows if w.kind == "main"]
        if len(mains) != 1:
            raise LineDesktopError("LINE_TARGET_NOT_UNIQUE", "Main window not unique")
        self.calls.append(("acquire_main", chat_name))
        return mains[0]

    def select_chat_in_main_window(self, main_target: LineWindowTarget, chat_name: str) -> LineWindowTarget:
        self.calls.append(("select_chat", chat_name))
        return main_target

    def stage_composer_text(self, target: LineWindowTarget, message: str) -> None:
        self.calls.append(("stage_text", target.kind, message))

    def press_composer_enter(self, target: LineWindowTarget) -> None:
        self.calls.append(("press_enter", target.kind))

    def stage_file_in_open_dialog(self, target: LineWindowTarget, file_path: Path) -> None:
        self.calls.append(("stage_file", str(file_path.name)))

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
        self.calls.append(("click_msg", target.kind, content_type, file_name, is_mine))
        return {"item_clicked": True, "steps": 1, "ymd": "2026-12-05"}


def test_operation_lock_blocks_reentrant_access(tmp_path: Path):
    lock_file = tmp_path / ".line_operation.lock"
    entered = threading.Event()
    release = threading.Event()

    def _holder():
        with hold_line_operation_lock(lock_file):
            entered.set()
            release.wait(timeout=5.0)

    t = threading.Thread(target=_holder)
    t.start()
    assert entered.wait(timeout=2.0)
    try:
        with pytest.raises(LineDesktopError) as exc_info:
            with hold_line_operation_lock(lock_file):
                pass
        assert exc_info.value.code == "LINE_BUSY"
    finally:
        release.set()
        t.join(timeout=2.0)


def test_desktop_actor_prefers_detached_guards_ambiguous_names_and_verifies_idempotent_receipt(
    tmp_path: Path,
):
    vault_dir = tmp_path / "vault"
    db = VaultDB(vault_dir / "vault.db")
    archiver = MediaArchiver(vault_dir, db)
    backend = _FakeDesktopBackend()

    db.upsert_chat("c_alpha", "研發核心群", "group", monitored=True)
    db.upsert_chat("c_dup_1", "王小明", "direct", monitored=True)
    db.upsert_chat("c_dup_2", "王小明", "direct", monitored=True)

    delivered_counter = {"n": 0}

    def fake_sync(chat_name: str, since_ms: int) -> None:
        # Simulate LINE writing our sent message to the local DB right after Return
        if chat_name == "研發核心群" and any(c[0] == "press_enter" for c in backend.calls):
            delivered_counter["n"] += 1
            if delivered_counter["n"] == 1:
                db.upsert_message(
                    message_id="line_sent_9001",
                    chat_id="c_alpha",
                    sender_id="u_self",
                    sender_name="我",
                    timestamp_ms=since_ms + 120,
                    content_type="text",
                    text_content="收到，週五前提交初版",
                )

    actor = BuiltinLineDesktopActor(
        vault_dir,
        db,
        archiver,
        backend=backend,
        sync_callback=fake_sync,
    )

    # 1. Ambiguous duplicate chat name without detached window is blocked
    with pytest.raises(LineDesktopError) as amb_err:
        actor.open_chat("c_dup_1", expected_chat_name="王小明")
    assert amb_err.value.code == "LINE_DETACHED_WINDOW_REQUIRED"

    # 2. When a detached window with exact title exists, it is preferred directly without main search
    backend.windows.append(
        LineWindowTarget(
            hwnd=2002,
            pid=42424,
            title="研發核心群",
            class_name="Qt653QWindowIcon",
            kind="detached_chat",
            bounds=WindowBounds(200, 200, 520, 680),
        )
    )
    opened = actor.open_chat("c_alpha", expected_chat_name="研發核心群")
    assert opened["status"] == "OPENED"
    assert opened["window_kind"] == "detached_chat"
    assert ("select_chat", "研發核心群") not in backend.calls

    # 3. Default manual stage does NOT press Enter
    staged = actor.stage_or_send_reply(
        chat_id="c_alpha",
        expected_chat_name="研發核心群",
        message="這是草稿第一行\n第二行",
        auto_send=False,
    )
    assert staged["status"] == "DRAFTED"
    assert staged["send_dispatched"] is False
    assert not any(c[0] == "press_enter" for c in backend.calls)

    # 4. Auto-send without explicit confirmation is rejected
    with pytest.raises(LineDesktopError) as conf_err:
        actor.stage_or_send_reply(
            chat_id="c_alpha",
            expected_chat_name="研發核心群",
            message="收到，週五前提交初版",
            auto_send=True,
            confirmed=False,
        )
    assert conf_err.value.code == "LINE_CONFIRMATION_REQUIRED"

    # 5. Confirmed auto-send dispatches once, verifies local receipt, and blocks duplicate replay
    sent = actor.stage_or_send_reply(
        chat_id="c_alpha",
        expected_chat_name="研發核心群",
        message="收到，週五前提交初版",
        auto_send=True,
        confirmed=True,
        idempotency_key="idem_key_001",
    )
    assert sent["status"] == "RECORDED_LOCAL"
    assert sent["local_record_verified"] is True
    assert sent["reused"] is False
    assert sent["receipt"]["message_id"] == "line_sent_9001"
    enter_count_after_first = sum(1 for c in backend.calls if c[0] == "press_enter")
    assert enter_count_after_first == 1

    replayed = actor.stage_or_send_reply(
        chat_id="c_alpha",
        expected_chat_name="研發核心群",
        message="收到，週五前提交初版",
        auto_send=True,
        confirmed=True,
        idempotency_key="idem_key_001",
    )
    assert replayed["status"] == "RECORDED_LOCAL"
    assert replayed["reused"] is True
    assert sum(1 for c in backend.calls if c[0] == "press_enter") == enter_count_after_first

    # Same idempotency key with different text is rejected
    with pytest.raises(LineDesktopError) as key_err:
        actor.stage_or_send_reply(
            chat_id="c_alpha",
            expected_chat_name="研發核心群",
            message="竄改後的不同文字",
            auto_send=True,
            confirmed=True,
            idempotency_key="idem_key_001",
        )
    assert key_err.value.code == "LINE_SEND_KEY_CONFLICT"
    db.close()


def test_http_line_desktop_endpoints_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost,::1")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost,::1")

    vault_dir = tmp_path / "vault_http"
    backend = _FakeDesktopBackend()
    server = create_server(vault_dir=vault_dir, host="127.0.0.1", port=0, desktop_backend=backend)
    port = server.server_address[1]
    base_url = f"http://127.0.0.1:{port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        server.db.upsert_chat("c_http_1", "客戶交付群", "group", monitored=True)
        server.db.upsert_message(
            message_id="msg_1",
            chat_id="c_http_1",
            sender_id="u_1",
            sender_name="成員",
            timestamp_ms=1730000000000,
            content_type="file",
            text_content="spec.pdf",
            media_status="archived",
            file_name="spec.pdf",
        )
        sample_file = vault_dir / "media" / "c_http_1" / "spec.pdf"
        sample_file.parent.mkdir(parents=True, exist_ok=True)
        sample_file.write_bytes(b"%PDF-1.4 test")
        server.db.register_media(
            media_id="m_http_spec",
            message_id="msg_1",
            chat_id="c_http_1",
            media_type="file",
            file_name="spec.pdf",
            mime_type="application/pdf",
            format_name="pdf",
            size_bytes=13,
            sha256=hashlib.sha256(b"%PDF-1.4 test").hexdigest(),
            vault_rel_path="media/c_http_1/spec.pdf",
        )

        # GET /api/status includes line_desktop
        with urllib.request.urlopen(f"{base_url}/api/status") as r_st:
            st_data = json.loads(r_st.read().decode("utf-8"))
            assert st_data["line_desktop"]["line_running"] is True
            assert st_data["line_desktop"]["main_window_ready"] is True

        # POST /api/line-desktop/open-chat
        req_open = urllib.request.Request(
            f"{base_url}/api/line-desktop/open-chat",
            data=json.dumps({"chat_id": "c_http_1", "expected_chat_name": "客戶交付群"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_open) as r_open:
            open_data = json.loads(r_open.read().decode("utf-8"))
            assert open_data["success"] is True
            assert open_data["status"] == "OPENED"

        # POST /api/line-desktop/reply (stage mode)
        req_reply = urllib.request.Request(
            f"{base_url}/api/line-desktop/reply",
            data=json.dumps({
                "chat_id": "c_http_1",
                "expected_chat_name": "客戶交付群",
                "message": "您好，報價單已確認無誤",
                "mode": "stage",
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_reply) as r_rep:
            rep_data = json.loads(r_rep.read().decode("utf-8"))
            assert rep_data["success"] is True
            assert rep_data["status"] == "DRAFTED"
            assert rep_data["send_dispatched"] is False

        # POST /api/line-desktop/stage-file
        req_stage = urllib.request.Request(
            f"{base_url}/api/line-desktop/stage-file",
            data=json.dumps({
                "chat_id": "c_http_1",
                "expected_chat_name": "客戶交付群",
                "media_id": "m_http_spec",
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_stage) as r_sf:
            sf_data = json.loads(r_sf.read().decode("utf-8"))
            assert sf_data["success"] is True
            assert sf_data["status"] == "FILE_STAGED"
            assert sf_data["file_name"] == "spec.pdf"

        # Identity mismatch returns HTTP 409
        req_bad = urllib.request.Request(
            f"{base_url}/api/line-desktop/open-chat",
            data=json.dumps({"chat_id": "c_http_1", "expected_chat_name": "過期舊名稱"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as http_err:
            urllib.request.urlopen(req_bad)
        assert http_err.value.code == 409
    finally:
        server.shutdown()
        server.server_close()
        server.db.close()


def _make_png(width: int, height: int, payload_pad: int = 0) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    chunk_ihdr = struct.pack(">I", len(ihdr)) + b"IHDR" + ihdr + b"\x00\x00\x00\x00"
    pad_data = b"\x42" * payload_pad
    chunk_text = struct.pack(">I", len(pad_data)) + b"tEXt" + pad_data + b"\x00\x00\x00\x00"
    chunk_iend = struct.pack(">I", 0) + b"IEND" + b"\xae\x42\x60\x82"
    return b"\x89PNG\r\n\x1a\n" + chunk_ihdr + chunk_text + chunk_iend


def test_pending_original_upgrade_from_two_level_e2ee_cache_and_download_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify 2-level m/<hex>/*.eimg pickup, download-folder matching, and non-downgrade on resync."""
    import base64

    from line_vault.crypto import encrypt_e2ee_media
    from line_vault.line_reader import BuiltinLineReader, sniff_image_dimensions

    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost,::1")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost,::1")

    line_root = tmp_path / "LINE"
    data_dir = line_root / "Data"
    cache_dir = line_root / "Cache"
    dl_dir = tmp_path / "BatchDownloads"
    data_dir.mkdir(parents=True)
    cache_dir.mkdir(parents=True)
    dl_dir.mkdir(parents=True)

    thumb_png = _make_png(64, 64, payload_pad=120)
    orig_e2ee_png = _make_png(1280, 720, payload_pad=4096)
    orig_dl_png = _make_png(1920, 1080, payload_pad=5120)
    unrelated_dl_png = _make_png(800, 600, payload_pad=3333)
    assert sniff_image_dimensions(orig_dl_png) == (1920, 1080)

    chat_id = "c1234567890abcdef"
    chat_hash = hashlib.sha1(chat_id.encode("utf-8")).hexdigest()
    acct_bucket = cache_dir / ("a" * 40) / chat_hash / "m" / "7"
    acct_bucket.mkdir(parents=True)

    thumb1_path = acct_bucket / "thumb_1.eimg"
    thumb2_path = acct_bucket / "thumb_2.eimg"
    key1_b64 = base64.b64encode(b"\x11" * 32).decode("ascii")
    key2_b64 = base64.b64encode(b"\x22" * 32).decode("ascii")
    thumb1_path.write_bytes(encrypt_e2ee_media(thumb_png, key1_b64))
    thumb2_path.write_bytes(encrypt_e2ee_media(thumb_png, key2_b64))

    # Build a plaintext synthetic SQLite .edb with two image messages initially lacking originals
    edb_path = data_dir / "chat_main.edb"
    econn = sqlite3.connect(str(edb_path))
    econn.execute("CREATE TABLE _profile (_mid TEXT, _displayName TEXT)")
    econn.execute("CREATE TABLE _contact (_mid TEXT, _displayNameOverridden TEXT, _displayName TEXT)")
    econn.execute("CREATE TABLE _groupChat (_chatMid TEXT, _chatName TEXT)")
    econn.execute("INSERT INTO _groupChat VALUES (?, '設計交付群')", (chat_id,))
    econn.execute(
        "CREATE TABLE _message (_id TEXT, _chatId TEXT, _from TEXT, _createdTime INTEGER, "
        "_text TEXT, _contentType INTEGER, _contentMetadata TEXT, _contentInfo TEXT)"
    )
    meta1 = json.dumps({
        "FILE_SIZE": str(len(orig_e2ee_png)),
        "MEDIA_CONTENT_INFO": json.dumps({"fileSize": len(orig_e2ee_png), "width": 1280, "height": 720, "extension": "png"}),
    })
    info1 = json.dumps({"keyMaterial": key1_b64, "thumbPath": str(thumb1_path)})
    meta2 = json.dumps({
        "FILE_SIZE": str(len(orig_dl_png)),
        "MEDIA_CONTENT_INFO": json.dumps({"fileSize": len(orig_dl_png), "width": 1920, "height": 1080, "extension": "png"}),
    })
    info2 = json.dumps({"keyMaterial": key2_b64, "thumbPath": str(thumb2_path)})
    econn.execute(
        "INSERT INTO _message VALUES ('501', ?, 'u_alice', 1735000001000, '', 1, ?, ?)",
        (chat_id, meta1, info1),
    )
    econn.execute(
        "INSERT INTO _message VALUES ('502', ?, 'u_alice', 1735000002000, '', 1, ?, ?)",
        (chat_id, meta2, info2),
    )
    # Pad database >= 4096 bytes so find_candidate_main_edbs picks it up
    econn.execute("CREATE TABLE _pad (blob_data BLOB)")
    econn.execute("INSERT INTO _pad VALUES (?)", (b"\x00" * 8192,))
    econn.commit()
    econn.close()

    vault_dir = tmp_path / "vault_upg"
    db = VaultDB(vault_dir / "vault.db")
    archiver = MediaArchiver(vault_dir, db)

    # Initial sync (passing LINE/Data exercises sibling Cache resolution too!)
    reader = BuiltinLineReader(line_root=data_dir)
    first_sync = reader.run_native_sync(archiver)
    assert first_sync["decrypted_real_db"] is True

    msgs_before = db.search_messages(chat_id=chat_id)
    assert len(msgs_before) == 2
    assert all(m["media_status"] == "cached_pending" for m in msgs_before)
    assert all(m["source_role"] == "thumbnail" for m in msgs_before)

    # Now simulate: (1) LINE caches E2EE original for 501 in m/7/*.eimg; (2) user batch-saves 502 into dl_dir
    e2ee_orig_file = acct_bucket / "deadbeef1234567890.eimg"
    e2ee_orig_file.write_bytes(encrypt_e2ee_media(orig_e2ee_png, key1_b64))
    (dl_dir / "LINE_BATCH_502.png").write_bytes(orig_dl_png)
    (dl_dir / "random_unrelated.png").write_bytes(unrelated_dl_png)
    db.update_settings({"line_download_dir": str(dl_dir)})

    upg = reader.upgrade_pending_originals(archiver, chat_id=chat_id)
    assert upg["upgraded_total"] == 2
    assert upg["from_e2ee_cache"] == 1
    assert upg["from_download_dir"] == 1
    assert upg["remaining_pending"] == 0

    msgs_after = db.search_messages(chat_id=chat_id)
    # Must NOT duplicate rows after replacing thumbnails with originals
    assert len(msgs_after) == 2
    assert all(m["media_status"] == "archived" for m in msgs_after)
    assert all(m["source_role"] == "original" for m in msgs_after)
    sizes = {m["message_id"]: m["media_size_bytes"] for m in msgs_after}
    assert sizes[f"line_{chat_id[-8:]}_501"] == len(orig_e2ee_png)
    assert sizes[f"line_{chat_id[-8:]}_502"] == len(orig_dl_png)
    # Unrelated file in download folder was NOT imported
    all_media = db.list_media(chat_id=chat_id)
    assert all(item["size_bytes"] != len(unrelated_dl_png) for item in all_media)

    # Simulate LINE later evicting the cached original from disk; full resync must NOT downgrade archived -> cached_pending
    e2ee_orig_file.unlink()
    (dl_dir / "LINE_BATCH_502.png").unlink()
    reader.run_native_sync(archiver)
    msgs_resynced = db.search_messages(chat_id=chat_id)
    assert len(msgs_resynced) == 2
    assert all(m["media_status"] == "archived" for m in msgs_resynced)
    assert all(m["source_role"] == "original" for m in msgs_resynced)
    db.close()


def test_probe_port_owner_distinguishes_foreign_from_line_vault(monkeypatch: pytest.MonkeyPatch):
    """When another app occupies 8765 returning 404, _probe_port_owner reports 'foreign' so cli binds 18765."""
    import http.server
    import socketserver

    from line_vault.cli import _probe_port_owner

    class _ForeignHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(404)
            self.end_headers()

        def log_message(self, *_args):
            return

    with socketserver.TCPServer(("127.0.0.1", 0), _ForeignHandler) as foreign_srv:
        f_port = foreign_srv.server_address[1]
        t = threading.Thread(target=foreign_srv.serve_forever, daemon=True)
        t.start()
        try:
            assert _probe_port_owner("127.0.0.1", f_port) == "foreign"
        finally:
            foreign_srv.shutdown()


def test_open_message_in_line_supports_image_video_audio_file_and_enforces_retention(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify clicking pending image/video/audio/file within retention opens that item in LINE; expired is refused."""
    import time as _time
    import urllib.error
    import urllib.request

    from line_vault.line_desktop_actor import build_message_uia_tokens

    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost,::1")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost,::1")

    now_ms = int(_time.time() * 1000)
    toks = build_message_uia_tokens(
        now_ms - 3600_000,
        "file",
        file_name="報價單_Q4.pdf",
        sender_name="林經理",
        now_ms=now_ms,
    )
    assert "報價單_Q4.pdf" in toks["keywords"]
    assert len(toks["time_tokens"]) >= 2

    vault_dir = tmp_path / "vault_open_msg"
    server = create_server(vault_dir=vault_dir, host="127.0.0.1", port=0, enable_auto_updater=False)
    fake_backend = _FakeDesktopBackend()
    server.desktop_actor.backend = fake_backend
    server.db.upsert_chat("c_msg_1", "專案同步群", "group", monitored=True)

    # Seed recent image, video, audio, file (within 30-day retention) + one 45-day-old expired image
    for mid, ctype, fname, age_days in (
        ("m_img_recent", "image", "photo1.jpg", 2),
        ("m_vid_recent", "video", "clip1.mp4", 5),
        ("m_aud_recent", "audio", "voice1.m4a", 7),
        ("m_fil_recent", "file", "spec_v2.pdf", 10),
        ("m_img_expired", "image", "old.jpg", 45),
    ):
        server.db.upsert_message(
            message_id=mid,
            chat_id="c_msg_1",
            sender_id="u_bob",
            sender_name="Bob",
            timestamp_ms=now_ms - age_days * 86400 * 1000,
            content_type=ctype,
            media_status="cached_pending",
            file_name=fname,
        )

    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    base_url = f"http://127.0.0.1:{port}"
    try:
        for mid, expected_type in (
            ("m_img_recent", "image"),
            ("m_vid_recent", "video"),
            ("m_aud_recent", "audio"),
            ("m_fil_recent", "file"),
        ):
            req = urllib.request.Request(
                f"{base_url}/api/line-desktop/open-message",
                data=json.dumps({"message_id": mid, "chat_id": "c_msg_1"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                assert data["success"] is True
                assert data["status"] == "MESSAGE_OPENED"
                assert data["content_type"] == expected_type
                assert data["item_clicked"] is True

        clicked_types = [c[2] for c in fake_backend.calls if c[0] == "click_msg"]
        assert clicked_types == ["image", "video", "audio", "file"]

        # Expired (>30 days) item returns HTTP 400 MEDIA_RETENTION_EXPIRED
        req_exp = urllib.request.Request(
            f"{base_url}/api/line-desktop/open-message",
            data=json.dumps({"message_id": "m_img_expired", "chat_id": "c_msg_1"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as http_err:
            urllib.request.urlopen(req_exp, timeout=5)
        assert http_err.value.code == 400
        err_body = json.loads(http_err.value.read().decode("utf-8"))
        assert err_body["code"] == "MEDIA_RETENTION_EXPIRED"
    finally:
        server.shutdown()
        server.server_close()
        server.db.close()
