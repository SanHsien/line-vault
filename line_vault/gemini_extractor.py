"""Opt-in Gemini Vision & Function Calling extractor for receipts and contracts."""

from __future__ import annotations

import base64
import http.client
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

from line_vault import APP_VERSION
from line_vault.db import VaultDB
from line_vault.redactor import merge_redaction_counts, redact_sensitive_text

MAX_GEMINI_MEDIA_BYTES = 20 * 1024 * 1024
_MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{3,64}$")
SUPPORTED_EXTRACT_MIMES = frozenset({
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/gif",
    "application/pdf",
})

EXTRACT_FUNCTION_DECLARATION = {
    "name": "record_document_fields",
    "description": (
        "Extract structured receipt, invoice, quotation, or contract fields from the user-selected file."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "doc_type": {
                "type": "STRING",
                "description": "One of: receipt, invoice, contract, quotation, other.",
            },
            "title_or_subject": {
                "type": "STRING",
                "description": "Concise document title or subject.",
            },
            "vendor_or_counterparty": {
                "type": "STRING",
                "description": "Merchant, issuer, client, or contract counterparty name.",
            },
            "document_date": {
                "type": "STRING",
                "description": "Issue or transaction date in YYYY-MM-DD when available.",
            },
            "effective_or_due_date": {
                "type": "STRING",
                "description": "Payment due date or contract expiration/effective date if stated.",
            },
            "currency": {
                "type": "STRING",
                "description": "ISO currency code such as TWD, USD, JPY.",
            },
            "total_amount": {
                "type": "STRING",
                "description": "Total amount including tax as stated on the document.",
            },
            "tax_amount": {
                "type": "STRING",
                "description": "Tax / VAT amount if stated.",
            },
            "reference_number": {
                "type": "STRING",
                "description": "Receipt/invoice number or contract identifier.",
            },
            "line_items": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "description": {"type": "STRING"},
                        "quantity": {"type": "STRING"},
                        "amount": {"type": "STRING"},
                    },
                },
            },
            "key_terms": {
                "type": "ARRAY",
                "items": {"type": "STRING"},
                "description": "Key payment, warranty, renewal, or delivery obligations.",
            },
        },
        "required": ["doc_type", "title_or_subject"],
    },
}


def resolve_vault_media_path(db: VaultDB, vault_dir: Path, media_id: str) -> tuple[dict, Path]:
    """Resolve and strictly confine ``media_id`` to ``vault_dir`` or ``media_storage_dir``."""
    media = db.get_media(media_id)
    if not media:
        raise LookupError(f"Media not found: {media_id}")

    rel_path = str(media.get("vault_rel_path") or "")
    base_vault = os.path.normpath(os.path.realpath(str(vault_dir)))
    settings = db.get_settings()
    raw_custom = str(settings.get("media_storage_dir") or "").strip()
    custom_storage = os.path.normpath(os.path.realpath(raw_custom)) if raw_custom else ""

    allowed_roots = [base_vault]
    if custom_storage and os.path.isdir(custom_storage):
        allowed_roots.append(custom_storage)

    if os.path.isabs(rel_path):
        fullpath = os.path.normpath(os.path.realpath(rel_path))
    else:
        fullpath = os.path.normpath(os.path.realpath(os.path.join(base_vault, rel_path)))
        if not os.path.isfile(fullpath) and custom_storage:
            cand = os.path.normpath(os.path.realpath(os.path.join(custom_storage, rel_path)))
            if os.path.isfile(cand):
                fullpath = cand

    is_allowed = any(fullpath == root or fullpath.startswith(root + os.sep) for root in allowed_roots)
    if not is_allowed:
        raise PermissionError("MEDIA_PATH_FORBIDDEN: media file is outside authorized vault storage")
    if not os.path.isfile(fullpath):
        raise FileNotFoundError("Media file on disk not found")

    return media, Path(fullpath)


def _infer_supported_mime(media: dict, file_path: Path) -> str:
    mime = str(media.get("mime_type") or "").strip().lower()
    if mime in SUPPORTED_EXTRACT_MIMES:
        return mime
    fmt = str(media.get("format_name") or "").strip().lower()
    suffix = file_path.suffix.lower()
    if fmt == "pdf" or suffix == ".pdf":
        return "application/pdf"
    if fmt in ("jpg", "jpeg") or suffix in (".jpg", ".jpeg"):
        return "image/jpeg"
    if fmt == "png" or suffix == ".png":
        return "image/png"
    if fmt == "webp" or suffix == ".webp":
        return "image/webp"
    if fmt == "gif" or suffix == ".gif":
        return "image/gif"
    raise ValueError(f"UNSUPPORTED_MEDIA_FOR_GEMINI: {mime or suffix or 'unknown'}")


