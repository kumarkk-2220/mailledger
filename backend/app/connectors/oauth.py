"""OAuth 2.0 authorization-code flows for Google (Gmail API) and Microsoft (Graph). Read-only scopes."""
from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlencode

import httpx

from app.connectors.base import AuthError, ConnectorError
from app.core.config import Settings

GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"


def _ms_base(tenant: str) -> str:
    return f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0"


def redirect_uri(settings: Settings, provider: str) -> str:
    return f"{settings.app.base_url.rstrip('/')}/api/oauth/{provider}/callback"


def authorization_url(settings: Settings, provider: str, state: str) -> str:
    if provider == "gmail":
        cfg = settings.providers.gmail
        params = {
            "client_id": cfg.client_id,
            "redirect_uri": redirect_uri(settings, provider),
            "response_type": "code",
            "scope": " ".join(cfg.scopes),
            "access_type": "offline",
            "prompt": "consent",  # always return a refresh token
            "include_granted_scopes": "true",
            "state": state,
        }
        return f"{GOOGLE_AUTH}?{urlencode(params)}"
    if provider == "outlook":
        cfg = settings.providers.outlook
        params = {
            "client_id": cfg.client_id,
            "redirect_uri": redirect_uri(settings, provider),
            "response_type": "code",
            "response_mode": "query",
            "scope": " ".join(cfg.scopes),
            "state": state,
            "prompt": "select_account",
        }
        return f"{_ms_base(cfg.tenant)}/authorize?{urlencode(params)}"
    raise ValueError(f"Unknown OAuth provider {provider}")


def _token_request(url: str, data: dict[str, str]) -> dict[str, Any]:
    try:
        r = httpx.post(url, data=data, timeout=30)
    except httpx.HTTPError as exc:
        raise ConnectorError(f"Token endpoint unreachable: {exc}") from exc
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code >= 400:
        if body.get("error") in ("invalid_grant", "unauthorized_client", "invalid_client", "interaction_required"):
            raise AuthError(f"OAuth token rejected: {body.get('error_description') or body.get('error')}")
        raise ConnectorError(f"Token request failed ({r.status_code}): {body or r.text[:200]}")
    return body


def _with_expiry(tok: dict[str, Any], previous_refresh: str | None = None) -> dict[str, Any]:
    return {
        "access_token": tok["access_token"],
        "refresh_token": tok.get("refresh_token") or previous_refresh,
        "expires_at": int(time.time()) + int(tok.get("expires_in", 3600)) - 60,
    }


def exchange_code(settings: Settings, provider: str, code: str) -> dict[str, Any]:
    if provider == "gmail":
        cfg = settings.providers.gmail
        tok = _token_request(GOOGLE_TOKEN, {
            "code": code, "client_id": cfg.client_id, "client_secret": cfg.client_secret,
            "redirect_uri": redirect_uri(settings, provider), "grant_type": "authorization_code",
        })
    else:
        cfg = settings.providers.outlook
        tok = _token_request(f"{_ms_base(cfg.tenant)}/token", {
            "code": code, "client_id": cfg.client_id, "client_secret": cfg.client_secret,
            "redirect_uri": redirect_uri(settings, provider), "grant_type": "authorization_code",
            "scope": " ".join(cfg.scopes),
        })
    if not tok.get("refresh_token"):
        raise AuthError("Provider did not return a refresh token - remove the app's access in your account and retry.")
    return _with_expiry(tok)


def refresh(settings: Settings, provider: str, creds: dict[str, Any]) -> dict[str, Any]:
    if provider == "gmail":
        cfg = settings.providers.gmail
        tok = _token_request(GOOGLE_TOKEN, {
            "refresh_token": creds["refresh_token"], "client_id": cfg.client_id,
            "client_secret": cfg.client_secret, "grant_type": "refresh_token",
        })
    else:
        cfg = settings.providers.outlook
        tok = _token_request(f"{_ms_base(cfg.tenant)}/token", {
            "refresh_token": creds["refresh_token"], "client_id": cfg.client_id,
            "client_secret": cfg.client_secret, "grant_type": "refresh_token", "scope": " ".join(cfg.scopes),
        })
    return _with_expiry(tok, creds.get("refresh_token"))


class TokenHolder:
    """Keeps a valid access token, refreshing on expiry; exposes refreshed creds for persistence."""

    def __init__(self, settings: Settings, provider: str, creds: dict[str, Any]):
        self.settings, self.provider, self.creds = settings, provider, dict(creds)
        self.changed = False

    def token(self, force: bool = False) -> str:
        if force or not self.creds.get("access_token") or time.time() >= self.creds.get("expires_at", 0):
            self.creds = refresh(self.settings, self.provider, self.creds)
            self.changed = True
        return self.creds["access_token"]
