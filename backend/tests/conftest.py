from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

BACKEND = Path(__file__).resolve().parents[1]


def _configure_env() -> None:
    from tests.pg import fresh_database

    os.environ["MAILLEDGER__DATABASE__URL"] = fresh_database("mailledger_test")
    os.environ["MAILLEDGER__SECURITY__FERNET_KEYS"] = Fernet.generate_key().decode()
    os.environ["MAILLEDGER__SECURITY__JWT_SECRET"] = "test-secret-" + "x" * 32
    os.environ["MAILLEDGER__APP__TIMEZONE"] = "UTC"  # pgserver build ships without tz names
    os.environ["MAILLEDGER__CATEGORIZATION__EMBEDDINGS__ENABLED"] = "false"  # avoid model download in CI
    os.environ["MAILLEDGER__LLM__ENABLED"] = "false"
    os.environ["MAILLEDGER__APP__CORS_ORIGINS"] = "[]"


@pytest.fixture(scope="session")
def db_url():
    if "MAILLEDGER__DATABASE__URL" not in os.environ or "mailledger_test" not in os.environ["MAILLEDGER__DATABASE__URL"]:
        _configure_env()
    from app.core.config import reset_settings_cache
    from app.db.session import reset_engine_cache

    reset_settings_cache()
    reset_engine_cache()
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, check=True, env=os.environ.copy())
    return os.environ["MAILLEDGER__DATABASE__URL"]


@pytest.fixture()
def session(db_url):
    from sqlalchemy import text

    from app.db.session import SessionLocal, get_engine

    with get_engine().begin() as c:
        c.execute(text("TRUNCATE users, job_runs RESTART IDENTITY CASCADE"))
    s = SessionLocal()
    yield s
    s.close()


@pytest.fixture()
def settings(db_url):
    from app.core.config import get_settings

    return get_settings()


@pytest.fixture()
def user(session, settings):
    from app.categorization.pipeline import seed_user_categories
    from app.core.security import hash_password
    from app.db.models import User

    u = User(email="me@example.com", password_hash=hash_password("correct horse battery"),
             full_name="Kambaloori Prasanna Kumar", name_aliases=["Prasanna"], settings={})
    session.add(u)
    session.flush()
    seed_user_categories(session, u, settings)
    session.commit()
    return u
