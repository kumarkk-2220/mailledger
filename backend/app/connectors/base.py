from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Any


class ConnectorError(RuntimeError):
    pass


class AuthError(ConnectorError):
    """Credentials revoked/expired - user must reconnect the mailbox."""


@dataclass
class MessageRef:
    id: str  # provider message id, unique within the mailbox
    folder: str | None = None
    from_address: str | None = None  # None until headers are loaded
    subject: str | None = None
    received_at: datetime | None = None
    internet_message_id: str | None = None

    @property
    def has_headers(self) -> bool:
        return self.from_address is not None


class MailConnector(ABC):
    """Read-only mailbox access. Implementations must never modify mail (no \\Seen flags, no moves)."""

    #: set by implementations when OAuth tokens were refreshed; orchestrator re-encrypts and stores them
    updated_credentials: dict[str, Any] | None = None

    def __init__(self, include_trash: bool = True, extra_folders: list[str] | None = None,
                 sender_domains: list[str] | None = None, sender_addresses: list[str] | None = None):
        self.include_trash = include_trash
        self.extra_folders = extra_folders or []
        self.sender_domains = sender_domains or []
        self.sender_addresses = sender_addresses or []

    @abstractmethod
    def account_email(self) -> str:
        """Verify credentials and return the mailbox address."""

    @abstractmethod
    def list_new(self, cursor: dict[str, Any], since: datetime) -> tuple[list[MessageRef], dict[str, Any]]:
        """Messages added after `cursor` (or since `since` when there is no cursor). Returns (refs, new_cursor)."""

    @abstractmethod
    def list_since(self, since: datetime) -> list[MessageRef]:
        """All messages received since `since` (look-back reconciliation). May be id-only refs."""

    @abstractmethod
    def load_headers(self, refs: list[MessageRef]) -> list[MessageRef]:
        """Fill From/Subject/Date/Message-ID for refs lacking them."""

    @abstractmethod
    def fetch_raw(self, ref: MessageRef) -> bytes:
        """Full RFC822 message bytes."""

    def close(self) -> None:  # noqa: B027 - optional hook
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
