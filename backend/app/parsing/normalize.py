"""MIME -> clean text. One code path for Gmail (raw), Graph ($value) and IMAP (RFC822)."""
from __future__ import annotations

import hashlib
import html
import re
from datetime import datetime, timezone
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import getaddresses, parseaddr, parsedate_to_datetime

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from app.parsing.types import NormalizedEmail

_BLOCK_TAGS = ("p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "table", "td")


def html_to_text(markup: str) -> str:
    tree = HTMLParser(markup)
    for tag in tree.css("script, style, head, title, meta"):
        tag.decompose()
    # make block-level elements produce line breaks / cells produce spaces
    for node in tree.css(",".join(_BLOCK_TAGS)):
        if node.tag in ("td",):
            node.insert_after(" ")
        else:
            node.insert_after("\n")
    root = tree.body or tree.root
    text = root.text(separator="", strip=False) if root else ""
    return html.unescape(text)


def clean_text(text: str, footer_patterns: list[str] | None = None) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ").replace("​", "")
    lines = []
    for line in text.split("\n"):
        line = re.sub(r"[ \t]+", " ", line).strip()
        if line.startswith(">"):  # quoted reply
            continue
        lines.append(line)
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    for pat in footer_patterns or []:
        m = re.search(pat, text)
        if m and m.start() > 40:  # never cut the whole mail
            text = text[: m.start()].rstrip()
    return text


def _best_body(msg: EmailMessage) -> str:
    plain = msg.get_body(preferencelist=("plain",))
    html_part = msg.get_body(preferencelist=("html",))
    plain_text = plain.get_content() if plain is not None else ""
    if html_part is not None:
        html_text = html_to_text(html_part.get_content())
        # many banks send a useless plain part ("view this mail in a browser") - prefer richer one
        if len(html_text.strip()) > len(plain_text.strip()) * 1.2:
            return html_text
    return plain_text


def parse_mime(
    raw: bytes,
    provider_message_id: str,
    folder: str | None = None,
    fallback_received_at: datetime | None = None,
    footer_patterns: list[str] | None = None,
    retain_raw: bool = False,
) -> NormalizedEmail:
    msg: EmailMessage = message_from_bytes(raw, policy=policy.default)  # type: ignore[assignment]
    from_name, from_addr = parseaddr(str(msg.get("From", "")))
    received_at = fallback_received_at
    if msg.get("Date"):
        try:
            received_at = parsedate_to_datetime(str(msg["Date"]))
        except (TypeError, ValueError):
            pass
    if received_at is None:
        received_at = datetime.now(timezone.utc)
    if received_at.tzinfo is None:
        received_at = received_at.replace(tzinfo=timezone.utc)

    try:
        body = _best_body(msg)
    except Exception:  # malformed MIME - fall back to raw payload text
        body = raw.decode("utf-8", errors="replace")
    body = clean_text(body, footer_patterns)
    msgid = str(msg.get("Message-ID", "")).strip() or None
    return NormalizedEmail(
        provider_message_id=provider_message_id,
        internet_message_id=msgid,
        folder=folder,
        from_address=(from_addr or "").lower(),
        from_name=from_name or None,
        to_header=str(msg.get("To", "")) or None,
        subject=str(msg.get("Subject", "") or ""),
        received_at=received_at,
        body_text=body,
        body_hash=hashlib.sha256(body.encode()).hexdigest(),
        raw_mime=raw if retain_raw else None,
    )


def to_display_names(to_header: str | None) -> list[str]:
    if not to_header:
        return []
    return [name for name, _addr in getaddresses([to_header]) if name]
