"""Tests for opt-in cloud mirror, Gemini extraction, offline Whisper STT, and custom LLM."""

from __future__ import annotations

import hashlib
import io
import json
import math
import struct
import threading
import urllib.error
import urllib.request
import wave
from pathlib import Path

import pytest

from line_vault.analyzer import ChatAnalyzer, resolve_openai_chat_completions_url
from line_vault.archiver import MediaArchiver
from line_vault.cloud_mirror import (
    preview_cloud_mirror,
    sync_cloud_mirror,
    validate_webhook_https_url,
)
from line_vault.crypto import encrypt_e2ee_media, generate_key_material
from line_vault.db import VaultDB
from line_vault.gemini_extractor import build_extraction_preview, extract_media_fields
from line_vault.redactor import is_local_loopback_endpoint, redact_sensitive_text
from line_vault.server import create_server
from line_vault.transcriber import (
    ensure_whisper_model,
    load_audio_waveform_16k,
    normalize_zh_tw,
    transcribe_voice_media,
)


class _StubHTTPResponse:
    def __init__(self, payload: bytes, status: int = 200):
        self._buf = io.BytesIO(payload)
        self.status = status
        self.headers = {"Content-Length": str(len(payload))}

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _RecordingOpener:
    def __init__(self, responder):
        self.requests: list[dict] = []
        self._responder = responder

    def open(self, req: urllib.request.Request, timeout: float = 10.0):
        body = req.data.decode("utf-8") if isinstance(req.data, (bytes, bytearray)) else (req.data or "")
        self.requests.append(
            {
                "url": req.full_url,
                "method": req.get_method(),
                "headers": {k.lower(): v for k, v in req.header_items()},
                "body": body,
                "timeout": timeout,
            }
        )
        return self._responder(req)


def _make_pcm_wav(path: Path, *, sample_rate: int = 16000, channels: int = 1, duration_sec: float = 0.25) -> bytes:
    n_frames = int(sample_rate * duration_sec)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n_frames):
            sample = int(12000 * math.sin(2 * math.pi * 440.0 * (i / sample_rate)))
            for _ in range(channels):
                frames.extend(struct.pack("<h", sample))
        wf.writeframes(bytes(frames))
    raw = buf.getvalue()
    path.write_bytes(raw)
    return raw


def test_redactor_masks_taiwan_pii_cards_and_secrets():
    sample = (
        "客戶林先生 A123456789 聯絡電話 0912-345-678，Email user.test@example.com；"
        "卡號 4111-1111-1111-1111，匯款帳號：12345678901234，"
        "Authorization: Bearer sk-abcdef1234567890abcd & AIzaSyDummySecretKeyValue1234567890"
    )
    redacted, counts = redact_sensitive_text(sample)
    assert "A123456789" not in redacted
    assert "0912-345-678" not in redacted
    assert "user.test@example.com" not in redacted
    assert "4111-1111-1111-1111" not in redacted
    assert "12345678901234" not in redacted
    assert "sk-abcdef1234567890abcd" not in redacted
    assert "AIzaSyDummySecretKeyValue1234567890" not in redacted
    assert "[REDACTED_TW_ID]" in redacted
    assert "[REDACTED_PHONE]" in redacted
    assert "[REDACTED_EMAIL]" in redacted
    assert "[REDACTED_CARD]" in redacted
    assert "[REDACTED_ACCOUNT]" in redacted
    assert "[REDACTED_SECRET]" in redacted
    assert counts["total"] >= 7


def test_redactor_private_keys_and_bank_accounts_are_redacted():
    pem = (
        "前文 -----BEGIN RSA PRIVATE KEY-----\nMIIEabc\n-----END RSA PRIVATE KEY----- 中段 "
        "-----BEGIN PRIVATE KEY-----\nxyz\n-----END PRIVATE KEY----- 後文"
    )
    redacted, counts = redact_sensitive_text(pem)
    assert "MIIEabc" not in redacted and "xyz" not in redacted
    assert redacted.count("[REDACTED_SECRET]") == 2
    assert redacted.startswith("前文 ") and redacted.endswith(" 後文")
    assert counts["secret"] == 2

    unterminated = "-----BEGIN PRIVATE KEY-----\nabc 沒有結尾"
    kept, kept_counts = redact_sensitive_text(unterminated)
    assert kept == unterminated
    assert kept_counts["secret"] == 0

    for sample in ("帳號：1234-5678-9012", "帳號 12345678901", "銀行帳號:　12345678901"):
        out, c = redact_sensitive_text(sample)
        assert "[REDACTED_ACCOUNT]" in out, sample
        assert c["bank_account"] == 1


