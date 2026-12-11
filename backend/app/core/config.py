"""Layered, validated configuration.

Precedence (later wins):
    config/defaults.yaml  ->  config/settings.yaml  ->  MAILLEDGER__SECTION__KEY env vars  ->  per-user overrides (DB)

Every component reads its knobs from here, so anything can be changed without code edits.
"""
from __future__ import annotations

import copy
import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

ENV_PREFIX = "MAILLEDGER__"


def _default_config_dir() -> Path:
    env = os.environ.get("MAILLEDGER_CONFIG_DIR")
    if env:
        return Path(env)
    # backend/app/core/config.py -> repo root /config
    return Path(__file__).resolve().parents[3] / "config"


class _Section(BaseModel):
    model_config = ConfigDict(extra="allow")


class AppCfg(_Section):
    name: str = "MailLedger"
    base_url: str = "http://localhost:8080"
    timezone: str = "Asia/Kolkata"
    currency: str = "INR"
    fiscal_year_start_month: int = Field(4, ge=1, le=12)
    cors_origins: list[str] = []


class DatabaseCfg(_Section):
    url: str
    pool_size: int = 5
    echo: bool = False


class SecurityCfg(_Section):
    fernet_keys: str = ""
    fernet_keys_file: str = ""
    jwt_secret: str = ""
    jwt_secret_file: str = ""
    jwt_ttl_hours: int = 72
    cookie_secure: bool = False
    allow_registration: bool = True
    login_rate_limit_per_minute: int = 10


class OAuthProviderCfg(_Section):
    enabled: bool = True
    client_id: str = ""
    client_secret: str = ""
    tenant: str = "common"
    scopes: list[str] = []


class ImapCfg(_Section):
    enabled: bool = True
    presets: dict[str, dict[str, Any]] = {}
    timeout_seconds: int = 60


class ProvidersCfg(_Section):
    gmail: OAuthProviderCfg
    outlook: OAuthProviderCfg
    imap: ImapCfg


class SyncCfg(_Section):
    interval_minutes: int = Field(30, ge=1)
    scheduler_tick_seconds: int = Field(60, ge=5)
    lookback_days: int = Field(30, ge=0)
    initial_backfill_days: int = Field(180, ge=1)
    include_trash: bool = True
    extra_folders: list[str] = []
    max_messages_per_run: int = 2000
    retry_backoff_minutes: list[int] = [5, 15, 60]
    sync_on_login: bool = True
    retain_raw_email: bool = False


class FiltersCfg(_Section):
    senders_file: str = "senders.yaml"
    subject_keywords: list[str] = []
    body_keywords: list[str] = []
    ignore_patterns: list[str] = []
    footer_cut_patterns: list[str] = []


class OwnershipCfg(_Section):
    enabled: bool = True
    when_no_name: Literal["accept", "review", "reject"] = "accept"
    fuzzy_threshold: float = 0.85
    common_tokens: list[str] = []
    generic_salutations: list[str] = []


class ParsingCfg(_Section):
    parsers_dir: str = "parsers"
    min_confidence: float = 0.6
    dedupe_window_minutes: int = 15
    date_dayfirst: bool = True


class HistoryCatCfg(_Section):
    enabled: bool = True
    lookback: int = 20
    min_agreement: float = 0.6


class EmbeddingCatCfg(_Section):
    enabled: bool = True
    model: str = "BAAI/bge-small-en-v1.5"
    min_similarity: float = 0.82
    k: int = 5


class LlmCatCfg(_Section):
    enabled: bool = True
    min_confidence: float = 0.7
    batch_size: int = 10


class CategorizationCfg(_Section):
    categories_file: str = "categories.yaml"
    history: HistoryCatCfg = HistoryCatCfg()
    embeddings: EmbeddingCatCfg = EmbeddingCatCfg()
    llm: LlmCatCfg = LlmCatCfg()


class LlmCfg(_Section):
    enabled: bool = True
    base_url: str = "http://ollama:11434/v1"
    api_key: str = "ollama"
    model: str = "qwen3:1.7b"
    temperature: float = 0.0
    timeout_seconds: int = 120
    max_tokens: int = 400
    disable_thinking: bool = True
    keep_alive: str = "-1"
    eval_models: list[str] = []


class StatementsCfg(_Section):
    enabled: bool = True
    formats_file: str = "statements.yaml"
    max_file_mb: int = Field(15, ge=1, le=100)
    max_pages: int = Field(150, ge=1)
    match_window_days: int = Field(3, ge=0, le=15)
    preview_ttl_hours: int = Field(24, ge=1)


