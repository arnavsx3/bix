"""Test fixtures. Tests run against a real PostgreSQL server.

Start one with `docker compose up -d db` in app/. Override the connection with
BIX_TEST_DB_HOST, BIX_TEST_DB_PORT, BIX_TEST_DB_USER and BIX_TEST_DB_PASSWORD.
The user must be a superuser, because the tests create a read-only role.
"""

import os
from collections.abc import Iterator
from dataclasses import replace

import psycopg
import pytest
from fastapi.testclient import TestClient

from bix_app.config import Settings
from bix_app.main import create_app

READ_ONLY_USER = "bix_ro"
READ_ONLY_PASSWORD = "bix_ro"


@pytest.fixture(scope="session")
def settings() -> Settings:
    env = os.environ
    return Settings(
        db_host=env.get("BIX_TEST_DB_HOST", "localhost"),
        db_port=int(env.get("BIX_TEST_DB_PORT", "55432")),
        db_name=env.get("BIX_TEST_DB_NAME", "bix"),
        db_user=env.get("BIX_TEST_DB_USER", "bix"),
        db_password=env.get("BIX_TEST_DB_PASSWORD", "bix"),
        db_sslmode="disable",
        region="test-region-1",
        instance_id="i-test",
        db_timeout=1.0,
    )


@pytest.fixture(scope="session")
def admin(settings: Settings) -> Iterator[psycopg.Connection]:
    kwargs = settings.conninfo_kwargs()
    kwargs["connect_timeout"] = 5
    try:
        conn = psycopg.connect(**kwargs, autocommit=True)
    except psycopg.OperationalError as exc:
        pytest.exit(f"PostgreSQL is not reachable for tests: {exc}", returncode=2)
    yield conn
    conn.close()


@pytest.fixture
def client(settings: Settings, admin: psycopg.Connection) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as c:
        admin.execute("TRUNCATE bookings RESTART IDENTITY")
        yield c


@pytest.fixture
def read_only_client(
    settings: Settings, admin: psycopg.Connection, client: TestClient
) -> Iterator[TestClient]:
    """An app whose database user cannot write, like a replica.

    Depends on `client` so the schema exists before the role is granted access.
    """
    exists = admin.execute(
        "SELECT 1 FROM pg_roles WHERE rolname = %s", (READ_ONLY_USER,)
    ).fetchone()
    if not exists:
        admin.execute(
            f"CREATE ROLE {READ_ONLY_USER} LOGIN PASSWORD '{READ_ONLY_PASSWORD}'"
        )
    admin.execute(f"ALTER ROLE {READ_ONLY_USER} SET default_transaction_read_only = on")
    admin.execute(f"GRANT SELECT, INSERT ON bookings TO {READ_ONLY_USER}")
    admin.execute(f"GRANT USAGE ON SEQUENCE bookings_id_seq TO {READ_ONLY_USER}")
    ro = replace(settings, db_user=READ_ONLY_USER, db_password=READ_ONLY_PASSWORD)
    with TestClient(create_app(ro)) as c:
        yield c


@pytest.fixture
def down_client(settings: Settings) -> Iterator[TestClient]:
    """An app whose database is unreachable."""
    dead = replace(settings, db_host="127.0.0.1", db_port=1)
    with TestClient(create_app(dead)) as c:
        yield c