def test_redactor_is_linear_on_codeql_redos_inputs():
    """CodeQL #14 / #15: repeated PEM headers and long space runs must not backtrack."""
    import time

    payloads = [
        "-----BEGIN PRIVATE KEY-----" * 20000,
        "帳號" + " " * 50000 + "x",
        "帳號" + "　" * 50000 + "x",
        ("帳號" + " " * 200) * 500,
        "a." * 25000 + "!",
        "%." * 40000,
        "%" * 50000,
        "a@" + "b." * 25000 + "1",
        'api_key = "' + "x" * 40000,
    ]
    for payload in payloads:
        started = time.perf_counter()
        redact_sensitive_text(payload)
        elapsed = time.perf_counter() - started
        assert elapsed < 2.0, (payload[:30], elapsed)

def test_public_settings_mask_secrets_and_reset_llm_egress_on_host_change(tmp_path: Path):
    db = VaultDB(tmp_path / "vault.db")
    try:
        pub0 = db.get_public_settings()
        assert pub0["cloud_mirror_enabled"] is False
        assert pub0["llm_mode"] == "local_rules"
        assert pub0["has_gemini_api_key"] is False
        assert pub0["has_llm_api_key"] is False
        assert pub0["has_cloud_mirror_token"] is False

        db.update_settings({
            "gemini_api_key": "AIzaSecretFakeKeyForTestingOnly12345",
            "llm_api_key": "sk-test-secret-key-0001",
            "cloud_mirror_token": "ya29.fake-oauth-token-value",
            "llm_endpoint_url": "https://api.example.com/v1",
            "llm_egress_confirmed": True,
        })
        pub1 = db.get_public_settings()
        assert pub1["has_gemini_api_key"] is True
        assert pub1["has_llm_api_key"] is True
        assert pub1["has_cloud_mirror_token"] is True
        assert pub1["gemini_api_key"] == ""
        assert pub1["llm_api_key"] == ""
        assert pub1["cloud_mirror_token"] == ""
        assert pub1["llm_endpoint_is_local"] is False

        # Empty secret update must not wipe existing saved secrets.
        db.update_settings({"gemini_api_key": "", "llm_endpoint_url": "https://other.example.com/v1"})
        raw = db.get_settings()
        assert raw["gemini_api_key"] == "AIzaSecretFakeKeyForTestingOnly12345"
        assert raw["llm_egress_confirmed"] is False

        # Explicit clear flag wipes the secret.
        db.update_settings({"clear_gemini_api_key": True})
        assert db.get_public_settings()["has_gemini_api_key"] is False
    finally:
        db.close()


def test_cloud_mirror_off_by_default_enforces_https_and_redacts_before_upload(tmp_path: Path):
    db = VaultDB(tmp_path / "vault.db")
    try:
        db.upsert_chat("c_cloud", "VIP 客戶 A123456789", monitored=True)
        db.upsert_message(
            "m_c1",
            "c_cloud",
            sender_name="陳小姐",
            timestamp_ms=1730000000000,
            text_content="請聯絡 0988-111-222 或 mail@corp.example，合約碼 sk-secretkey9988776655",
        )

        # Disabled by default -> refuses to upload even with valid endpoint.
        db.update_settings({
            "cloud_mirror_mode": "webhook",
            "cloud_mirror_endpoint": "https://script.google.com/macros/s/demo-exec/exec",
        })
        called = False

        def unexpected_responder(_req):
            nonlocal called
            called = True
            return _StubHTTPResponse(b'{"ok": true}')

        opener = _RecordingOpener(unexpected_responder)
        with pytest.raises(PermissionError, match="CLOUD_MIRROR_DISABLED"):
            sync_cloud_mirror(db, opener=opener)
        assert called is False

        # SSRF checks reject plain http or private/loopback addresses.
        for bad_url in (
            "http://script.google.com/macros/s/demo/exec",
            "https://127.0.0.1/hook",
            "https://169.254.169.254/latest/meta-data/",
            "https://user:pass@script.google.com/exec",
        ):
            with pytest.raises(ValueError, match="CLOUD_MIRROR_INVALID_ENDPOINT"):
                validate_webhook_https_url(bad_url, resolve_dns=False)

        # Preview works locally without sending data.
        preview = preview_cloud_mirror(db, chat_id="c_cloud")
        assert preview["redaction_counts"]["total"] >= 4
        assert "0988-111-222" not in json.dumps(preview, ensure_ascii=False)

        # Explicitly enable -> sends redacted webhook & Google Sheets payloads.
        ok_opener = _RecordingOpener(lambda _req: _StubHTTPResponse(b'{"status":"ok"}', status=200))
        db.update_settings({"cloud_mirror_enabled": True})
        res_hook = sync_cloud_mirror(db, chat_id="c_cloud", opener=ok_opener)
        assert res_hook["success"] is True
        assert res_hook["messages_mirrored"] == 1
        sent_hook = ok_opener.requests[-1]["body"]
        assert "A123456789" not in sent_hook
        assert "0988-111-222" not in sent_hook
        assert "mail@corp.example" not in sent_hook
        assert "sk-secretkey9988776655" not in sent_hook
        assert "[REDACTED_PHONE]" in sent_hook

        # Google Sheets mode formats values append payload cleanly without raw PII.
        db.update_settings({
            "cloud_mirror_mode": "google_sheets",
            "cloud_mirror_endpoint": "1AbCdEfGhIjKlMnOpQrStUvWxYz",
            "cloud_mirror_token": "oauth_test_token_val",
        })
        res_sheets = sync_cloud_mirror(db, chat_id="c_cloud", opener=ok_opener)
        assert res_sheets["mode"] == "google_sheets"
        sheets_req = ok_opener.requests[-1]
        assert "sheets.googleapis.com/v4/spreadsheets/1AbCdEfGhIjKlMnOpQrStUvWxYz/values/" in sheets_req["url"]
        assert sheets_req["headers"]["authorization"] == "Bearer oauth_test_token_val"
        assert "0988-111-222" not in sheets_req["body"]
    finally:
        db.close()


