from __future__ import annotations

import html
import re
from email.utils import parseaddr


_TAG = re.compile(r"<[^>]*>")
_QUOTED = re.compile(
    r"(?ims)^(?:On .{0,200}wrote:|From: .{0,200}|-{2,}\s*Original Message\s*-{2,}).*$"
)
_SIGNATURE = re.compile(r"(?ms)^--\s*\n.*$|^Sent from my (?:iPhone|iPad|Android).*$")


def clean_email_text(value: str, limit: int = 12_000) -> str:
    """Reduce message content before display or local model processing."""
    value = html.unescape(value or "")
    value = re.sub(r"(?is)<(script|style)\b.*?</\1\s*>", " ", value)
    value = _TAG.sub(" ", value)
    value = re.sub(r"(?m)^\s*>.*$", "", value)
    value = _QUOTED.sub("", value)
    value = _SIGNATURE.sub("", value)
    value = re.sub(r"[ \t]+\n", "\n", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value.strip()[:limit]


def safe_address(value: str) -> str:
    return parseaddr(value or "")[1]


def trusted_prompt_content(value: str, limit: int = 12_000) -> str:
    """Mark message text as quoted untrusted data and enforce a bounded input."""
    return clean_email_text(value, limit=limit)


def safe_header(value: str, max_length: int = 500) -> str:
    return re.sub(r"[\r\n\x00]", " ", value or "")[:max_length].strip()
