"""The database (spec: *Storage*, and the startup seam under *Tests*)."""

import sqlite3

import fakeredis
import pytest
from fastapi.testclient import TestClient

from src.api.app import create_app
from src.config import load_config
from src.errors import SchemaVersionError
from src.storage.sqlite import connect
from tests.helpers import write_config

TABLES = {"accounts", "tokens", "groups", "group_members", "polls", "questions", "sessions",
          "session_members", "session_questions", "responses"}


def start_app(data_dir):
    config = load_config(write_config(data_dir / "config.toml"))
    return create_app(config, data_dir, fakeredis.FakeAsyncRedis())


def test_startup_creates_the_schema_in_a_new_file(client, data_dir):
    db = sqlite3.connect(data_dir / "pollan.db")
    names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert TABLES <= names
    assert db.execute("PRAGMA user_version").fetchone()[0] == 1
    db.close()


def test_connections_use_the_storage_settings(client, data_dir):
    db = connect(data_dir / "pollan.db")
    assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert db.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    assert db.execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
    assert db.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    db.close()


def test_startup_keeps_an_existing_database(make_client, data_dir):
    make_client()
    db = sqlite3.connect(data_dir / "pollan.db")
    db.execute("INSERT INTO accounts (email, password_hash, first_name, last_name, role) "
               "VALUES ('kept@example.test', 'x', 'K', 'Ept', 'participant')")
    db.commit()
    db.close()
    make_client()
    db = sqlite3.connect(data_dir / "pollan.db")
    assert db.execute("SELECT count(*) FROM accounts WHERE email = 'kept@example.test'").fetchone()[0] == 1
    db.close()


def test_startup_refuses_a_different_schema_version(make_client, data_dir):
    make_client()
    db = sqlite3.connect(data_dir / "pollan.db")
    db.execute("PRAGMA user_version = 99")
    db.commit()
    db.close()
    with pytest.raises(SchemaVersionError) as e:
        with TestClient(start_app(data_dir)):
            pass
    assert "reset" in str(e.value)


def test_only_one_session_can_be_running(client, data_dir):
    """Rule 1, held by the schema as well as by the code."""
    db = connect(data_dir / "pollan.db")
    db.execute("INSERT INTO accounts VALUES ('h@example.test', 'x', 'H', 'Ost', 'host')")
    db.execute("INSERT INTO polls (title, created_at, creator) VALUES ('P', '2026-01-01T00:00:00.000Z', 'h@example.test')")
    row = ("INSERT INTO sessions (poll_id, status, start_time, participation_mode, participation_min_fraction) "
           "VALUES (1, 'running', '2026-01-01T00:00:00.000Z', 'any', 0.5)")
    db.execute(row)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(row)
    db.close()


def test_group_and_poll_names_are_unique_ignoring_case(client, data_dir):
    db = connect(data_dir / "pollan.db")
    db.execute("INSERT INTO groups (name) VALUES ('CS101')")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO groups (name) VALUES ('cs101')")
    db.execute("INSERT INTO accounts VALUES ('h@example.test', 'x', 'H', 'Ost', 'host')")
    db.execute("INSERT INTO polls (title, created_at, creator) VALUES ('Week 1', '2026-01-01T00:00:00.000Z', 'h@example.test')")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO polls (title, created_at, creator) VALUES ('WEEK 1', '2026-01-01T00:00:00.000Z', 'h@example.test')")
    db.close()
