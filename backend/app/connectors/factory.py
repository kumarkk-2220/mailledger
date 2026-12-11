from __future__ import annotations

from app.connectors.base import MailConnector
from app.connectors.gmail import GmailConnector
from app.connectors.graph import GraphConnector
from app.connectors.imap import ImapConnector
from app.connectors.oauth import TokenHolder
from app.core.config import Settings
from app.core.security import decrypt_json
from app.db.models import MailAccount
from app.parsing.filters import SenderDirectory


def build_connector(account: MailAccount, settings: Settings, senders: SenderDirectory | None = None) -> MailConnector:
    creds = decrypt_json(account.credentials_enc)
    senders = senders or SenderDirectory.load(settings.path(settings.filters.senders_file))
    common = {
        "include_trash": settings.sync.include_trash,
        "extra_folders": settings.sync.extra_folders,
        "sender_domains": [] if senders.allow_unknown else senders.domains,
        "sender_addresses": [] if senders.allow_unknown else senders.addresses,
    }
    if account.auth_type == "app_password":
        return ImapConnector(
            host=account.imap_host or "",
            port=account.imap_port or 993,
            username=creds["username"],
            password=creds["password"],
            timeout=settings.providers.imap.timeout_seconds,
            **common,
        )
    tokens = TokenHolder(settings, account.provider, creds)
    if account.provider == "gmail":
        return GmailConnector(tokens, **common)
    if account.provider == "outlook":
        return GraphConnector(tokens, **common)
    raise ValueError(f"Unsupported provider/auth combination: {account.provider}/{account.auth_type}")