def test_gemini_extractor_requires_key_and_confirmation_and_redacts(tmp_path: Path):
    vault_dir = tmp_path / "vault_gem"
    db = VaultDB(vault_dir / "vault.db")
    archiver = MediaArchiver(vault_dir, db)
    try:
        db.upsert_chat("c_rec", "報帳收據群", monitored=True)
        db.upsert_message(
            "m_rec_1",
            "c_rec",
            sender_name="會計",
            timestamp_ms=1730000500000,
            content_type="file",
            text_content="這是統一發票，負責人身分證 B223456789、聯絡 0911-222-333",
            file_name="receipt_A123456789.pdf",
        )
        key_b64 = generate_key_material()
        pdf_bytes = b"%PDF-1.4\n1 0 obj <<>> endobj\n%%EOF\n"
        rec = archiver.archive_encrypted_bytes(
            "m_rec_1",
            "c_rec",
            encrypt_e2ee_media(pdf_bytes, key_b64),
            key_b64,
            fallback_filename="receipt_A123456789.pdf",
        )
        media_id = rec["media_id"]

        # 1. No API key configured -> refuses preview and extraction immediately.
        with pytest.raises(PermissionError, match="GEMINI_API_KEY_MISSING"):
            build_extraction_preview(db, vault_dir, media_id)
        with pytest.raises(PermissionError, match="GEMINI_API_KEY_MISSING"):
            extract_media_fields(db, vault_dir, media_id, confirmed=True)

        # 2. Configure key -> without confirmed=True still refuses and sends zero requests.
        db.update_settings({"gemini_api_key": "AIzaFakeGeminiTestKey1234567890"})
        calls: list[dict] = []

        def fake_gemini_resp(_req):
            fc_payload = {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "functionCall": {
                                        "name": "record_document_fields",
                                        "args": {
                                            "doc_type": "receipt",
                                            "title_or_subject": "雲端伺服器月租費收據 B223456789",
                                            "vendor_or_counterparty": "測試科技股份有限公司",
                                            "document_date": "2026-12-01",
                                            "currency": "TWD",
                                            "total_amount": "NT$ 12,500",
                                            "key_terms": ["聯絡電話 0933-444-555 前對帳"],
                                        },
                                    }
                                }
                            ]
                        }
                    }
                ]
            }
            return _StubHTTPResponse(json.dumps(fc_payload).encode("utf-8"))

        gem_opener = _RecordingOpener(fake_gemini_resp)
        with pytest.raises(PermissionError, match="GEMINI_EXTRACTION_UNCONFIRMED"):
            extract_media_fields(db, vault_dir, media_id, confirmed=False, opener=gem_opener)
        assert gem_opener.requests == []

        # 3. Preview works and shows pre-redaction counts.
        preview = build_extraction_preview(db, vault_dir, media_id, user_note="報帳用 email a@b.co")
        assert preview["redaction_counts"]["total"] >= 4
        assert "A123456789" not in preview["context_preview"]["redacted_file_name"]
        assert "B223456789" not in preview["context_preview"]["redacted_message_text"]

        # 4. Path confinement rejects tampered media path pointing outside vault.
        with db._conn:
            db._conn.execute(
                "INSERT INTO media_files (media_id, message_id, chat_id, media_type, file_name, vault_rel_path, archived_at) "
                "VALUES ('m_outside', 'm_rec_1', 'c_rec', 'file', 'secret.pdf', ?, '2026-12-04T00:00:00Z')",
                (str(tmp_path.parent / "outside.pdf"),),
            )
        with pytest.raises(PermissionError, match="MEDIA_PATH_FORBIDDEN"):
            extract_media_fields(db, vault_dir, "m_outside", confirmed=True, opener=gem_opener)

        # 5. Confirmed call extracts fields, redacts outgoing prompt & stored result.
        result = extract_media_fields(
            db,
            vault_dir,
            media_id,
            confirmed=True,
            user_note="核銷 a@b.co",
            opener=gem_opener,
        )
        assert len(gem_opener.requests) == 1
        sent_body = gem_opener.requests[0]["body"]
        assert "A123456789" not in sent_body
        assert "B223456789" not in sent_body
        assert "0911-222-333" not in sent_body
        assert result["doc_type"] == "receipt"
        fields = result["extracted_fields"]
        assert fields["total_amount"] == "NT$ 12,500"
        assert "B223456789" not in fields["title_or_subject"]
        assert "0933-444-555" not in fields["key_terms"][0]
        # Saved extraction joins on messages query too.
        joined_msgs = db.search_messages(chat_id="c_rec")
        assert joined_msgs[0]["extracted_fields"]["vendor_or_counterparty"] == "測試科技股份有限公司"
        _ = calls
    finally:
        db.close()


