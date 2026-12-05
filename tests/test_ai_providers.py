"""Tests for OAuth & local CLI AI provider hub and per-message AI analysis."""

from __future__ import annotations

import json
import threading
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

from line_vault.ai_providers import (
    analyze_single_message,
    clear_openrouter_oauth_key,
    exchange_openrouter_oauth_code,
    list_ai_providers,
    load_openrouter_oauth_key,
    save_openrouter_oauth_key,
    start_openrouter_oauth,
)
from line_vault.db import VaultDB
from line_vault.server import create_server


def test_openrouter_oauth_pkce_and_dpapi_storage(tmp_path: Path):
    vault_dir = tmp_path / "vault_oauth"
    start_info = start_openrouter_oauth("http://127.0.0.1:18765")
    assert start_info["auth_url"].startswith("https://openrouter.ai/auth?")
    parsed = urllib.parse.urlparse(start_info["auth_url"])
    qs = urllib.parse.parse_qs(parsed.query)
    assert qs["code_challenge_method"] == ["S256"]
    assert len(qs["code_challenge"][0]) >= 40
    assert start_info["state"] in qs["callback_url"][0]

    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps({"key": "sk-or-v1-test-oauth-key"}).encode("utf-8")

    class _FakeOpener:
        def open(self, req, timeout=15):
            payload = json.loads(req.data.decode("utf-8"))
            assert payload["code"] == "auth_code_123"
            assert payload["code_challenge_method"] == "S256"
            assert len(payload["code_verifier"]) >= 40
            return _FakeResp()

    ex_res = exchange_openrouter_oauth_code(
        vault_dir, "auth_code_123", start_info["state"], opener=_FakeOpener()  # type: ignore[arg-type]
    )
    assert ex_res["success"] is True
    assert load_openrouter_oauth_key(vault_dir) == "sk-or-v1-test-oauth-key"
    assert clear_openrouter_oauth_key(vault_dir) is True
    assert load_openrouter_oauth_key(vault_dir) == ""


def test_single_message_ai_analysis_rules_and_openrouter(tmp_path: Path):
    vault_dir = tmp_path / "vault_ai_msg"
    db = VaultDB(vault_dir / "vault.db")
    try:
        db.upsert_chat("c_ai_1", "業務群", "group")
        db.upsert_message("m1", "c_ai_1", "u1", "王經理", 1796000001000, "text", text_content="請問這份報價單 NT$50,000 下週五前能否簽回？")

        res_local = analyze_single_message(db, vault_dir, message_id="m1", provider_id="local_rules")
        assert res_local["success"] is True
        assert res_local["engine_used"] == "local-smart-rules"
        assert "王經理" in str(res_local["analysis"])
        assert res_local["suggested_reply"]

        # Test OpenRouter JSON parsing path with mock opener
        save_openrouter_oauth_key(vault_dir, "sk-or-mock-key")

        class _FakeChatResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps({
                    "choices": [{
                        "message": {
                            "content": json.dumps({
                                "analysis": "對方詢問報價單簽回期限（下週五）。",
                                "suggested_reply": "王經理您好，報價單確認中，預計週三前簽回給您！",
                            })
                        }
                    }]
                }).encode("utf-8")

        class _FakeChatOpener:
            def open(self, req, timeout=45):
                return _FakeChatResp()

        res_or = analyze_single_message(
            db,
            vault_dir,
            message_id="m1",
            provider_id="openrouter_oauth",
            model="anthropic/claude-sonnet-4.5",
            opener=_FakeChatOpener(),  # type: ignore[arg-type]
        )
        assert res_or["success"] is True
        assert res_or["engine_used"] == "openrouter:anthropic/claude-sonnet-4.5"
        assert "下週五" in str(res_or["analysis"])
        assert "週三前" in str(res_or["suggested_reply"])

        provs = list_ai_providers(vault_dir, db.get_settings())
        assert provs["openrouter_connected"] is True
    finally:
        db.close()


def test_http_ai_providers_and_single_message_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost,::1")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost,::1")

    vault_dir = tmp_path / "vault_http_ai"
    server = create_server(vault_dir=vault_dir, host="127.0.0.1", port=0, enable_auto_updater=False)
    server.db.upsert_chat("c_http_ai", "測試群", "group")
    server.db.upsert_message("m_ai_http", "c_http_ai", "u1", "林小姐", 1796000002000, "text", text_content="請問明天開會時間改幾點？")

    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ai/providers", timeout=5) as r:
            pdata = json.loads(r.read().decode("utf-8"))
            assert "providers" in pdata
            assert any(p["id"] == "openrouter_oauth" for p in pdata["providers"])

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/ai_assistant.js", timeout=5) as r_js:
            assert r_js.status == 200
            assert len(r_js.read()) > 1000

        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/messages/analyze",
            data=json.dumps({"message_id": "m_ai_http", "provider": "local_rules"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as r_an:
            adata = json.loads(r_an.read().decode("utf-8"))
            assert adata["success"] is True
            assert adata["engine_used"] == "local-smart-rules"
    finally:
        server.shutdown()
        server.server_close()
        server.db.close()


def test_codex_cli_passes_skip_git_repo_check_and_reads_output_file(monkeypatch: pytest.MonkeyPatch):
    from line_vault.ai_providers import _invoke_local_cli

    captured = {}

    def _fake_which(name: str):
        return "C:\\fake\\codex.CMD" if name == "codex" else None

    def _fake_run(cmd, **kwargs):
        captured["cmd"] = list(cmd)
        out_idx = cmd.index("-o") + 1
        Path(cmd[out_idx]).write_text('{"analysis":"ok","suggested_reply":"收到"}', encoding="utf-8")

        class _P:
            returncode = 0
            stdout = ""
            stderr = ""

        return _P()

    monkeypatch.setattr("line_vault.ai_providers.shutil.which", _fake_which)
    monkeypatch.setattr("line_vault.ai_providers.subprocess.run", _fake_run)

    text, engine = _invoke_local_cli("cli_codex", "測試訊息")
    assert engine == "oauth-cli:codex"
    assert '"analysis":"ok"' in text
    assert "--skip-git-repo-check" in captured["cmd"]
    assert "--sandbox" in captured["cmd"]
    assert "--ephemeral" in captured["cmd"]
    assert "-m" in captured["cmd"]
    assert "gpt-5.6-sol" in captured["cmd"]


def test_agy_cli_invokes_non_interactive_print_mode(monkeypatch: pytest.MonkeyPatch):
    from line_vault.ai_providers import _invoke_local_cli

    captured = {}

    def _fake_find(name: str):
        return "C:\\fake\\agy.exe" if name == "agy" else ""

    def _fake_run(cmd, **kwargs):
        captured["cmd"] = list(cmd)
        captured["input"] = kwargs.get("input")

        class _P:
            returncode = 0
            stdout = '{"analysis":"agy ok","suggested_reply":"收到！"}'
            stderr = ""

        return _P()

    monkeypatch.setattr("line_vault.ai_providers._find_cli_executable", _fake_find)
    monkeypatch.setattr("line_vault.ai_providers.subprocess.run", _fake_run)

    text, engine = _invoke_local_cli("cli_agy", "測試 agy")
    assert engine == "oauth-cli:agy"
    assert "agy ok" in text
    assert "--sandbox" in captured["cmd"]
    assert "--disable-slash-commands" in captured["cmd"]
    assert captured["input"] == "測試 agy"
