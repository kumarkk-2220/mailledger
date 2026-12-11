"""Gmail API connector (OAuth, gmail.readonly).

Cursor: {"history_id": "<id>"}. Incremental sync uses users.history.list; when the history id has expired
(~1 week+), it falls back to a date query. Trash is included via includeSpamTrash / history (ids are stable
across labels, so a deleted mail keeps its id).
"""
from __future__ import annotations

import base64
from datetime import datetime, timezone
from email.utils import parseaddr
from typing import Any

from app.connectors.base import MailConnector, MessageRef
from app.connectors.http import AuthedHttp, NotFound
from app.connectors.oauth import TokenHolder

API = "https://gmail.googleapis.com/gmail/v1/users/me"


class GmailConnector(MailConnector):
    def __init__(self, tokens: TokenHolder, **kw):
        super().__init__(**kw)
        self.tokens = tokens
        self.api = AuthedHttp(tokens, API)

    @property
    def updated_credentials(self):  # type: ignore[override]
        return self.tokens.creds if self.tokens.changed else None

    def account_email(self) -> str:
        return self.api.get("/profile")["emailAddress"]

    def _sender_query(self) -> str:
        parts = [*self.sender_domains, *self.sender_addresses]
        return f"from:({' OR '.join(parts)})" if parts else ""

    def list_new(self, cursor: dict[str, Any], since: datetime) -> tuple[list[MessageRef], dict[str, Any]]:
        history_id = (cursor or {}).get("history_id")
        if history_id:
            try:
                ids, latest = self._history(history_id)
                return [MessageRef(id=i) for i in ids], {"history_id": latest}
            except NotFound:
                pass  # history expired -> full date scan below
        latest = self.api.get("/profile")["historyId"]
        return self.list_since(since), {"history_id": latest}

    def _history(self, start: str) -> tuple[list[str], str]:
        ids: list[str] = []
        params: dict[str, Any] = {"startHistoryId": start, "historyTypes": "messageAdded", "maxResults": 500}
        latest = start
        while True:
            data = self.api.get("/history", params)
            latest = data.get("historyId", latest)
            for h in data.get("history", []):
                for added in h.get("messagesAdded", []):
                    labels = added["message"].get("labelIds", [])
                    if "TRASH" in labels and not self.include_trash:
                        continue
                    ids.append(added["message"]["id"])
            token = data.get("nextPageToken")
            if not token:
                break
            params["pageToken"] = token
        return list(dict.fromkeys(ids)), latest

    def list_since(self, since: datetime) -> list[MessageRef]:
        q = f"after:{int(since.timestamp())} {self._sender_query()}".strip()
        params: dict[str, Any] = {"q": q, "maxResults": 500, "includeSpamTrash": str(self.include_trash).lower()}
        refs: list[MessageRef] = []
        while True:
            data = self.api.get("/messages", params)
            refs += [MessageRef(id=m["id"]) for m in data.get("messages", [])]
            token = data.get("nextPageToken")
            if not token:
                break
            params["pageToken"] = token
        return refs

    def load_headers(self, refs: list[MessageRef]) -> list[MessageRef]:
        for r in refs:
            if r.has_headers:
                continue
            try:
                m = self.api.get(
                    f"/messages/{r.id}",
                    {"format": "metadata", "metadataHeaders": ["From", "Subject", "Message-ID"]},
                )
            except NotFound:  # permanently deleted in the meantime
                r.from_address = ""
                continue
            headers = {h["name"].lower(): h["value"] for h in m.get("payload", {}).get("headers", [])}
            r.from_address = parseaddr(headers.get("from", ""))[1].lower()
            r.subject = headers.get("subject", "")
            r.internet_message_id = headers.get("message-id")
            r.received_at = datetime.fromtimestamp(int(m.get("internalDate", 0)) / 1000, tz=timezone.utc)
            labels = m.get("labelIds", [])
            r.folder = "TRASH" if "TRASH" in labels else ("SPAM" if "SPAM" in labels else "INBOX")
        return refs

    def fetch_raw(self, ref: MessageRef) -> bytes:
        data = self.api.get(f"/messages/{ref.id}", {"format": "raw"})
        return base64.urlsafe_b64decode(data["raw"] + "=" * (-len(data["raw"]) % 4))

    def close(self) -> None:
        self.api.close()