class UiCfg(_Section):
    refresh_poll_seconds: int = 60
    sse_check_seconds: int = 3
    page_size: int = 50
    theme: Literal["system", "light", "dark"] = "system"


class HostingCfg(_Section):
    keep_model_loaded: bool = True


class Settings(BaseModel):
    model_config = ConfigDict(extra="allow")

    app: AppCfg
    database: DatabaseCfg
    security: SecurityCfg
    providers: ProvidersCfg
    sync: SyncCfg
    filters: FiltersCfg
    ownership: OwnershipCfg
    parsing: ParsingCfg
    categorization: CategorizationCfg
    llm: LlmCfg
    statements: StatementsCfg = StatementsCfg()
    ui: UiCfg
    hosting: HostingCfg = HostingCfg()

    config_dir: Path = Path(".")

    def path(self, relative: str) -> Path:
        """Resolve a config-relative file path."""
        p = Path(relative)
        return p if p.is_absolute() else self.config_dir / p


# Keys a user may override for themselves from the UI (dotted paths).
USER_OVERRIDABLE: set[str] = {
    "app.timezone",
    "app.currency",
    "app.fiscal_year_start_month",
    "sync.interval_minutes",
    "sync.lookback_days",
    "sync.initial_backfill_days",
    "sync.include_trash",
    "ownership.enabled",
    "ownership.when_no_name",
    "categorization.llm.enabled",
    "categorization.embeddings.enabled",
    "categorization.history.enabled",
    "statements.match_window_days",
    "ui.refresh_poll_seconds",
    "ui.page_size",
    "ui.theme",
}


def deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _coerce(value: str) -> Any:
    """Env values are strings; allow JSON/YAML scalars and lists (e.g. '[a, b]', 'true', '15')."""
    try:
        return yaml.safe_load(value)
    except yaml.YAMLError:
        return value


def env_overrides(environ: dict[str, str] | None = None) -> dict:
    environ = environ if environ is not None else dict(os.environ)
    tree: dict = {}
    for key, value in environ.items():
        if not key.startswith(ENV_PREFIX):
            continue
        parts = [p.lower() for p in key[len(ENV_PREFIX):].split("__") if p]
        node = tree
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        node[parts[-1]] = _coerce(value)
    return tree


def _read_yaml(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_settings(config_dir: Path | None = None, environ: dict[str, str] | None = None) -> Settings:
    config_dir = config_dir or _default_config_dir()
    data = _read_yaml(config_dir / "defaults.yaml")
    data = deep_merge(data, _read_yaml(config_dir / "settings.yaml"))
    data = deep_merge(data, env_overrides(environ))
    data["config_dir"] = config_dir
    return Settings.model_validate(data)


@lru_cache
def get_settings() -> Settings:
    return load_settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()


def _set_dotted(tree: dict, dotted: str, value: Any) -> None:
    node = tree
    parts = dotted.split(".")
    for p in parts[:-1]:
        node = node.setdefault(p, {})
    node[parts[-1]] = value


def flatten(tree: dict, prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in tree.items():
        key = f"{prefix}.{k}" if prefix else k
        if isinstance(v, dict):
            out.update(flatten(v, key))
        else:
            out[key] = v
    return out


def validate_user_overrides(overrides: dict) -> dict:
    """Keep only allowed keys; raise ValueError on unknown keys or invalid values."""
    flat = flatten(overrides)
    bad = [k for k in flat if k not in USER_OVERRIDABLE]
    if bad:
        raise ValueError(f"Not user-configurable: {', '.join(sorted(bad))}")
    tree: dict = {}
    for k, v in flat.items():
        _set_dotted(tree, k, v)
    # validate by merging onto global settings
    for_user(get_settings(), tree)
    return tree


def for_user(settings: Settings, overrides: dict | None) -> Settings:
    """Effective settings for one user (global settings + that user's overrides)."""
    if not overrides:
        return settings
    data = json.loads(settings.model_dump_json(exclude={"config_dir"}))
    merged = deep_merge(data, overrides)
    merged["config_dir"] = settings.config_dir
    return Settings.model_validate(merged)


def read_secret(inline: str, file_path: str) -> str:
    if inline:
        return inline
    if file_path and Path(file_path).exists():
        return Path(file_path).read_text(encoding="utf-8").strip()
    return ""
