from pathlib import Path

import fakeredis
import pytest

from pollan import db as pdb
from pollan import polls, sessions

TEMPLATE = Path(__file__).resolve().parent.parent / "seed" / "sample_poll.md"


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "pollan.db"


@pytest.fixture
def db(db_path):
    conn = pdb.connect(db_path)
    pdb.seed(conn)
    yield conn
    conn.close()


@pytest.fixture
def r():
    return fakeredis.FakeRedis(decode_responses=True)


@pytest.fixture
def poll(db):
    """The poll_id of the sample poll ("Test question", 8 questions)."""
    return polls.upload_poll(db, TEMPLATE.read_text(), polls.default_creator(db))


@pytest.fixture
def session(db, r, poll):
    """A running CS101 session (members 0-4) on the template poll, at question 1."""
    return sessions.start_session(db, r, poll, "CS101")