def test_whisper_model_sha256_verification_and_offline_transcription(tmp_path: Path):
    vault_dir = tmp_path / "vault_whisper"
    db = VaultDB(vault_dir / "vault.db")
    archiver = MediaArchiver(vault_dir, db)
    try:
        model_bytes = b"GGML_SYNTHETIC_BINARY_WEIGHTS_V1"
        good_sha = hashlib.sha256(model_bytes).hexdigest()
        registry = {
            "tiny": {
                "filename": "ggml-tiny.bin",
                "url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-tiny.bin",
                "sha256": good_sha,
                "size_bytes": len(model_bytes),
            }
        }

        # 1. Tampered download must fail SHA-256 and leave no corrupted file behind.
        bad_opener = _RecordingOpener(lambda _req: _StubHTTPResponse(b"CORRUPTED_OR_MITM_PAYLOAD"))
        with pytest.raises(ValueError, match="WHISPER_MODEL_SHA256_MISMATCH"):
            ensure_whisper_model(vault_dir, "tiny", opener=bad_opener, model_registry=registry)
        assert not (vault_dir / "models" / "ggml-tiny.bin").exists()
        assert not (vault_dir / "models" / "ggml-tiny.bin.part").exists()

        # 2. Valid SHA-256 download succeeds into <vault_dir>/models and verifies on reuse.
        good_opener = _RecordingOpener(lambda _req: _StubHTTPResponse(model_bytes))
        model_path = ensure_whisper_model(vault_dir, "tiny", opener=good_opener, model_registry=registry)
        assert model_path.is_file()
        assert model_path.parent == (vault_dir / "models").resolve()
        # Re-calling verify does not re-download.
        model_path2 = ensure_whisper_model(vault_dir, "tiny", opener=good_opener, model_registry=registry)
        assert model_path2 == model_path
        assert len(good_opener.requests) == 1

        # 3. Corrupted on-disk model is detected and purged before inference.
        model_path.write_bytes(b"TAMPERED_LOCAL_BYTES")
        with pytest.raises(ValueError, match="WHISPER_MODEL_SHA256_MISMATCH"):
            ensure_whisper_model(vault_dir, "tiny", opener=good_opener, model_registry=registry)
        assert not model_path.exists()

        # Restore valid model for transcription pipeline test.
        ensure_whisper_model(vault_dir, "tiny", opener=good_opener, model_registry=registry)

        # 4. Audio decoding (including stereo 48kHz resampling) + zh-TW subtitle caching.
        stereo_wav = tmp_path / "voice_48k_stereo.wav"
        _make_pcm_wav(stereo_wav, sample_rate=48000, channels=2, duration_sec=0.2)
        wf = load_audio_waveform_16k(stereo_wav)
        assert wf.ndim == 1
        assert abs(len(wf) - 3200) <= 2

        wav_file = tmp_path / "voice_note.wav"
        wav_bytes = _make_pcm_wav(wav_file, sample_rate=16000, channels=1, duration_sec=0.25)
        db.upsert_chat("c_voice", "語音群組", monitored=True)
        db.upsert_message("m_v1", "c_voice", content_type="audio", file_name="voice_note.wav")
        key_b64 = generate_key_material()
        rec = archiver.archive_encrypted_bytes(
            "m_v1",
            "c_voice",
            encrypt_e2ee_media(wav_bytes, key_b64),
            key_b64,
            fallback_filename="voice_note.wav",
        )
        db.update_settings({"whisper_model_name": "tiny"})

        inference_calls = 0

        def fake_whisper_runner(m_path: Path, samples):
            nonlocal inference_calls
            inference_calls += 1
            assert m_path == model_path
            assert len(samples) > 1000
            return [{"start_cs": 0, "end_cs": 200, "text": normalize_zh_tw("这请确认明天两点报签")}]

        res = transcribe_voice_media(
            db,
            vault_dir,
            rec["media_id"],
            model_registry=registry,
            transcribe_fn=fake_whisper_runner,
        )
        assert res["cached"] is False
        assert res["transcript_text"] == "這請確認明天兩點報簽"
        assert inference_calls == 1

        # Second call returns cached subtitle without re-running model inference.
        res_cached = transcribe_voice_media(
            db,
            vault_dir,
            rec["media_id"],
            model_registry=registry,
            transcribe_fn=fake_whisper_runner,
        )
        assert res_cached["cached"] is True
        assert res_cached["transcript_text"] == "這請確認明天兩點報簽"
        assert inference_calls == 1
    finally:
        db.close()


