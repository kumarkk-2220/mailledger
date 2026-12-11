"""Microsoft Graph connector for Outlook.com / Hotmail / Microsoft 365 (OAuth, Mail.Read).

Cursor: {"delta": {"inbox": "<deltaLink>", "deleteditems": "<deltaLink>"}}
Uses immutable ids so a message keeps its id when moved to Deleted Items.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from dateutil import parser as dateparser

from app.connectors.base import MailConnector, MessageRef
from app.connectors.http import AuthedHttp, NotFound
from app.connectors.oauth import TokenHolder

API = "https://graph.microsoft.com/v1.0"
_SELECT = "id,subject,from,receivedDateTime,internetMessageId"


class GraphConnector(MailConnector):
    def __init__(self, tokens: TokenHolder, **kw):
        super().__init__(**kw)
        self.tokens = tokens
        self.api = AuthedHttp(
            tokens, API, {"Prefer": 'IdType="ImmutableId", odata.maxpagesize=100'}
        )

    @property
    def updated_credentials(self):  # type: ignore[override]
        return self.tokens.creds if self.tokens.changed else None

    def account_email(self) -> str:
        me = self.api.get("/me", {"$select": "mail,userPrincipalName"})
        return me.get("mail") or me["userPrincipalName"]

    def folders(self) -> list[str]:
        out = ["inbox"]
        if self.include_trash:
            out.append("deleteditems")
        return out + [f for f in self.extra_folders if f not in out]

    @staticmethod
    def _ref(m: dict[str, Any], folder: str) -> MessageRef:
        sender = ((m.get("from") or {}).get("emailAddress") or {}).get("address", "")
        received = m.get("receivedDateTime")
        return MessageRef(
            id=m["id"],
            folder=folder,
            from_address=sender.lower(),
            subject=m.get("subject") or "",
            received_at=dateparser.isoparse(received) if received else None,
            internet_message_id=m.get("internetMessageId"),
        )

    def _iso(self, since: datetime) -> str:
        return since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def list_new(self, cursor: dict[str, Any], since: datetime) -> tuple[list[MessageRef], dict[str, Any]]:
        links: dict[str, str] = dict((cursor or {}).get("delta", {}))
        refs: list[MessageRef] = []
        for folder in self.folders():
            url = links.get(folder)
            params = None
            if not url:
                url = f"/me/mailFolders/{folder}/messages/delta"
                params = {"$select": _SELECT, "$filter": f"receivedDateTime ge {self._iso(since)}"}
            try:
                folder_refs, links[folder] = self._drain_delta(url, params, folder)
            except NotFound:
                continue  # folder missing (e.g. extra folder name typo)
            refs += folder_refs
        return refs, {"delta": links}

    def _drain_delta(self, url: str, params: dict | None, folder: str) -> tuple[list[MessageRef], str]:
        refs: list[MessageRef] = []
        while True:
            data = self.api.get(url, params)
            params = None
            for m in data.get("value", []):
                if "@removed" in m:
                    continue
                refs.append(self._ref(m, folder))
            if "@odata.nextLink" in data:
                url = data["@odata.nextLink"]
                continue
            return refs, data["@odata.deltaLink"]

    def list_since(self, since: datetime) -> list[MessageRef]:
        refs: list[MessageRef] = []
        for folder in self.folders():
            url = f"/me/mailFolders/{folder}/messages"
            params: dict[str, Any] | None = {
                "$select": _SELECT,
                "$filter": f"receivedDateTime ge {self._iso(since)}",
                "$top": 100,
            }
            try:
                while url:
                    data = self.api.get(url, params)
                    params = None
                    refs += [self._ref(m, folder) for m in data.get("value", [])]
                    url = data.get("@odata.nextLink")
            except NotFound:
                continue
        return refs

    def load_headers(self, refs: list[MessageRef]) -> list[MessageRef]:
        return refs  # Graph listings already include headers

    def fetch_raw(self, ref: MessageRef) -> bytes:
        return self.api.get(f"/me/messages/{ref.id}/$value", raw=True)

    def close(self) -> None:
        self.api.close()
