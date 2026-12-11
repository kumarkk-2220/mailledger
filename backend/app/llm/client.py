"""Minimal OpenAI-compatible chat client (Ollama, llama.cpp server, LocalAI, vLLM...).

Uses structured JSON output when the server supports it and always validates the reply.
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

import httpx

from app.core.config import LlmCfg

log = logging.getLogger(__name__)

_THINK = re.compile(r"<think>.*?</think>", re.S)


class LlmError(RuntimeError):
    pass


class LlmUnavailable(LlmError):
    """Server unreachable / timed out - retry later, do not mark items as failed."""


class LlmClient:
    def __init__(self, cfg: LlmCfg, model: str | None = None):
        self.cfg = cfg
        self.model = model or cfg.model
        self._http = httpx.Client(timeout=cfg.timeout_seconds)

    def chat_json(self, system: str, user: str, schema: dict[str, Any] | None = None) -> tuple[dict[str, Any], float]:
        """Return (parsed JSON object, latency seconds)."""
        if self.cfg.disable_thinking and "qwen3" in self.model.lower():
            user = user + "\n/no_think"
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": self.cfg.temperature,
            "max_tokens": self.cfg.max_tokens,
        }
        if schema:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "result", "schema": schema}}
        else:
            body["response_format"] = {"type": "json_object"}
        start = time.perf_counter()
        try:
            r = self._http.post(
                self.cfg.base_url.rstrip("/") + "/chat/completions",
                json=body,
                headers={"Authorization": f"Bearer {self.cfg.api_key}"},
            )
            r.raise_for_status()
        except (httpx.TransportError, httpx.TimeoutException) as exc:
            raise LlmUnavailable(f"LLM server unavailable: {exc}") from exc
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code >= 500 or exc.response.status_code == 404:  # 404: model not pulled yet
                raise LlmUnavailable(f"LLM server error {exc.response.status_code}: {exc.response.text[:200]}") from exc
            raise LlmError(f"LLM request failed: {exc}") from exc
        latency = time.perf_counter() - start
        content = r.json()["choices"][0]["message"]["content"] or ""
        return parse_json_reply(content), latency

    def warmup(self) -> None:
        """Load the model into RAM and pin it there (Ollama keep_alive). Best effort."""
        root = self.cfg.base_url.rstrip("/").removesuffix("/v1")
        try:
            self._http.post(
                f"{root}/api/generate",
                json={"model": self.model, "prompt": "", "keep_alive": _keep_alive(self.cfg.keep_alive)},
                timeout=300,
            )
            log.info("LLM %s warmed up (keep_alive=%s)", self.model, self.cfg.keep_alive)
        except httpx.HTTPError as exc:
            log.warning("LLM warmup failed (is Ollama running / model pulled?): %s", exc)

    def close(self) -> None:
        self._http.close()


def _keep_alive(value: str) -> Any:
    try:
        return int(value)
    except ValueError:
        return value


def parse_json_reply(content: str) -> dict[str, Any]:
    content = _THINK.sub("", content).strip()
    content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content)
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", content, re.S)
        if not m:
            raise LlmError(f"LLM did not return JSON: {content[:200]}") from None
        try:
            data = json.loads(m.group(0))
        except json.JSONDecodeError as exc:
            raise LlmError(f"LLM returned invalid JSON: {content[:200]}") from exc
    if not isinstance(data, dict):
        raise LlmError("LLM JSON reply is not an object")
    return data