def test_custom_llm_endpoint_unset_failure_malformed_and_egress_notice(tmp_path: Path):
    db = VaultDB(tmp_path / "vault_llm.db")
    try:
        db.upsert_chat("c_llm", "專案對話", monitored=True)
        db.upsert_message("m_l1", "c_llm", sender_name="王組長", timestamp_ms=1730000000000, text_content="週五前交付，電話 0912-000-111")

        # Locality checks
        assert is_local_loopback_endpoint("http://127.0.0.1:11434/v1") is True
        assert is_local_loopback_endpoint("http://localhost:1234/v1") is True
        assert is_local_loopback_endpoint("http://[::1]:11434/v1") is True
        assert is_local_loopback_endpoint("https://api.openai.com/v1") is False
        assert resolve_openai_chat_completions_url("http://127.0.0.1:11434/v1") == "http://127.0.0.1:11434/v1/chat/completions"

        # Default stays local-smart-rules.
        res_default = ChatAnalyzer(db).analyze_chat("c_llm")
        assert res_default["engine_used"] == "local-smart-rules"

        # 1. Unset model -> ValueError
        db.update_settings({
            "llm_mode": "custom_endpoint",
            "llm_endpoint_url": "http://127.0.0.1:11434/v1",
            "llm_model": "",
        })
        with pytest.raises(ValueError, match="LLM_ENDPOINT_NOT_CONFIGURED"):
            ChatAnalyzer(db).analyze_chat("c_llm")

        # 2. Non-127.0.0.1 endpoint without confirmation -> PermissionError, no egress!
        db.update_settings({
            "llm_endpoint_url": "https://api.openai.com/v1",
            "llm_model": "gpt-4o-mini",
            "llm_egress_confirmed": False,
        })
        no_egress_opener = _RecordingOpener(lambda _r: _StubHTTPResponse(b"{}"))
        with pytest.raises(PermissionError, match="LLM_EXTERNAL_EGRESS_UNCONFIRMED"):
            ChatAnalyzer(db, opener=no_egress_opener).analyze_chat("c_llm")
        assert no_egress_opener.requests == []

        # 3. Connection failure -> ConnectionError
        db.update_settings({"llm_endpoint_url": "http://127.0.0.1:11434/v1", "llm_model": "qwen2.5"})

        def failing_conn(_req):
            raise urllib.error.URLError("connection refused")

        with pytest.raises(ConnectionError, match="LLM_CONNECTION_FAILED"):
            ChatAnalyzer(db, opener=_RecordingOpener(failing_conn)).analyze_chat("c_llm")

        # 4. Malformed LLM responses (non-JSON body, bad content JSON, missing summary)
        for bad_body in (
            b"not-json",
            json.dumps({"choices": [{"message": {"content": "plain text instead of json"}}]}).encode("utf-8"),
            json.dumps({"choices": [{"message": {"content": json.dumps({"urgency": "high"})}}]}).encode("utf-8"),
        ):
            bad_opener = _RecordingOpener(lambda _r, b=bad_body: _StubHTTPResponse(b))
            with pytest.raises(ValueError, match="LLM_INVALID_RESPONSE_FORMAT"):
                ChatAnalyzer(db, opener=bad_opener).analyze_chat("c_llm")

        # 5. Confirmed external endpoint succeeds AND redacts phone numbers before upload
        db.update_settings({
            "llm_endpoint_url": "https://api.openai.com/v1",
            "llm_model": "gpt-4o-mini",
            "llm_api_key": "sk-remote-test-token",
            "llm_egress_confirmed": True,
        })
        ok_body = json.dumps({
            "choices": [
                {
                    "message": {
                        "content": json.dumps({
                            "summary": "專案需於週五前交付。",
                            "urgency": "high",
                            "action_items": [{"title": "週五前交付", "assignee": "團隊", "due_hint": "週五", "priority": "high", "category": "deadline"}],
                            "suggested_replies": [{"label": "確認", "tone": "專業", "text": "好的，將於週五前完成。"}],
                        }, ensure_ascii=False)
                    }
                }
            ]
        }).encode("utf-8")
        ok_opener = _RecordingOpener(lambda _r: _StubHTTPResponse(ok_body))
        res_llm = ChatAnalyzer(db, opener=ok_opener).analyze_chat("c_llm")
        assert res_llm["engine_used"] == "custom-llm:gpt-4o-mini"
        assert res_llm["urgency"] == "high"
        assert "0912-000-111" not in ok_opener.requests[0]["body"]
        assert "[REDACTED_PHONE]" in ok_opener.requests[0]["body"]
        assert ok_opener.requests[0]["headers"]["authorization"] == "Bearer sk-remote-test-token"
    finally:
        db.close()


