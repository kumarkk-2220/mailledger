"""IMAP connector (Yahoo, AOL, Zoho, iCloud, Gmail-with-app-password, any IMAP server).

Read-only: folders are selected with readonly=True and bodies fetched with BODY.PEEK, so nothing is marked read.
Cursor: {"folders": {"INBOX": {"uidvalidity": 123, "last_uid": 456}, "Trash": {...}}}
Message id: "<folder>|<uidvalidity>|<uid>" (a mail moved to Trash gets a new id; the sync de-duplicates on
the RFC Message-ID header).
"""
from __future__ import annotations

import logging
from datetime import datetime
from email import message_from_bytes, policy
from email.utils import parseaddr, parsedate_to_datetime
from typing import Any

from imapclient import IMAPClient
from imapclient.exceptions import IMAPClientError, LoginError

from app.connectors.base import AuthError, ConnectorError, MailConnector, MessageRef

log = logging.getLogger(__name__)

_HEADER_ITEM = b"BODY[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID)]"
_CHUNK = 200


class ImapConnector(MailConnector):
    def __init__(self, host: str, port: int, username: str, password: str, timeout: int = 60, **kw):
        super().__init__(**kw)
        self.host, self.port, self.username, self.password, self.timeout = host, port, username, password, timeout
        self._client: IMAPClient | None = None
        self._selected: str | None = None

    # ------------------------------------------------------------ connection
    @property
    def client(self) -> IMAPClient:
        if self._client is None:
            try:
                c = IMAPClient(self.host, port=self.port, ssl=True, timeout=self.timeout)
                c.login(self.username, self.password)
            except LoginError as exc:
                raise AuthError(f"IMAP login failed for {self.username}: {exc}") from exc
            except (IMAPClientError, OSError) as exc:
                raise ConnectorError(f"IMAP connection to {self.host}:{self.port} failed: {exc}") from exc
            self._client = c
        return self._client

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.logout()
            except Exception:  # noqa: BLE001
                pass
            self._client = None

    def account_email(self) -> str:
        _ = self.client
        return self.username

    # ------------------------------------------------------------ folders
    def folders(self) -> list[str]:
        result = ["INBOX"]
        listing = self.client.list_folders()
        if self.include_trash:
            trash = next((name for flags, _d, name in listing if b"\\Trash" in flags), None)
            if trash is None:  # servers without SPECIAL-USE
                names = {name.lower(): name for _f, _d, name in listing}
                for guess in ("trash", "[gmail]/trash", "deleted items", "deleted messages", "bin", "[gmail]/bin"):
                    if guess in names:
                        trash = names[guess]
                        break
            if trash:
                result.append(trash)
        existing = {name for _f, _d, name in listing}
        result += [f for f in self.extra_folders if f in existing and f not in result]
        return result

    def _select(self, folder: str) -> int:
        info = self.client.select_folder(folder, readonly=True)
        self._selected = folder
        return int(info[b"UIDVALIDITY"])

    # ------------------------------------------------------------ listing
    def list_new(self, cursor: dict[str, Any], since: datetime) -> tuple[list[MessageRef], dict[str, Any]]:
        state: dict[str, Any] = {"folders": dict((cursor or {}).get("folders", {}))}
        refs: list[MessageRef] = []
        for folder in self.folders():
            uidvalidity = self._select(folder)
            prev = state["folders"].get(folder)
            last = int(prev.get("last_uid", 0)) if prev and prev.get("uidvalidity") == uidvalidity else 0
            if last:
                uids = [u for u in self.client.search(["UID", f"{last + 1}:*"]) if u > last]
            else:
                if prev:
                    log.warning("UIDVALIDITY changed for %s/%s - rescanning by date", self.username, folder)
                uids = self.client.search(["SINCE", since.date()])
            refs += self._headers_for(folder, uidvalidity, uids)
            state["folders"][folder] = {"uidvalidity": uidvalidity, "last_uid": max([last, *uids])}
        return refs, state

    def list_since(self, since: datetime) -> list[MessageRef]:
        refs: list[MessageRef] = []
        for folder in self.folders():
            uidvalidity = self._select(folder)
            uids = self.client.search(["SINCE", since.date()])
            refs += [MessageRef(id=f"{folder}|{uidvalidity}|{u}", folder=folder) for u in uids]
        return refs

    def load_headers(self, refs: list[MessageRef]) -> list[MessageRef]:
        by_folder: dict[str, list[MessageRef]] = {}
        for r in refs:
            if not r.has_headers:
                by_folder.setdefault(r.folder or "INBOX", []).append(r)
        for folder, items in by_folder.items():
            uidvalidity = self._select(folder)
            wanted = {int(r.id.rsplit("|", 1)[1]): r for r in items if r.id.split("|")[1] == str(uidvalidity)}
            for loaded in self._headers_for(folder, uidvalidity, list(wanted)):
                target = wanted[int(loaded.id.rsplit("|", 1)[1])]
                target.from_address, target.subject = loaded.from_address, loaded.subject
                target.received_at, target.internet_message_id = loaded.received_at, loaded.internet_message_id
        return refs

    def _headers_for(self, folder: str, uidvalidity: int, uids: list[int]) -> list[MessageRef]:
        out: list[MessageRef] = []
        for i in range(0, len(uids), _CHUNK):
            chunk = uids[i : i + _CHUNK]
            data = self.client.fetch(chunk, ["BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID)]", "INTERNALDATE"])
            for uid, item in data.items():
                hdr = message_from_bytes(item.get(_HEADER_ITEM, b""), policy=policy.default)
                received = item.get(b"INTERNALDATE")
                if hdr.get("Date"):
                    try:
                        received = parsedate_to_datetime(str(hdr["Date"]))
                    except (TypeError, ValueError):
                        pass
                out.append(
                    MessageRef(
                        id=f"{folder}|{uidvalidity}|{uid}",
                        folder=folder,
                        from_address=parseaddr(str(hdr.get("From", "")))[1].lower(),
                        subject=str(hdr.get("Subject", "") or ""),
                        received_at=received,
                        internet_message_id=str(hdr.get("Message-ID", "")).strip() or None,
                    )
                )
        return out

    def fetch_raw(self, ref: MessageRef) -> bytes:
        folder, uidvalidity, uid = ref.id.rsplit("|", 2)
        if self._selected != folder and self._select(folder) != int(uidvalidity):
            raise ConnectorError(f"UIDVALIDITY changed for {folder}; message {uid} no longer addressable")
        data = self.client.fetch([int(uid)], ["BODY.PEEK[]"])
        item = data.get(int(uid))
        if not item:
            raise ConnectorError(f"Message {ref.id} not found")
        return item[b"BODY[]"]