def _gather_redacted_context(db: VaultDB, media: dict, user_note: str = "") -> tuple[dict, dict[str, int]]:
    """Gather filename, message text, and user note with deterministic PII redaction."""
    totals = {
        "secret": 0,
        "email": 0,
        "tw_id": 0,
        "card": 0,
        "bank_account": 0,
        "phone": 0,
        "total": 0,
    }
    fname_clean, c1 = redact_sensitive_text(str(media.get("file_name") or ""))
    merge_redaction_counts(totals, c1)

    msg_text_clean = ""
    msg_id = str(media.get("message_id") or "")
    chat_id = str(media.get("chat_id") or "")
    if chat_id and msg_id:
        msgs = db.search_messages(chat_id=chat_id, limit=0)
        for m in msgs:
            if m.get("message_id") == msg_id:
                msg_text_clean, c2 = redact_sensitive_text(str(m.get("text_content") or ""))
                merge_redaction_counts(totals, c2)
                break

    note_clean, c3 = redact_sensitive_text(str(user_note or ""))
    merge_redaction_counts(totals, c3)
    return {
        "redacted_file_name": fname_clean,
        "redacted_message_text": msg_text_clean,
        "redacted_user_note": note_clean,
    }, totals


def build_extraction_preview(
    db: VaultDB,
    vault_dir: Path,
    media_id: str,
    user_note: str = "",
) -> dict:
    """Prepare the pre-egress confirmation preview before sending a file to Gemini."""
    settings = db.get_settings()
    api_key = str(settings.get("gemini_api_key") or "").strip()
    if not api_key:
        raise PermissionError("GEMINI_API_KEY_MISSING: Gemini API key is not configured")

    media, file_path = resolve_vault_media_path(db, vault_dir, media_id)
    mime_type = _infer_supported_mime(media, file_path)
    size_bytes = file_path.stat().st_size
    if size_bytes > MAX_GEMINI_MEDIA_BYTES:
        raise ValueError("GEMINI_MEDIA_TOO_LARGE: file exceeds 20 MiB inline limit")

    context_info, redaction_counts = _gather_redacted_context(db, media, user_note=user_note)
    model_name = str(settings.get("gemini_model") or "gemini-2.5-flash").strip()
    return {
        "media_id": media_id,
        "mime_type": mime_type,
        "size_bytes": size_bytes,
        "target_host": "generativelanguage.googleapis.com",
        "model": model_name,
        "context_preview": context_info,
        "redaction_counts": redaction_counts,
        "requires_confirmation": True,
    }


def _sanitize_extracted_fields(raw_args: dict) -> tuple[dict, dict[str, int]]:
    """Normalize Function Calling arguments and redact accidental IDs/cards/secrets in text values."""
    redaction_counts = {
        "secret": 0,
        "email": 0,
        "tw_id": 0,
        "card": 0,
        "bank_account": 0,
        "phone": 0,
        "total": 0,
    }

    def _clean_str(val: object) -> str:
        text, c = redact_sensitive_text(str(val or "").strip())
        merge_redaction_counts(redaction_counts, c)
        return text

    doc_type_raw = str(raw_args.get("doc_type") or "other").strip().lower()
    if doc_type_raw not in ("receipt", "invoice", "contract", "quotation", "other"):
        doc_type_raw = "other"

    line_items_out: list[dict] = []
    for item in raw_args.get("line_items") or []:
        if isinstance(item, dict):
            line_items_out.append({
                "description": _clean_str(item.get("description", "")),
                "quantity": _clean_str(item.get("quantity", "")),
                "amount": _clean_str(item.get("amount", "")),
            })

    key_terms_out: list[str] = []
    for term in raw_args.get("key_terms") or []:
        cleaned_term = _clean_str(term)
        if cleaned_term:
            key_terms_out.append(cleaned_term)

    normalized = {
        "doc_type": doc_type_raw,
        "title_or_subject": _clean_str(raw_args.get("title_or_subject", "")),
        "vendor_or_counterparty": _clean_str(raw_args.get("vendor_or_counterparty", "")),
        "document_date": _clean_str(raw_args.get("document_date", "")),
        "effective_or_due_date": _clean_str(raw_args.get("effective_or_due_date", "")),
        "currency": _clean_str(raw_args.get("currency", "")),
        "total_amount": _clean_str(raw_args.get("total_amount", "")),
        "tax_amount": _clean_str(raw_args.get("tax_amount", "")),
        "reference_number": _clean_str(raw_args.get("reference_number", "")),
        "line_items": line_items_out,
        "key_terms": key_terms_out,
    }
    return normalized, redaction_counts


