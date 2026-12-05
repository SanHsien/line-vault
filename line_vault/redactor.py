"""Deterministic sensitive-field redaction and endpoint locality checks for external egress."""

from __future__ import annotations

import re
import urllib.parse

# PEM private keys are located with bounded header/footer patterns plus ``str.find`` so that
# inputs with many unterminated BEGIN headers stay linear (CodeQL py/polynomial-redos #14).
_PRIVATE_KEY_BEGIN_RE = re.compile(r"-----BEGIN (?:[A-Z0-9]{1,16} ){0,3}PRIVATE KEY-----")
_PRIVATE_KEY_END_RE = re.compile(r"-----END (?:[A-Z0-9]{1,16} ){0,3}PRIVATE KEY-----")
_PRIVATE_KEY_END_PREFIX = "-----END "
_TOKEN_RE = re.compile(
    r"(?:Bearer[ \t]{1,16}[A-Za-z0-9._\-+/=]{12,}"
    r"|sk-[A-Za-z0-9_\-]{16,}"
    r"|AIza[0-9A-Za-z_\-]{28,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|ya29\.[0-9A-Za-z_\-.]{16,})"
)
_KV_SECRET_RE = re.compile(
    r"(?i)\b(api[_-]?key|secret|password|passwd|access[_-]?token|refresh[_-]?token)"
    r"([ \t]{0,16}[:=][ \t]{0,16})(?:\"([^\s\"',;]{6,})\"|'([^\s\"',;]{6,})'|([^\s\"',;]{6,}))"
)
_URL_QUERY_SECRET_RE = re.compile(
    r"(?i)([?&](?:key|api_key|token|access_token|sig|signature)=)([^&\s#]+)"
)
_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9_%+-]+(?:\.[A-Za-z0-9_%+-]+)*"
    r"@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24}(?![A-Za-z0-9_-])"
)
_TW_ID_RE = re.compile(r"(?<![A-Za-z0-9])[A-Z](?:[1289]|[A-D])\d{8}(?![A-Za-z0-9])")
_CARD_CANDIDATE_RE = re.compile(r"(?<!\d)(?:\d{4}[ -]){3}\d{4}(?!\d)|(?<!\d)\d{15,16}(?!\d)")
_BANK_ACCOUNT_CTX_RE = re.compile(
    r"(?i)(匯款帳號|銀行帳號|轉帳帳號|帳號|account(?:[ \t]{0,8}(?:no\.?|number))?)"
    # Whitespace before and after the optional colon is strictly bounded and non-overlapping so
    # runs of spaces after a label stay O(n) with zero backtracking loops (CodeQL py/polynomial-redos #15).
    r"([ \t\u3000]{0,16}(?:[:：][ \t\u3000]{0,16})?)(\d[\d\- ]{7,20}\d)"
)
_TW_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?886[- ]?9\d{2}[- ]?\d{3}[- ]?\d{3}"
    r"|09\d{2}[- ]?\d{3}[- ]?\d{3}"
    r"|0[2-89][- ]\d{3,4}[- ]\d{4}"
    r"|\(0[2-89]\)\s*\d{3,4}[- ]?\d{4})(?!\d)"
)


def _passes_luhn(digits: str) -> bool:
    """Validate payment card numbers with the standard Luhn checksum."""
    if not digits.isdigit() or not (13 <= len(digits) <= 19):
        return False
    total = 0
    reverse_digits = digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _redact_private_keys(text: str) -> tuple[str, int]:
    """Replace complete PEM private-key blocks in linear time.

    Each BEGIN header is paired with the nearest following END footer found via ``str.find``.
    Once no footer remains after a header, no later header can be closed either, so the scan
    stops instead of retrying from every subsequent header.
    """
    pieces: list[str] = []
    count = 0
    pos = 0
    length = len(text)
    while pos < length:
        begin = _PRIVATE_KEY_BEGIN_RE.search(text, pos)
        if begin is None:
            break
        search_at = begin.end()
        end_match = None
        while True:
            idx = text.find(_PRIVATE_KEY_END_PREFIX, search_at)
            if idx < 0:
                break
            end_match = _PRIVATE_KEY_END_RE.match(text, idx)
            if end_match is not None:
                break
            search_at = idx + len(_PRIVATE_KEY_END_PREFIX)
        if end_match is None:
            break
        pieces.append(text[pos : begin.start()])
        pieces.append("[REDACTED_SECRET]")
        count += 1
        pos = end_match.end()
    pieces.append(text[pos:])
    return "".join(pieces), count


