"""Opt-in Google Drive / Google Sheets / HTTPS webhook cloud mirror with mandatory PII redaction."""

from __future__ import annotations

import datetime
import http.client
import ipaddress
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request

from line_vault import APP_VERSION
from line_vault.db import VaultDB
from line_vault.redactor import redact_messages_for_egress, redact_sensitive_text

_GOOGLE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,128}$")
_SAFE_SHEET_RANGE_RE = re.compile(r"^[^?#\r\n\x00\\]{1,128}$")
_ALLOWED_WEBHOOK_REDIRECT_HOSTS = frozenset({
    "script.google.com",
    "script.googleusercontent.com",
})


def _is_public_ip_host(hostname: str) -> bool:
    """Reject loopback, private, link-local, multicast, and reserved IP targets against SSRF."""
    if not hostname:
        return False
    lowered = hostname.strip().lower()
    if lowered in ("localhost", "localhost.localdomain"):
        return False
    try:
        ip_obj = ipaddress.ip_address(lowered)
        return not (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        )
    except ValueError:
        pass

    try:
        infos = socket.getaddrinfo(lowered, 443, type=socket.SOCK_STREAM)
    except OSError:
        # If DNS cannot resolve yet, allow the opener/network layer to report URLError,
        # unless it is an obvious local name.
        return not lowered.endswith((".local", ".internal", ".lan"))

    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        addr_str = str(sockaddr[0])
        try:
            ip_obj = ipaddress.ip_address(addr_str)
        except ValueError:
            return False
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            return False
    return True


def validate_webhook_https_url(raw_url: str, *, resolve_dns: bool = True) -> str:
    """Validate that a webhook target is a safe public HTTPS URL."""
    if not raw_url or not isinstance(raw_url, str):
        raise ValueError("CLOUD_MIRROR_INVALID_ENDPOINT: endpoint URL is empty")
    cleaned = raw_url.strip()
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F or ch == "\\" for ch in cleaned):
        raise ValueError("CLOUD_MIRROR_INVALID_ENDPOINT: unsafe characters in URL")
    try:
        parts = urllib.parse.urlsplit(cleaned)
        port = parts.port
    except ValueError as exc:
        raise ValueError("CLOUD_MIRROR_INVALID_ENDPOINT: malformed URL") from exc
    if parts.scheme != "https":
        raise ValueError("CLOUD_MIRROR_INVALID_ENDPOINT: webhook URL must use https://")
    if parts.username is not None or parts.password is not None or parts.fragment:
        raise ValueError("CLOUD_MIRROR_INVALID_ENDPOINT: credentials and fragments are not allowed")
    host = (parts.hostname or "").strip()
    if not host:
        raise ValueError("CLOUD_MIRROR_INVALID_ENDPOINT: missing host")
    if resolve_dns and not _is_public_ip_host(host):
        raise ValueError("CLOUD_MIRROR_INVALID_ENDPOINT: private or loopback host is blocked")
    elif not resolve_dns:
        try:
            ip_obj = ipaddress.ip_address(host)
            if (
                ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_multicast
                or ip_obj.is_reserved
                or ip_obj.is_unspecified
            ):
                raise ValueError("CLOUD_MIRROR_INVALID_ENDPOINT: private or loopback IP is blocked")
        except ValueError as exc:
            if "CLOUD_MIRROR_INVALID_ENDPOINT" in str(exc):
                raise
            if host.lower() in ("localhost", "localhost.localdomain"):
                raise ValueError("CLOUD_MIRROR_INVALID_ENDPOINT: localhost is blocked") from None
    netloc = f"{host}:{port}" if port else host
    return urllib.parse.urlunsplit(("https", netloc, parts.path or "/", parts.query, ""))


