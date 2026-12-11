"""Local throw-away Postgres for tests (pip install pgserver). Docker users can point
MAILLEDGER_TEST_DATABASE_URL at any Postgres instead."""
from __future__ import annotations

import os
import tempfile

import psycopg


def server_uri() -> str:
    url = os.environ.get("MAILLEDGER_TEST_DATABASE_URL")
    if url:
        return url
    import pgserver  # noqa: PLC0415

    srv = pgserver.get_server(os.path.join(tempfile.gettempdir(), "mailledger_pg"), cleanup_mode=None)
    return srv.get_uri().replace("postgresql://", "postgresql+psycopg://", 1)


def fresh_database(name: str) -> str:
    base = server_uri()
    admin = base.replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        c.execute(f'CREATE DATABASE "{name}"')
    return base.rsplit("/", 1)[0] + f"/{name}"