def test_http_endpoints_hide_secrets_and_enforce_opt_in_guards(tmp_path: Path):
    vault_dir = tmp_path / "vault_http"
    server = create_server(vault_dir=vault_dir, host="127.0.0.1", port=0)
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    direct_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    try:
        # 1. Default /api/status hides Gemini key and reports false
        with direct_opener.open(f"{base_url}/api/status") as resp:
            st = json.loads(resp.read().decode("utf-8"))
            assert st["has_gemini_api_key"] is False
            assert st["cloud_mirror_enabled"] is False
            assert st["llm_mode"] == "local_rules"

        # 2. Seed demo data and grab a media_id (PDF)
        seed_req = urllib.request.Request(f"{base_url}/api/demo/seed", data=b"{}", method="POST")
        with direct_opener.open(seed_req) as resp:
            assert resp.status == 200
        with direct_opener.open(f"{base_url}/api/media") as resp:
            media_items = json.loads(resp.read().decode("utf-8"))
            pdf_item = next(m for m in media_items if m["format_name"] == "pdf")

        # 3. Cloud mirror disabled -> HTTP 403
        req_mirror = urllib.request.Request(
            f"{base_url}/api/cloud-mirror/sync",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_mirror:
            direct_opener.open(req_mirror)
        assert exc_mirror.value.code == 403

        # 4. Gemini missing key -> HTTP 403
        req_gem_prev = urllib.request.Request(
            f"{base_url}/api/media/{pdf_item['media_id']}/extract-preview",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_gem:
            direct_opener.open(req_gem_prev)
        assert exc_gem.value.code == 403

        # 5. Whisper status endpoint responds cleanly
        with direct_opener.open(f"{base_url}/api/whisper/status") as resp:
            assert resp.status == 200
            ws = json.loads(resp.read().decode("utf-8"))
            assert ws["selected_model"] == "base"
            assert len(ws["models"]) == 3

        # 6. POST /api/settings stores Gemini key but returns masked settings
        req_set = urllib.request.Request(
            f"{base_url}/api/settings",
            data=json.dumps({"gemini_api_key": "AIzaSecretHttpCheckKey1234567890"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with direct_opener.open(req_set) as resp:
            pub_set = json.loads(resp.read().decode("utf-8"))
            assert pub_set["has_gemini_api_key"] is True
            assert pub_set["gemini_api_key"] == ""

        # Confirmed=false still gets HTTP 403 even with key present
        req_gem_unconf = urllib.request.Request(
            f"{base_url}/api/media/{pdf_item['media_id']}/extract-fields",
            data=json.dumps({"confirmed": False}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_unconf:
            direct_opener.open(req_gem_unconf)
        assert exc_unconf.value.code == 403

        # /api/status now advertises has_gemini_api_key=True so UI enables button
        with direct_opener.open(f"{base_url}/api/status") as resp:
            st2 = json.loads(resp.read().decode("utf-8"))
            assert st2["has_gemini_api_key"] is True

        # Check frontend contract: extract button is gated on hasGeminiApiKey and LLM egress warning exists
        repo_root = Path(__file__).resolve().parent.parent
        app_js = (repo_root / "line_vault" / "static" / "app.js").read_text(encoding="utf-8")
        index_html = (repo_root / "line_vault" / "static" / "index.html").read_text(encoding="utf-8")
        assert "hasGeminiApiKey ?" in app_js or "hasGeminiApiKey &&" in app_js
        assert "llmEgressWarningBox" in app_js and "llmEgressWarningBox" in index_html
        assert "isEndpointLocalhost" in app_js
        assert "toggleAutoSyncOnStartup" in app_js and "toggleAutoSyncOnStartup" in index_html
    finally:
        server.shutdown()
        server.server_close()
        server.RequestHandlerClass.db.close()


def _create_mock_line_edb(edb_path: Path, messages: list[tuple[int, str, str, int, str]]) -> None:
    import sqlite3

    edb_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(edb_path))
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS _groupChat (_chatMid TEXT PRIMARY KEY, _chatName TEXT)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS _contact (_mid TEXT PRIMARY KEY, _displayNameOverridden TEXT, _displayName TEXT)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS _message ("
            "_id INTEGER PRIMARY KEY, _chatId TEXT, _from TEXT, "
            "_createdTime INTEGER, _text TEXT, _contentType INTEGER, "
            "_contentMetadata TEXT, _contentInfo TEXT)"
        )
        conn.execute("INSERT OR IGNORE INTO _groupChat VALUES ('c_inc_group', '增量同步測試群')")
        conn.execute("INSERT OR IGNORE INTO _contact VALUES ('u_alice', '', 'Alice')")
        for mid, cid, sender, ts_ms, txt in messages:
            conn.execute(
                "INSERT OR REPLACE INTO _message VALUES (?, ?, ?, ?, ?, 0, '{}', '{}')",
                (mid, cid, sender, ts_ms, txt),
            )
        conn.commit()
    finally:
        conn.close()


def test_incremental_sync_only_fetches_new_messages_after_last_watermark(tmp_path: Path):
    from line_vault.line_reader import BuiltinLineReader

    mock_line_root = tmp_path / "line_data"
    edb_path = mock_line_root / "Data" / "db" / "main.edb"
    _create_mock_line_edb(
        edb_path,
        [
            (1, "c_inc_group", "u_alice", 1730000001000, "第一則舊訊息"),
            (2, "c_inc_group", "u_alice", 1730000002000, "第二則舊訊息"),
        ],
    )

    vault_dir = tmp_path / "vault_inc"
    db = VaultDB(vault_dir / "vault.db")
    archiver = MediaArchiver(vault_dir, db)
    reader = BuiltinLineReader(mock_line_root)
    try:
        # 1. Initial sync on empty vault pulls all 2 messages and stores watermark = 1730000002000.
        r1 = reader.run_native_sync(archiver, days=0, incremental=True)
        assert r1["incremental"] is False
        assert r1["messages_synced"] == 2
        assert r1["last_sync_timestamp_ms"] == 1730000002000
        assert db.get_settings()["last_sync_timestamp_ms"] == 1730000002000

        # 2. Repeat incremental sync with no new LINE messages -> 0 messages synced.
        r2 = reader.run_native_sync(archiver, days=0, incremental=True)
        assert r2["incremental"] is True
        assert r2["since_ms"] == 1730000002000
        assert r2["messages_synced"] == 0

        # 3. Append 2 newer messages to LINE .edb -> incremental sync fetches ONLY those 2 new messages.
        _create_mock_line_edb(
            edb_path,
            [
                (3, "c_inc_group", "u_alice", 1730000003000, "第三則新訊息"),
                (4, "c_inc_group", "u_alice", 1730000004000, "第四則新訊息"),
            ],
        )
        r3 = reader.run_native_sync(archiver, days=0, incremental=True)
        assert r3["incremental"] is True
        assert r3["since_ms"] == 1730000002000
        assert r3["messages_synced"] == 2
        assert r3["last_sync_timestamp_ms"] == 1730000004000
        assert len(db.search_messages(chat_id="c_inc_group")) == 4

        # 4. Legacy vault upgrade: even if last_sync_timestamp_ms is 0, fallback to DB max line_* timestamp.
        db.update_settings({"last_sync_timestamp_ms": 0})
        _create_mock_line_edb(
            edb_path,
            [(5, "c_inc_group", "u_alice", 1730000005000, "升級後第五則新訊息")],
        )
        r4 = reader.run_native_sync(archiver, days=0, incremental=True)
        assert r4["incremental"] is True
        assert r4["since_ms"] == 1730000004000
        assert r4["messages_synced"] == 1
        assert len(db.search_messages(chat_id="c_inc_group")) == 5
    finally:
        db.close()


def test_startup_auto_sync_runs_immediately_and_respects_toggle(tmp_path: Path):
    import time

    from line_vault.line_reader import BuiltinLineReader

    mock_line_root = tmp_path / "line_startup"
    edb_path = mock_line_root / "Data" / "db" / "main.edb"
    _create_mock_line_edb(
        edb_path,
        [(10, "c_inc_group", "u_alice", 1730000010000, "上次的舊訊息")],
    )

    vault_dir = tmp_path / "vault_startup"
    db_init = VaultDB(vault_dir / "vault.db")
    archiver_init = MediaArchiver(vault_dir, db_init)
    BuiltinLineReader(mock_line_root).run_native_sync(archiver_init, days=0, incremental=False)
    db_init.close()

    # Add a new message that arrived while LINE Vault was closed.
    _create_mock_line_edb(
        edb_path,
        [(11, "c_inc_group", "u_alice", 1730000020000, "關閉期間收到的新訊息")],
    )

    direct_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    # 1. Startup with auto_sync_on_startup=True (default) syncs immediately without waiting 5 mins.
    srv = create_server(
        vault_dir=vault_dir,
        host="127.0.0.1",
        port=0,
        enable_auto_updater=True,
        reader_factory=lambda: BuiltinLineReader(mock_line_root),
    )
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base_url = f"http://127.0.0.1:{srv.server_port}"
    try:
        deadline = time.time() + 8.0
        final_status = None
        while time.time() < deadline:
            with direct_opener.open(f"{base_url}/api/status", timeout=5) as resp:
                st = json.loads(resp.read().decode("utf-8"))
            if st.get("startup_sync", {}).get("state") in ("done", "error", "skipped"):
                final_status = st
                break
            time.sleep(0.1)

        assert final_status is not None
        assert final_status["startup_sync"]["state"] == "done"
        assert final_status["startup_sync"]["incremental"] is True
        assert final_status["startup_sync"]["messages_synced"] == 1
        assert final_status["stats"]["total_messages"] == 2
    finally:
        if getattr(srv, "auto_updater", None):
            srv.auto_updater.stop()
        srv.shutdown()
        srv.server_close()
        srv.RequestHandlerClass.db.close()

    # 2. Disabling auto_sync_on_startup skips startup sync cleanly.
    db_toggle = VaultDB(vault_dir / "vault.db")
    db_toggle.update_settings({"auto_sync_on_startup": False})
    db_toggle.close()

    _create_mock_line_edb(
        edb_path,
        [(12, "c_inc_group", "u_alice", 1730000030000, "停用啟動同步後的新訊息")],
    )
    srv2 = create_server(
        vault_dir=vault_dir,
        host="127.0.0.1",
        port=0,
        enable_auto_updater=True,
        reader_factory=lambda: BuiltinLineReader(mock_line_root),
    )
    th2 = threading.Thread(target=srv2.serve_forever, daemon=True)
    th2.start()
    base_url2 = f"http://127.0.0.1:{srv2.server_port}"
    try:
        deadline = time.time() + 5.0
        skipped_status = None
        while time.time() < deadline:
            with direct_opener.open(f"{base_url2}/api/status", timeout=5) as resp:
                st = json.loads(resp.read().decode("utf-8"))
            if st.get("startup_sync", {}).get("state") == "skipped":
                skipped_status = st
                break
            time.sleep(0.1)

        assert skipped_status is not None
        assert skipped_status["startup_sync"]["state"] == "skipped"
        assert skipped_status["stats"]["total_messages"] == 2
    finally:
        if getattr(srv2, "auto_updater", None):
            srv2.auto_updater.stop()
        srv2.shutdown()
        srv2.server_close()
        srv2.RequestHandlerClass.db.close()


def test_incremental_auto_link_skips_untouched_chats_and_old_cache_files(tmp_path: Path):
    import os
    import time

    vault_dir = tmp_path / "vault_inc_cache"
    cache_root = tmp_path / "line_cache"
    db = VaultDB(vault_dir / "vault.db")
    archiver = MediaArchiver(vault_dir, db)
    try:
        db.upsert_chat("c_active", "有新訊息群")
        db.upsert_chat("c_idle", "無新訊息群")

        png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200
        now_sec = time.time()
        old_sec = now_sec - 3600 * 24  # 24 hours ago

        # Active chat has 1 old file and 1 recent file
        h_active = hashlib.sha1(b"c_active").hexdigest()
        active_dir = cache_root / "acc1" / h_active / "m"
        active_dir.mkdir(parents=True)
        old_active_file = active_dir / "old_img.png"
        new_active_file = active_dir / "new_img.png"
        old_active_file.write_bytes(png_bytes + b"OLD")
        new_active_file.write_bytes(png_bytes + b"NEW")
        os.utime(old_active_file, (old_sec, old_sec))
        os.utime(new_active_file, (now_sec, now_sec))

        # Idle chat has 1 recent file (must be skipped when chat_ids={'c_active'})
        h_idle = hashlib.sha1(b"c_idle").hexdigest()
        idle_dir = cache_root / "acc1" / h_idle / "m"
        idle_dir.mkdir(parents=True)
        idle_file = idle_dir / "idle_img.png"
        idle_file.write_bytes(png_bytes + b"IDL")
        os.utime(idle_file, (now_sec, now_sec))

        since_ms = int((now_sec - 300) * 1000)
        linked = archiver.auto_link_cached_media_to_chats(
            cache_root,
            chat_ids=["c_active"],
            since_ms=since_ms,
        )
        assert linked == 1
        active_media = db.list_media(chat_id="c_active")
        idle_media = db.list_media(chat_id="c_idle")
        assert len(active_media) == 1
        assert len(idle_media) == 0
    finally:
        db.close()