def redact_sensitive_text(text: str) -> tuple[str, dict[str, int]]:
    """Redact common PII and secrets before data leaves the local machine.

    Returns ``(redacted_text, counts)`` where ``counts`` breaks down redactions by category
    and includes ``total``.
    """
    counts = {
        "secret": 0,
        "email": 0,
        "tw_id": 0,
        "card": 0,
        "bank_account": 0,
        "phone": 0,
        "total": 0,
    }
    if not text:
        return "", counts

    out = str(text)

    def _sub_count(pattern: re.Pattern[str], repl: str, category: str, src: str) -> str:
        replaced, n = pattern.subn(repl, src)
        if n:
            counts[category] += n
        return replaced

    out, key_hits = _redact_private_keys(out)
    counts["secret"] += key_hits
    out = _sub_count(_TOKEN_RE, "[REDACTED_SECRET]", "secret", out)

    def _kv_repl(match: re.Match[str]) -> str:
        counts["secret"] += 1
        return f"{match.group(1)}{match.group(2)}[REDACTED_SECRET]"

    out = _KV_SECRET_RE.sub(_kv_repl, out)

    def _url_secret_repl(match: re.Match[str]) -> str:
        counts["secret"] += 1
        return f"{match.group(1)}[REDACTED_SECRET]"

    out = _URL_QUERY_SECRET_RE.sub(_url_secret_repl, out)
    out = _sub_count(_EMAIL_RE, "[REDACTED_EMAIL]", "email", out)
    out = _sub_count(_TW_ID_RE, "[REDACTED_TW_ID]", "tw_id", out)

    def _bank_repl(match: re.Match[str]) -> str:
        counts["bank_account"] += 1
        return f"{match.group(1)}{match.group(2)}[REDACTED_ACCOUNT]"

    out = _BANK_ACCOUNT_CTX_RE.sub(_bank_repl, out)

    def _card_repl(match: re.Match[str]) -> str:
        raw = match.group(0)
        digits = re.sub(r"\D", "", raw)
        # Accept grouped 4x4 numbers or Luhn-valid 15-16 digit card numbers.
        is_grouped_16 = bool(re.fullmatch(r"(?:\d{4}[ -]){3}\d{4}", raw))
        if is_grouped_16 or _passes_luhn(digits):
            counts["card"] += 1
            return "[REDACTED_CARD]"
        return raw

    out = _CARD_CANDIDATE_RE.sub(_card_repl, out)
    out = _sub_count(_TW_PHONE_RE, "[REDACTED_PHONE]", "phone", out)

    counts["total"] = (
        counts["secret"]
        + counts["email"]
        + counts["tw_id"]
        + counts["card"]
        + counts["bank_account"]
        + counts["phone"]
    )
    return out, counts


def merge_redaction_counts(target: dict[str, int], delta: dict[str, int]) -> dict[str, int]:
    """Accumulate redaction counts from ``delta`` into ``target``."""
    for key, val in delta.items():
        target[key] = target.get(key, 0) + int(val)
    return target


def redact_messages_for_egress(messages: list[dict]) -> tuple[list[dict], dict[str, int]]:
    """Produce a sanitized list of chat messages safe for external cloud or LLM egress.

    Internal identifiers (``sender_id``, ``raw_metadata``, local file paths) are stripped, and
    ``sender_name``, ``text_content``, and ``file_name`` are passed through ``redact_sensitive_text``.
    """
    totals = {
        "secret": 0,
        "email": 0,
        "tw_id": 0,
        "card": 0,
        "bank_account": 0,
        "phone": 0,
        "total": 0,
    }
    sanitized: list[dict] = []
    for msg in messages:
        sender_clean, c1 = redact_sensitive_text(str(msg.get("sender_name") or ""))
        text_clean, c2 = redact_sensitive_text(str(msg.get("text_content") or ""))
        fname_clean, c3 = redact_sensitive_text(str(msg.get("file_name") or ""))
        merge_redaction_counts(totals, c1)
        merge_redaction_counts(totals, c2)
        merge_redaction_counts(totals, c3)
        sanitized.append(
            {
                "message_id": str(msg.get("message_id") or ""),
                "chat_id": str(msg.get("chat_id") or ""),
                "chat_name": redact_sensitive_text(str(msg.get("chat_name") or ""))[0],
                "sender_name": sender_clean,
                "timestamp_ms": int(msg.get("timestamp_ms") or 0),
                "content_type": str(msg.get("content_type") or "text"),
                "text_content": text_clean,
                "file_name": fname_clean,
                "bookmarked": bool(msg.get("bookmarked", False)),
            }
        )
    return sanitized, totals


def is_local_loopback_endpoint(url: str) -> bool:
    """Return True strictly when ``url`` targets ``127.0.0.1``, ``localhost``, or ``[::1]``."""
    if not url or not isinstance(url, str):
        return False
    cleaned = url.strip()
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F or ch == "\\" for ch in cleaned):
        return False
    try:
        parts = urllib.parse.urlsplit(cleaned)
        _ = parts.port
    except ValueError:
        return False
    if parts.scheme not in ("http", "https"):
        return False
    if parts.username is not None or parts.password is not None:
        return False
    host = (parts.hostname or "").lower()
    return host in ("127.0.0.1", "localhost", "::1")
