"""The heartbeat keeps replica lag meaningful when nobody books (ADR 0021)."""

import time
from dataclasses import replace

import psycopg
from conftest import READ_ONLY_PASSWORD, READ_ONLY_USER
from fastapi.testclient import TestClient

from bix_app.config import Settings
from bix_app.db import Database
from bix_app.main import create_app


def beat_at(admin: psycopg.Connection, instance_id: str):
    row = admin.execute(
        "SELECT beat_at FROM heartbeat WHERE instance_id = %s", (instance_id,)
    ).fetchone()
    return row[0] if row else None


def open_db(settings: Settings) -> Database:
    db = Database(settings)
    db.open()
    return db


def test_beat_writes_and_updates_one_row(settings, admin, client):
    db = open_db(replace(settings, instance_id="i-beat"))
    try:
        assert db.beat() is True
        first = beat_at(admin, "i-beat")
        assert db.beat() is True
        assert beat_at(admin, "i-beat") >= first
        count = admin.execute(
            "SELECT count(*) FROM heartbeat WHERE instance_id = 'i-beat'"
        ).fetchone()[0]
        assert count == 1
    finally:
        db.close()


def test_beat_skipped_when_read_only(settings, read_only_client):
    ro = replace(settings, db_user=READ_ONLY_USER, db_password=READ_ONLY_PASSWORD)
    db = open_db(ro)
    try:
        assert db.beat() is False
    finally:
        db.close()


def test_beat_skipped_when_down(settings):
    db = open_db(replace(settings, db_host="127.0.0.1", db_port=1))
    try:
        assert db.beat() is False
    finally:
        db.close()


def test_app_beats_in_the_background(settings, admin, client):
    fast = replace(settings, instance_id="i-background", heartbeat_interval=0.2)
    with TestClient(create_app(fast)):
        deadline = time.monotonic() + 5
        while beat_at(admin, "i-background") is None and time.monotonic() < deadline:
            time.sleep(0.1)
    assert beat_at(admin, "i-background") is not None
