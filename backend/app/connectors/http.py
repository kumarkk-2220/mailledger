from __future__ import annotations

import time
from typing import Any

import httpx

from app.connectors.base import AuthError, ConnectorError
from app.connectors.oauth import TokenHolder


class AuthedHttp:
    """httpx wrapper: bearer auth, one forced token refresh on 401, backoff on 429/5xx."""

    def __init__(self, tokens: TokenHolder, base: str, extra_headers: dict[str, str] | None = None, retries: int = 4):
        self.tokens, self.base, self.retries = tokens, base.rstrip("/"), retries
        self.extra_headers = extra_headers or {}
        self.http = httpx.Client(timeout=60)

    def get(self, path_or_url: str, params: dict[str, Any] | None = None, raw: bool = False) -> Any:
        url = path_or_url if path_or_url.startswith("http") else f"{self.base}{path_or_url}"
        forced = False
        for attempt in range(self.retries + 1):
            headers = {"Authorization": f"Bearer {self.tokens.token()}", **self.extra_headers}
            try:
                r = self.http.get(url, params=params, headers=headers)
            except httpx.HTTPError as exc:
                if attempt == self.retries:
                    raise ConnectorError(f"GET {url} failed: {exc}") from exc
                time.sleep(2**attempt)
                continue
            if r.status_code == 401 and not forced:
                forced = True
                self.tokens.token(force=True)
                continue
            if r.status_code in (401, 403):
                raise AuthError(f"Access denied ({r.status_code}) for {url}: {r.text[:200]}")
            if r.status_code == 429 or r.status_code >= 500:
                if attempt == self.retries:
                    raise ConnectorError(f"GET {url} failed ({r.status_code})")
                time.sleep(float(r.headers.get("Retry-After", 2**attempt)))
                continue
            if r.status_code == 404:
                raise NotFound(url)
            if r.status_code >= 400:
                raise ConnectorError(f"GET {url} failed ({r.status_code}): {r.text[:300]}")
            return r.content if raw else r.json()
        raise ConnectorError(f"GET {url} failed after retries")

    def close(self) -> None:
        self.http.close()


class NotFound(ConnectorError):
    pass