def extract_media_fields(
    db: VaultDB,
    vault_dir: Path,
    media_id: str,
    *,
    confirmed: bool = False,
    user_note: str = "",
    lang: str = "zh-TW",
    opener: urllib.request.OpenerDirector | None = None,
    timeout: float = 45.0,
) -> dict:
    """Send a single user-confirmed vault file to Gemini Function Calling and persist extracted fields."""
    settings = db.get_settings()
    api_key = str(settings.get("gemini_api_key") or "").strip()
    if not api_key:
        raise PermissionError("GEMINI_API_KEY_MISSING: Gemini API key is not configured")
    if confirmed is not True:
        raise PermissionError(
            "GEMINI_EXTRACTION_UNCONFIRMED: explicit user confirmation is required before external upload"
        )

    model_name = str(settings.get("gemini_model") or "gemini-2.5-flash").strip()
    if not _MODEL_NAME_RE.fullmatch(model_name):
        raise ValueError("GEMINI_INVALID_MODEL_NAME")

    media, file_path = resolve_vault_media_path(db, vault_dir, media_id)
    mime_type = _infer_supported_mime(media, file_path)
    raw_bytes = file_path.read_bytes()
    if len(raw_bytes) > MAX_GEMINI_MEDIA_BYTES:
        raise ValueError("GEMINI_MEDIA_TOO_LARGE: file exceeds 20 MiB inline limit")

    context_info, pre_redactions = _gather_redacted_context(db, media, user_note=user_note)
    lang_hint = "English" if str(lang).lower().startswith("en") else "Traditional Chinese (繁體中文)"
    prompt_lines = [
        f"Analyze the attached file and call `record_document_fields` with structured fields in {lang_hint}.",
        "Do not output raw national ID numbers, full credit card numbers, or passwords.",
        f"Redacted filename: {context_info['redacted_file_name']}",
    ]
    if context_info["redacted_message_text"]:
        prompt_lines.append(f"Redacted chat context: {context_info['redacted_message_text']}")
    if context_info["redacted_user_note"]:
        prompt_lines.append(f"User note: {context_info['redacted_user_note']}")

    request_payload = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"text": "\n".join(prompt_lines)},
                    {
                        "inlineData": {
                            "mimeType": mime_type,
                            "data": base64.b64encode(raw_bytes).decode("ascii"),
                        }
                    },
                ],
            }
        ],
        "tools": [{"functionDeclarations": [EXTRACT_FUNCTION_DECLARATION]}],
        "toolConfig": {
            "functionCallingConfig": {
                "mode": "ANY",
                "allowedFunctionNames": ["record_document_fields"],
            }
        },
    }

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
    req = urllib.request.Request(
        url,
        data=json.dumps(request_payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "x-goog-api-key": api_key,
            "User-Agent": f"LINE-Vault/{APP_VERSION}",
        },
        method="POST",
    )

    active_opener = opener if opener is not None else urllib.request.build_opener()
    try:
        with active_opener.open(req, timeout=timeout) as resp:
            resp_bytes = resp.read(2 * 1024 * 1024)
    except (urllib.error.HTTPError, urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
        raise ConnectionError(f"GEMINI_API_REQUEST_FAILED: {type(exc).__name__}") from exc

    try:
        resp_json = json.loads(resp_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("GEMINI_INVALID_JSON_RESPONSE") from exc

    fn_args = None
    candidates = resp_json.get("candidates") if isinstance(resp_json, dict) else None
    if isinstance(candidates, list):
        for cand in candidates:
            content = cand.get("content") if isinstance(cand, dict) else None
            parts = content.get("parts") if isinstance(content, dict) else None
            if not isinstance(parts, list):
                continue
            for part in parts:
                if not isinstance(part, dict):
                    continue
                fc = part.get("functionCall")
                if isinstance(fc, dict) and fc.get("name") == "record_document_fields":
                    args_obj = fc.get("args")
                    if isinstance(args_obj, dict):
                        fn_args = args_obj
                        break
            if fn_args is not None:
                break

    if fn_args is None:
        raise ValueError("GEMINI_MISSING_FUNCTION_CALL: model response did not contain record_document_fields")

    normalized_fields, post_redactions = _sanitize_extracted_fields(fn_args)
    combined_redactions = dict(pre_redactions)
    merge_redaction_counts(combined_redactions, post_redactions)

    saved = db.save_media_extraction(
        media_id=media_id,
        doc_type=normalized_fields["doc_type"],
        extracted_fields=normalized_fields,
        redaction_summary=combined_redactions,
        model_used=model_name,
        message_id=str(media.get("message_id") or ""),
        chat_id=str(media.get("chat_id") or ""),
    )
    return saved
