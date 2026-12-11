from __future__ import annotations

from email.message import EmailMessage
from email.utils import make_msgid


def build_mime(from_addr: str, subject: str, body: str, date: str, html: bool = False, to: str | None = None,
               msgid: str | None = None) -> bytes:
    msg = EmailMessage()
    msg["From"] = from_addr
    msg["To"] = to or "Prasanna Kumar <me@example.com>"
    msg["Subject"] = subject
    msg["Date"] = date
    msg["Message-ID"] = msgid or make_msgid(domain="test.local")
    if html:
        msg.set_content("Please view this email in an HTML capable client.")
        msg.add_alternative(body, subtype="html")
    else:
        msg.set_content(body)
    return bytes(msg)
