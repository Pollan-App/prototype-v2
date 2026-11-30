-- The database schema. Opened with PRAGMA foreign_keys = ON and journal_mode = WAL.
-- Timestamps are ISO 8601 UTC text. The version below must match SCHEMA_VERSION in sqlite.py; there are no
-- migrations, so a database with another version is refused.

PRAGMA user_version = 1;

CREATE TABLE accounts (
    email         TEXT PRIMARY KEY,                 -- lowercase
    password_hash TEXT NOT NULL,                    -- argon2
    first_name    TEXT NOT NULL,
    last_name     TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('host', 'participant'))
);

-- one row per sign-in; only the token's SHA-256 is stored
CREATE TABLE tokens (
    token_hash TEXT PRIMARY KEY,
    email      TEXT NOT NULL REFERENCES accounts(email) ON DELETE CASCADE,
    expires_at TEXT NOT NULL
);

CREATE TABLE groups (
    group_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name     TEXT NOT NULL UNIQUE COLLATE NOCASE    -- a label, unique ignoring case; can be renamed
);

-- hosts cannot be members: enforced in the service, since a CHECK cannot look at another table
CREATE TABLE group_members (
    group_id INTEGER NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
    email    TEXT NOT NULL REFERENCES accounts(email) ON DELETE CASCADE,
    PRIMARY KEY (group_id, email)
);

CREATE TABLE polls (
    poll_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created_at TEXT NOT NULL,
    creator    TEXT NOT NULL REFERENCES accounts(email)
);

-- `type` and `prompt` are shared by every question type. Everything else lives in `data`, a JSON object whose
-- fields belong to the type (options, correct, min, max, ...), validated by that type's class in code.
-- A new question type therefore needs no schema change.
CREATE TABLE questions (
    question_id INTEGER PRIMARY KEY AUTOINCREMENT,
    poll_id     INTEGER NOT NULL REFERENCES polls(poll_id) ON DELETE CASCADE,
    position    INTEGER NOT NULL,               -- 1, 2, 3...: the question's place in its poll, which is the order it is asked in
    type        TEXT NOT NULL,
    prompt      TEXT NOT NULL,
    data        TEXT NOT NULL CHECK (json_valid(data)),
    UNIQUE (poll_id, position)
);

-- A poll is "used", and so frozen, once any session row refers to it.
CREATE TABLE sessions (
    session_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    poll_id             INTEGER NOT NULL REFERENCES polls(poll_id),
    group_id            INTEGER REFERENCES groups(group_id) ON DELETE RESTRICT,   -- NULL: no group, any signed-in participant may join. A group that has been used cannot be deleted
    status              TEXT NOT NULL CHECK (status IN ('running', 'ended')),
    current_question_id INTEGER REFERENCES questions(question_id),
    start_time          TEXT NOT NULL,
    end_time            TEXT,
    participation_mode         TEXT NOT NULL CHECK (participation_mode IN ('any', 'fraction')),   -- the attendance rule, copied from the configuration at start
    participation_min_fraction REAL NOT NULL CHECK (participation_min_fraction BETWEEN 0 AND 1)
);
-- at most one running session (rule 1)
CREATE UNIQUE INDEX one_running_session ON sessions(status) WHERE status = 'running';

-- The session's roster: its group's members as they were when it started (empty for a session with no group), so editing a group later cannot change old attendance.
CREATE TABLE session_members (
    session_id INTEGER NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    email      TEXT NOT NULL REFERENCES accounts(email),
    PRIMARY KEY (session_id, email)
);

CREATE TABLE session_questions (
    session_id  INTEGER NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    question_id INTEGER NOT NULL REFERENCES questions(question_id),
    opened_at   TEXT NOT NULL,
    closed_at   TEXT,
    PRIMARY KEY (session_id, question_id)
);

-- `submission` is JSON whose shape belongs to the question's type. Last write wins (upsert on the key).
CREATE TABLE responses (
    session_id  INTEGER NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    question_id INTEGER NOT NULL REFERENCES questions(question_id),
    email       TEXT NOT NULL REFERENCES accounts(email),
    submission  TEXT NOT NULL CHECK (json_valid(submission)),
    timestamp   TEXT NOT NULL,
    fingerprint TEXT,
    PRIMARY KEY (session_id, question_id, email)
);
CREATE INDEX responses_fingerprint ON responses(session_id, fingerprint);