class _CloudMirrorRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Allow HTTPS redirects only for Google Apps Script execution hosts."""

    max_redirections = 3

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            parts = urllib.parse.urlsplit(newurl)
        except ValueError as exc:
            raise urllib.error.HTTPError(req.full_url, code, "invalid redirect URL", headers, fp) from exc
        host = (parts.hostname or "").lower()
        if parts.scheme != "https" or host not in _ALLOWED_WEBHOOK_REDIRECT_HOSTS:
            raise urllib.error.HTTPError(
                req.full_url,
                code,
                "cloud mirror redirect to untrusted host blocked",
                headers,
                fp,
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def build_cloud_mirror_payload(db: VaultDB, chat_id: str | None = None) -> dict:
    """Collect monitored chats (or one specified chat) and redact all sensitive fields before egress."""
    if chat_id:
        chat = db.get_chat(chat_id)
        if not chat:
            raise ValueError(f"Chat not found: {chat_id}")
        chats = [chat]
    else:
        chats = db.list_chats(only_monitored=True)
        if not chats:
            chats = db.list_chats()

    exported_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
    all_messages: list[dict] = []
    redacted_chats: list[dict] = []
    total_counts = {
        "secret": 0,
        "email": 0,
        "tw_id": 0,
        "card": 0,
        "bank_account": 0,
        "phone": 0,
        "total": 0,
    }

    for c in chats:
        cid = c["chat_id"]
        cname_clean, c_counts = redact_sensitive_text(str(c.get("chat_name") or ""))
        notes_clean, n_counts = redact_sensitive_text(str(c.get("notes") or ""))
        for k in total_counts:
            total_counts[k] += c_counts.get(k, 0) + n_counts.get(k, 0)

        msgs = db.search_messages(chat_id=cid, limit=0)
        sanitized_msgs, m_counts = redact_messages_for_egress(msgs)
        for k in total_counts:
            total_counts[k] += m_counts.get(k, 0)

        insight = db.get_latest_insight(cid)
        summary_clean = ""
        if insight and insight.get("summary"):
            summary_clean, s_counts = redact_sensitive_text(str(insight["summary"]))
            for k in total_counts:
                total_counts[k] += s_counts.get(k, 0)

        redacted_chats.append(
            {
                "chat_id": cid,
                "chat_name": cname_clean,
                "chat_type": str(c.get("chat_type") or "group"),
                "message_count": len(sanitized_msgs),
                "summary": summary_clean,
                "notes": notes_clean,
            }
        )
        all_messages.extend(sanitized_msgs)

    return {
        "schema": "line_vault.cloud_mirror.v1",
        "exported_at": exported_at,
        "redacted": True,
        "redaction_counts": total_counts,
        "chats": redacted_chats,
        "messages": all_messages,
    }


def preview_cloud_mirror(db: VaultDB, chat_id: str | None = None) -> dict:
    """Return a non-network preview of what would leave the machine after PII redaction."""
    settings = db.get_settings()
    payload = build_cloud_mirror_payload(db, chat_id=chat_id)
    sample_messages = payload["messages"][:5]
    return {
        "enabled": bool(settings.get("cloud_mirror_enabled", False)),
        "mode": str(settings.get("cloud_mirror_mode") or "webhook"),
        "chat_count": len(payload["chats"]),
        "message_count": len(payload["messages"]),
        "redaction_counts": payload["redaction_counts"],
        "sample_messages": sample_messages,
    }


def sync_cloud_mirror(
    db: VaultDB,
    chat_id: str | None = None,
    *,
    opener: urllib.request.OpenerDirector | None = None,
    timeout: float = 25.0,
) -> dict:
    """Send redacted mirror payload to Google Sheets, Google Drive, or an HTTPS Apps Script webhook.

    Refuses with ``PermissionError`` unless ``cloud_mirror_enabled`` is explicitly True in settings.
    """
    settings = db.get_settings()
    if not settings.get("cloud_mirror_enabled", False):
        raise PermissionError("CLOUD_MIRROR_DISABLED: Google Drive / Sheets cloud mirror is disabled by default")

    mode = str(settings.get("cloud_mirror_mode") or "webhook").strip()
    endpoint = str(settings.get("cloud_mirror_endpoint") or "").strip()
    token = str(settings.get("cloud_mirror_token") or "").strip()
    sheet_range = str(settings.get("cloud_mirror_sheet_range") or "LINE_Vault!A1").strip()

    payload = build_cloud_mirror_payload(db, chat_id=chat_id)
    active_opener = opener if opener is not None else urllib.request.build_opener(_CloudMirrorRedirectHandler())

    headers = {
        "User-Agent": f"LINE-Vault/{APP_VERSION}",
    }

    if mode == "google_sheets":
        if not _GOOGLE_ID_RE.fullmatch(endpoint):
            raise ValueError("CLOUD_MIRROR_INVALID_SPREADSHEET_ID: valid Google Spreadsheet ID is required")
        if not token:
            raise PermissionError("CLOUD_MIRROR_TOKEN_MISSING: OAuth Bearer token is required for Google Sheets API")
        if not _SAFE_SHEET_RANGE_RE.fullmatch(sheet_range):
            raise ValueError("CLOUD_MIRROR_INVALID_SHEET_RANGE")

        encoded_range = urllib.parse.quote(sheet_range, safe="!:$A-Za-z0-9_")
        target_url = (
            f"https://sheets.googleapis.com/v4/spreadsheets/{endpoint}"
            f"/values/{encoded_range}:append?valueInputOption=RAW&insertDataOption=INSERT_ROWS"
        )
        rows = []
        for m in payload["messages"]:
            ts_ms = int(m.get("timestamp_ms") or 0)
            ts_iso = (
                datetime.datetime.fromtimestamp(ts_ms / 1000, tz=datetime.timezone.utc).isoformat()
                if ts_ms > 0
                else ""
            )
            rows.append([
                payload["exported_at"],
                m["chat_id"],
                m["chat_name"],
                m["message_id"],
                ts_iso,
                m["sender_name"],
                m["content_type"],
                m["text_content"],
                m["file_name"],
            ])
        body_bytes = json.dumps({"majorDimension": "ROWS", "values": rows}, ensure_ascii=False).encode("utf-8")
        headers["Authorization"] = f"Bearer {token}"
        headers["Content-Type"] = "application/json; charset=utf-8"

    elif mode == "google_drive":
        if endpoint and not _GOOGLE_ID_RE.fullmatch(endpoint):
            raise ValueError("CLOUD_MIRROR_INVALID_FOLDER_ID: Google Drive Folder ID format is invalid")
        if not token:
            raise PermissionError("CLOUD_MIRROR_TOKEN_MISSING: OAuth Bearer token is required for Google Drive API")

        target_url = "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart"
        ts_slug = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        metadata: dict[str, object] = {
            "name": f"line_vault_mirror_{ts_slug}.json",
            "mimeType": "application/json",
        }
        if endpoint:
            metadata["parents"] = [endpoint]

        boundary = "===line_vault_drive_mirror_boundary==="
        meta_part = json.dumps(metadata, ensure_ascii=False).encode("utf-8")
        media_part = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        body_bytes = (
            f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode("utf-8")
            + meta_part
            + f"\r\n--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode("utf-8")
            + media_part
            + f"\r\n--{boundary}--\r\n".encode("utf-8")
        )
        headers["Authorization"] = f"Bearer {token}"
        headers["Content-Type"] = f"multipart/related; boundary={boundary}"

    elif mode == "webhook":
        target_url = validate_webhook_https_url(endpoint, resolve_dns=(opener is None))
        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
        if token:
            headers["Authorization"] = f"Bearer {token}"
    else:
        raise ValueError(f"Unsupported cloud_mirror_mode: {mode}")

    req = urllib.request.Request(target_url, data=body_bytes, headers=headers, method="POST")
    try:
        with active_opener.open(req, timeout=timeout) as resp:
            status_code = getattr(resp, "status", 200)
            _ = resp.read(65536)
    except (urllib.error.HTTPError, urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
        raise ConnectionError(f"CLOUD_MIRROR_UPLOAD_FAILED: {type(exc).__name__}") from exc

    synced_at = payload["exported_at"]
    db.update_settings({"cloud_mirror_last_synced_at": synced_at})
    return {
        "success": True,
        "mode": mode,
        "status_code": status_code,
        "synced_at": synced_at,
        "chats_mirrored": len(payload["chats"]),
        "messages_mirrored": len(payload["messages"]),
        "redaction_counts": payload["redaction_counts"],
    }
