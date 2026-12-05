"""Unified AI provider hub: OpenRouter OAuth PKCE, local OAuth CLIs (Claude/Codex/Gemini), and per-message analysis.

All OAuth tokens are stored encrypted with Windows DPAPI (`CryptProtectData`), never
in plaintext on disk. Local CLI invocations strictly use `shell=False` with bounded
timeouts. Outbound cloud prompts automatically redact sensitive PII/secrets via
`line_vault.redactor`.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from line_vault import APP_VERSION
from line_vault.eimg_crypto import dpapi_protect, dpapi_unprotect
from line_vault.redactor import redact_sensitive_text

OPENROUTER_AUTH_URL = "https://openrouter.ai/auth"
OPENROUTER_EXCHANGE_URL = "https://openrouter.ai/api/v1/auth/keys"
OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"

OPENROUTER_DEFAULT_MODELS = [
    "anthropic/claude-sonnet-4.5",
    "openai/gpt-4.1",
    "google/gemini-2.5-flash",
    "deepseek/deepseek-chat",
]

_ALLOWED_CODEX_MODELS: dict[str, str] = {
    "gpt-5.6-sol": "gpt-5.6-sol",
    "gpt-5.4": "gpt-5.4",
    "gpt-5.2": "gpt-5.2",
    "o3": "o3",
    "o4-mini": "o4-mini",
}

_PKCE_LOCK = threading.Lock()
_PENDING_PKCE: dict[str, tuple[str, float]] = {}  # state -> (code_verifier, created_at)
_PKCE_TTL_S = 600.0


def _dpapi_key_path(vault_dir: Path) -> Path:
    return Path(vault_dir).resolve() / ".openrouter_oauth.dpapi"


def save_openrouter_oauth_key(vault_dir: Path, api_key: str) -> bool:
    """Persist OpenRouter OAuth-issued API key encrypted with Windows DPAPI (never plaintext)."""
    cleaned = str(api_key or "").strip()
    if not cleaned or os.name != "nt":
        return False
    p = _dpapi_key_path(vault_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    blob = dpapi_protect(cleaned.encode("utf-8"))
    if not blob:
        return False
    p.write_bytes(blob)
    return True


def load_openrouter_oauth_key(vault_dir: Path) -> str:
    """Load DPAPI-protected OpenRouter OAuth key from local vault directory."""
    if os.name != "nt":
        return ""
    p = _dpapi_key_path(vault_dir)
    if not p.is_file():
        return ""
    try:
        raw = dpapi_unprotect(p.read_bytes())
        return raw.decode("utf-8").strip() if raw else ""
    except (OSError, ValueError):
        return ""


def clear_openrouter_oauth_key(vault_dir: Path) -> bool:
    """Remove locally cached OpenRouter OAuth credentials."""
    p = _dpapi_key_path(vault_dir)
    if p.is_file():
        try:
            p.unlink()
            return True
        except OSError:
            return False
    return True


def start_openrouter_oauth(callback_base_url: str) -> dict[str, str]:
    """Generate PKCE S256 verifier/challenge and return OpenRouter OAuth authorization URL."""
    verifier = secrets.token_urlsafe(48)
    state = secrets.token_urlsafe(16)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")

    now = time.monotonic()
    with _PKCE_LOCK:
        # Prune expired states
        expired = [k for k, (_v, ts) in _PENDING_PKCE.items() if now - ts > _PKCE_TTL_S]
        for k in expired:
            _PENDING_PKCE.pop(k, None)
        _PENDING_PKCE[state] = (verifier, now)

    cb = f"{callback_base_url.rstrip('/')}/api/ai/oauth/openrouter/callback?state={urllib.parse.quote(state)}"
    params = urllib.parse.urlencode({
        "callback_url": cb,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    return {
        "auth_url": f"{OPENROUTER_AUTH_URL}?{params}",
        "state": state,
    }


def exchange_openrouter_oauth_code(
    vault_dir: Path,
    code: str,
    state: str,
    *,
    opener: urllib.request.OpenerDirector | None = None,
) -> dict[str, object]:
    """Exchange OpenRouter OAuth PKCE authorization code for an API key and store via DPAPI."""
    if not code or not state:
        return {"success": False, "error": "缺少 OAuth code 或 state 參數"}

    with _PKCE_LOCK:
        entry = _PENDING_PKCE.pop(state, None)
    if not entry:
        return {"success": False, "error": "OAuth state 無效或已過期，請重新點擊授權登入"}
    verifier, created_at = entry
    if (time.monotonic() - created_at) > _PKCE_TTL_S:
        return {"success": False, "error": "OAuth 授權逾時，請重新點擊登入"}

    payload = json.dumps({
        "code": code,
        "code_verifier": verifier,
        "code_challenge_method": "S256",
    }).encode("utf-8")
    req = urllib.request.Request(
        OPENROUTER_EXCHANGE_URL,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "User-Agent": f"LINE-Vault/{APP_VERSION}",
        },
        method="POST",
    )
    try:
        resp_ctx = opener.open(req, timeout=15) if opener is not None else urllib.request.urlopen(req, timeout=15)
        with resp_ctx as resp:
            data = json.loads(resp.read().decode("utf-8"))
        key = str(data.get("key") or "").strip()
        if not key:
            return {"success": False, "error": "OpenRouter 回應未包含授權金鑰"}
        if not save_openrouter_oauth_key(vault_dir, key):
            return {"success": False, "error": "無法將授權金鑰安全存入本機 DPAPI"}
        return {"success": True, "connected": True}
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return {"success": False, "error": f"OpenRouter OAuth 交換失敗：{exc}"}


def _find_cli_executable(exe_name: str) -> str:
    """Locate a local AI CLI via PATH first, then common Windows user install paths."""
    found = shutil.which(exe_name)
    if found:
        return found
    if os.name == "nt":
        home = Path.home()
        local_app = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
        roaming_app = Path(os.environ.get("APPDATA") or (home / "AppData" / "Roaming"))
        candidates = [
            local_app / "agy" / "bin" / f"{exe_name}.exe",
            home / "bin" / f"{exe_name}.cmd",
            home / "bin" / f"{exe_name}.exe",
            home / ".local" / "bin" / f"{exe_name}.exe",
            roaming_app / "npm" / f"{exe_name}.cmd",
            local_app / "Programs" / "OpenAI" / "Codex" / "bin" / f"{exe_name}.exe",
        ]
        for cand in candidates:
            if cand.is_file():
                return str(cand)
    return ""


def detect_local_ai_clis() -> dict[str, dict[str, object]]:
    """Detect locally installed OAuth-capable AI CLIs (`agy`, `claude`, `codex`, `gemini`)."""
    specs = {
        "cli_agy": ("agy", "Antigravity / agy CLI (本機 Google OAuth)"),
        "cli_claude": ("claude", "Claude Code CLI (本機 OAuth)"),
        "cli_codex": ("codex", "Codex CLI / ChatGPT (本機 OAuth)"),
        "cli_gemini": ("gemini", "Gemini CLI (本機 Google OAuth)"),
    }
    found: dict[str, dict[str, object]] = {}
    for pid, (exe_name, label) in specs.items():
        exe_path = _find_cli_executable(exe_name)
        found[pid] = {
            "id": pid,
            "label": label,
            "available": bool(exe_path),
            "path": exe_path,
        }
    return found


def list_ai_providers(vault_dir: Path, settings: dict) -> dict[str, object]:
    """Return all available AI providers, OAuth connection state, and selectable models."""
    or_connected = bool(load_openrouter_oauth_key(vault_dir))
    clis = detect_local_ai_clis()
    custom_ep = str(settings.get("llm_endpoint_url") or "").strip()
    custom_model = str(settings.get("llm_model_name") or "").strip() or "llama3.2"

    providers = [
        {
            "id": "openrouter_oauth",
            "label": "OpenRouter OAuth（Claude / GPT / Gemini / DeepSeek）",
            "available": or_connected,
            "oauth": True,
            "connected": or_connected,
            "models": OPENROUTER_DEFAULT_MODELS,
            "default_model": str(settings.get("ai_oauth_model") or OPENROUTER_DEFAULT_MODELS[0]),
        },
        {
            **clis["cli_agy"],
            "oauth": True,
            "connected": clis["cli_agy"]["available"],
            "models": ["default"],
            "default_model": "default",
        },
        {
            **clis["cli_claude"],
            "oauth": True,
            "connected": clis["cli_claude"]["available"],
            "models": ["default"],
            "default_model": "default",
        },
        {
            **clis["cli_codex"],
            "oauth": True,
            "connected": clis["cli_codex"]["available"],
            "models": ["default"],
            "default_model": "default",
        },
        {
            **clis["cli_gemini"],
            "oauth": True,
            "connected": clis["cli_gemini"]["available"],
            "models": ["default"],
            "default_model": "default",
        },
        {
            "id": "custom_endpoint",
            "label": f"自訂端點 / 本機 Ollama ({custom_model})",
            "available": bool(custom_ep),
            "oauth": False,
            "connected": bool(custom_ep),
            "models": [custom_model],
            "default_model": custom_model,
        },
        {
            "id": "local_rules",
            "label": "純本機規則式分析（零外送・離線）",
            "available": True,
            "oauth": False,
            "connected": True,
            "models": ["local-smart-rules"],
            "default_model": "local-smart-rules",
        },
    ]
    return {
        "default_provider": str(settings.get("ai_default_provider") or ("openrouter_oauth" if or_connected else "local_rules")),
        "openrouter_connected": or_connected,
        "providers": providers,
    }


def _invoke_openrouter(
    vault_dir: Path,
    prompt: str,
    model: str,
    *,
    opener: urllib.request.OpenerDirector | None = None,
) -> tuple[str, str]:
    api_key = load_openrouter_oauth_key(vault_dir)
    if not api_key:
        raise ValueError("OpenRouter 尚未完成 OAuth 授權，請先到設定頁點擊「透過 OpenRouter OAuth 登入」。")
    eff_model = (model or "").strip() or OPENROUTER_DEFAULT_MODELS[0]
    body = json.dumps({
        "model": eff_model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": "你是專業的 LINE 對話與業務分析助理，請以繁體中文簡潔、結構化回覆。"},
            {"role": "user", "content": prompt},
        ],
    }).encode("utf-8")
    req = urllib.request.Request(
        OPENROUTER_CHAT_URL,
        data=body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/SanHsien/line-vault",
            "X-Title": "LINE Vault",
            "User-Agent": f"LINE-Vault/{APP_VERSION}",
        },
        method="POST",
    )
    resp_ctx = opener.open(req, timeout=45) if opener is not None else urllib.request.urlopen(req, timeout=45)
    with resp_ctx as resp:
        data = json.loads(resp.read().decode("utf-8"))
    content = str(data["choices"][0]["message"]["content"]).strip()
    return content, f"openrouter:{eff_model}"


def _invoke_local_cli(provider_id: str, prompt: str, model: str = "", timeout_s: int = 75) -> tuple[str, str]:
    import tempfile

    if provider_id not in ("cli_agy", "cli_claude", "cli_codex", "cli_gemini"):
        raise ValueError(f"Unsupported CLI provider: {provider_id}")
    exe_name = {
        "cli_agy": "agy",
        "cli_claude": "claude",
        "cli_codex": "codex",
        "cli_gemini": "gemini",
    }[provider_id]
    exe_path = _find_cli_executable(exe_name)
    if not exe_path:
        raise ValueError(f"本機未偵測到 {exe_name} CLI，請確認已安裝並完成 OAuth 登入。")

    tmp_out: Path | None = None
    stdin_text: str | None = prompt
    if provider_id == "cli_agy":
        # Keep CLI arguments 100% static constants and pass dynamic conversation prompt via stdin
        cmd = [
            exe_path,
            "--output-format",
            "text",
            "--input-format",
            "text",
            "--effort",
            "low",
            "--sandbox",
            "--disable-slash-commands",
            "--print=請依照標準輸入（stdin）中的完整指令與對話內容回覆。",
        ]
        stdin_text = prompt
    elif provider_id == "cli_claude":
        cmd = [exe_path, "-p", "--output-format", "text"]
    elif provider_id == "cli_codex":
        fd, tmp_name = tempfile.mkstemp(prefix="lv_codex_", suffix=".txt")
        os.close(fd)
        tmp_out = Path(tmp_name)
        eff_model = _ALLOWED_CODEX_MODELS.get((model or "").strip(), "gpt-5.6-sol")
        cmd = [
            exe_path,
            "exec",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
            "--ephemeral",
            "-m",
            eff_model,
            "-c",
            'model_reasoning_effort="low"',
            "-o",
            str(tmp_out),
            "-",
        ]
    else:
        cmd = [exe_path, "-p", ""]

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            cmd,
            input=stdin_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            shell=False,
            creationflags=creationflags,
        )
    except subprocess.TimeoutExpired as exc:
        if tmp_out and tmp_out.exists():
            tmp_out.unlink(missing_ok=True)
        raise ValueError(
            f"{exe_name} CLI 逾時（超過 {timeout_s} 秒未回應），可能是本機網路連線或 MCP 設定異常，建議改選其他 AI 引擎或 OpenRouter OAuth。"
        ) from exc

    out = ""
    if tmp_out is not None:
        try:
            if tmp_out.is_file():
                out = tmp_out.read_text(encoding="utf-8", errors="replace").strip()
        finally:
            tmp_out.unlink(missing_ok=True)
    if not out:
        out = (proc.stdout or "").strip()

    if proc.returncode != 0 and not out:
        err_msg = (proc.stderr or "").strip()[:260]
        raise ValueError(f"{exe_name} CLI 執行失敗（exit {proc.returncode}）：{err_msg}")
    return out, f"oauth-cli:{exe_name}"


def invoke_ai_text(
    provider_id: str,
    prompt: str,
    *,
    settings: dict,
    vault_dir: Path,
    model: str = "",
    opener: urllib.request.OpenerDirector | None = None,
) -> tuple[str, str]:
    """Invoke the selected AI provider with redacted prompt text and return `(text, engine_label)`."""
    pid = str(provider_id or "local_rules").strip()
    if pid == "openrouter_oauth":
        return _invoke_openrouter(vault_dir, prompt, model, opener=opener)
    if pid in ("cli_agy", "cli_claude", "cli_codex", "cli_gemini"):
        return _invoke_local_cli(pid, prompt, model=model)
    if pid == "custom_endpoint":
        from line_vault.analyzer import resolve_openai_chat_completions_url

        ep = resolve_openai_chat_completions_url(str(settings.get("llm_endpoint_url") or ""))
        eff_model = (model or "").strip() or str(settings.get("llm_model_name") or "llama3.2")
        headers = {"Content-Type": "application/json", "User-Agent": f"LINE-Vault/{APP_VERSION}"}
        api_key = str(settings.get("llm_api_key") or "").strip()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload = json.dumps({
            "model": eff_model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": "你是專業的 LINE 對話與業務分析助理，請以繁體中文簡潔、結構化回覆。"},
                {"role": "user", "content": prompt},
            ],
        }).encode("utf-8")
        req = urllib.request.Request(ep, data=payload, headers=headers, method="POST")
        resp_ctx = opener.open(req, timeout=45) if opener is not None else urllib.request.urlopen(req, timeout=45)
        with resp_ctx as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return str(data["choices"][0]["message"]["content"]).strip(), f"custom:{eff_model}"
    raise ValueError(f"Unsupported AI provider: {pid}")


def analyze_single_message(
    db,
    vault_dir: Path,
    *,
    message_id: str,
    provider_id: str = "local_rules",
    model: str = "",
    custom_question: str = "",
    opener: urllib.request.OpenerDirector | None = None,
) -> dict[str, object]:
    """Analyze one specific message (+ surrounding ±4 messages context) with the user's chosen AI."""
    target = db.get_message(message_id)
    if not target:
        raise ValueError(f"找不到訊息：{message_id}")

    chat_id = str(target.get("chat_id") or "")
    chat = db.get_chat(chat_id) or {}
    chat_name = str(chat.get("chat_name") or chat_id)

    all_msgs = db.search_messages(chat_id=chat_id, limit=0)
    idx = next((i for i, m in enumerate(all_msgs) if m.get("message_id") == message_id), -1)
    if idx >= 0:
        ctx_msgs = all_msgs[max(0, idx - 4) : min(len(all_msgs), idx + 5)]
    else:
        ctx_msgs = [target]

    target_text = str(target.get("text_content") or target.get("file_name") or "").strip()
    target_sender = str(target.get("sender_name") or "成員")

    # Local rule-based fast analysis (zero network egress)
    if provider_id == "local_rules":
        has_q = any(w in target_text for w in ("?", "？", "請問", "能否", "可以嗎", "何時"))
        has_money = any(w in target_text for w in ("報價", "請款", "發票", "金額", "匯款", "元", "NT$"))
        intent = "提問／待答覆" if has_q else ("款項／報價相關" if has_money else "一般資訊／進度同步")
        reply = (
            f"收到 {target_sender} 的訊息，我確認後馬上回覆您！"
            if has_q
            else f"收到，感謝 {target_sender} 同步！"
        )
        return {
            "success": True,
            "message_id": message_id,
            "chat_name": chat_name,
            "engine_used": "local-smart-rules",
            "analysis": f"【對象】{target_sender}\n【意圖判斷】{intent}\n【內容摘要】{target_text[:200]}",
            "suggested_reply": reply,
        }

    # Redact sensitive patterns before sending to external OAuth/CLI providers
    ctx_lines = []
    for m in ctx_msgs:
        marker = "👉 [目標訊息] " if m.get("message_id") == message_id else "   "
        sn = str(m.get("sender_name") or "成員")
        txt = redact_sensitive_text(str(m.get("text_content") or m.get("file_name") or ""))[0]
        ctx_lines.append(f"{marker}{sn}: {txt}")

    question_block = f"\n使用者額外指定問題：{custom_question.strip()}" if custom_question.strip() else ""
    prompt = (
        f"聊天室：{chat_name}\n"
        f"以下是該則目標訊息與前後文脈絡：\n"
        + "\n".join(ctx_lines)
        + question_block
        + "\n\n請以繁體中文輸出 JSON 物件（不要多餘前言），格式如下：\n"
        '{"analysis": "針對目標訊息的重點解讀、隱含意圖、待辦或風險（3-5句）", "suggested_reply": "一則自然得體可直接回覆的草稿"}'
    )
    settings = db.get_settings()
    raw_out, engine_label = invoke_ai_text(
        provider_id,
        prompt,
        settings=settings,
        vault_dir=vault_dir,
        model=model,
        opener=opener,
    )
    # Try JSON parse; fall back gracefully to raw text
    analysis_text = raw_out
    suggested_reply = ""
    try:
        cleaned = raw_out.strip()
        if cleaned.startswith("```"):
            lines = cleaned.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            cleaned = "\n".join(lines).strip()
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            analysis_text = str(parsed.get("analysis") or raw_out).strip()
            suggested_reply = str(parsed.get("suggested_reply") or "").strip()
    except json.JSONDecodeError:
        pass

    return {
        "success": True,
        "message_id": message_id,
        "chat_name": chat_name,
        "engine_used": engine_label,
        "analysis": analysis_text,
        "suggested_reply": suggested_reply,
    }
