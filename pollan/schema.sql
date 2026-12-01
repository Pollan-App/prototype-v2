CREATE TABLE IF NOT EXISTS users (
    email       TEXT PRIMARY KEY,
    hashed_pass TEXT NOT NULL,                     -- argon2 (seed/users.sql holds plain demo passwords; `seed` hashes them)
    first_name  TEXT NOT NULL,
    last_name   TEXT NOT NULL,
    role        TEXT NOT NULL CHECK (role IN ('host', 'user'))
);

-- one row per login; only the token's SHA-256 is kept, so a copied database cannot be used to log in
CREATE TABLE IF NOT EXISTS tokens (
    token_hash TEXT PRIMARY KEY,
    email      TEXT NOT NULL REFERENCES users(email) ON DELETE CASCADE,
    expires_at TEXT NOT NULL                       -- ISO 8601 UTC
);

CREATE TABLE IF NOT EXISTS polls (
    poll_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    title         TEXT NOT NULL UNIQUE,            -- first heading of the md
    created_at    TEXT NOT NULL,                   -- ISO 8601 UTC
    creator_email TEXT NOT NULL REFERENCES users(email)
);

CREATE TABLE IF NOT EXISTS questions (
    question_id INTEGER PRIMARY KEY AUTOINCREMENT,
    poll_id     INTEGER NOT NULL REFERENCES polls(poll_id) ON DELETE CASCADE,
    position    INTEGER NOT NULL,
    prompt      TEXT NOT NULL,
    type        TEXT NOT NULL CHECK (type IN ('mcq', 'msq', 'frq', 'slider', 'order', 'fib')),
    answers     TEXT NOT NULL CHECK (json_valid(answers)),   -- mcq/msq: ["A","B"], slider: [min, max], order: items in correct order, frq/fib: []
    correct     TEXT CHECK (json_valid(correct)),            -- mcq/msq: [0] ([] = ungraded), slider: [value], order: [0,1,..], fib: [["accepted","spellings"], ...] per blank ([] = ungraded), frq: NULL
    CHECK (type = 'frq' OR correct IS NOT NULL),
    UNIQUE (poll_id, position)
);

CREATE TABLE IF NOT EXISTS groups (
    group_name TEXT NOT NULL,
    email      TEXT NOT NULL REFERENCES users(email),
    PRIMARY KEY (group_name, email)
);

CREATE TABLE IF NOT EXISTS sessions (
    session_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    poll_id             INTEGER NOT NULL REFERENCES polls(poll_id),
    group_name          TEXT,                      -- NULL: open to every signed-in user
    status              TEXT NOT NULL CHECK (status IN ('running', 'ended')),
    current_question_id INTEGER REFERENCES questions(question_id),
    start_time          TEXT NOT NULL,
    end_time            TEXT
);
-- NULLs are distinct in a unique index, so several open (group-less) sessions may run at once
CREATE UNIQUE INDEX IF NOT EXISTS one_running_per_group ON sessions(group_name) WHERE status = 'running';

CREATE TABLE IF NOT EXISTS session_questions (
    session_id  INTEGER NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    question_id INTEGER NOT NULL REFERENCES questions(question_id),
    opened_at   TEXT NOT NULL,
    closed_at   TEXT,
    PRIMARY KEY (session_id, question_id)
);

CREATE TABLE IF NOT EXISTS answers (
    session_id  INTEGER NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    question_id INTEGER NOT NULL REFERENCES questions(question_id),
    user_email  TEXT NOT NULL REFERENCES users(email),
    submission  TEXT NOT NULL,                     -- mcq/msq: JSON list of chosen option indexes; slider: [value]; order: JSON list of item indexes in the student's order; frq: the raw text, fib: JSON list of the student's text per blank
    timestamp   TEXT NOT NULL,
    fingerprint TEXT,                              -- from the browser (simulated students: "1".."100")
    PRIMARY KEY (session_id, question_id, user_email)   -- last write wins via upsert
);
CREATE INDEX IF NOT EXISTS answers_fingerprint ON answers(session_id, fingerprint);
