"""In-memory mailbox implementing the MailConnector contract (incl. Trash and cursors)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from email import message_from_bytes, policy
from email.utils import parseaddr, parsedate_to_datetime

from app.connectors.base import MailConnector, MessageRef


@dataclass
class _Msg:
    seq: int
    id: str
    folder: str
    raw: bytes


class FakeMailbox(MailConnector):
    def __init__(self):
        super().__init__()
        self.messages: list[_Msg] = []
        self.fetches = 0

    def add(self, raw: bytes, folder: str = "INBOX", msg_id: str | None = None) -> str:
        seq = len(self.messages) + 1
        mid = msg_id or f"{folder}|{seq}"
        self.messages.append(_Msg(seq, mid, folder, raw))
        return mid

    def move_to_trash(self, msg_id: str) -> str:
        """IMAP-like: the moved message gets a new id in the Trash folder."""
        m = next(x for x in self.messages if x.id == msg_id)
        self.messages.remove(m)
        return self.add(m.raw, folder="Trash")

    # -- connector contract
    def account_email(self) -> str:
        return "me@example.com"

    def _visible(self):
        return [m for m in self.messages if self.include_trash or m.folder != "Trash"]

    def list_new(self, cursor, since):
        last = int((cursor or {}).get("last_seq", 0))
        new = [m for m in self._visible() if m.seq > last]
        if not last:
            new = [m for m in new if self._date(m.raw) >= since]
        top = max([last, *[m.seq for m in self.messages]])
        return [MessageRef(id=m.id, folder=m.folder) for m in new], {"last_seq": top}

    def list_since(self, since: datetime):
        return [MessageRef(id=m.id, folder=m.folder) for m in self._visible() if self._date(m.raw) >= since]

    def load_headers(self, refs):
        by_id = {m.id: m for m in self.messages}
        for r in refs:
            hdr = message_from_bytes(by_id[r.id].raw, policy=policy.default)
            r.from_address = parseaddr(str(hdr["From"]))[1].lower()
            r.subject = str(hdr["Subject"])
            r.received_at = parsedate_to_datetime(str(hdr["Date"]))
            r.internet_message_id = str(hdr["Message-ID"])
        return refs

    def fetch_raw(self, ref):
        self.fetches += 1
        return next(m.raw for m in self.messages if m.id == ref.id)

    @staticmethod
    def _date(raw: bytes) -> datetime:
        return parsedate_to_datetime(str(message_from_bytes(raw, policy=policy.default)["Date"]))
