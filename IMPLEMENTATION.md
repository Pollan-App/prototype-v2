# Implementation notes

How Pollan is built. For what it does, how to run it and why it is designed this way, see the [README](../README.md).

## How the Python code is split up

```
pollan.py            the command line (argument parsing and one small function per command)
pollan/
  errors.py          PollanError: a problem the user can fix
  config.py, db.py   settings; opening SQLite, seeding, timestamps
  schema.sql         the SQLite tables
  parser.py          poll markdown -> questions
  qtypes.py          the question types: validate, grade, show and tally an answer (one class per type)
  keys.py            Redis key names and how entries inside them are encoded
  polls.py           saving a poll
  sessions.py        starting, advancing and ending a session; finding sessions
  live.py            while a question is open: fetching it, answering, the host's live view
  flush.py           Redis -> SQLite copy;   flusher.py  the background thread that runs it every 2 s
  summary.py         a session's results, from SQLite;   exports.py  the CSV and Excel files
  sim.py             simulated students;   redisctl.py  start/stop a local Redis
  web.py             the web app: pages, static files, start-up (see its docstring)
  routes.py, sockets.py, hub.py, auth.py, context.py   the web app's HTTP, websockets, live wake-ups, logins
  static/            the student and host pages (no build step)
seed/                sample_poll.md, users.sql (fake users), groups.sql
tests/               pytest suite
```

Modules only import from modules above them in this order, so nothing low-level depends on the web or the CLI: `errors`, `config`, `db`, `keys`, `qtypes`, `parser`, then `polls`, `flush`, `sessions`, `live`, `flusher`, then `summary`, `exports`, `sim`, then the web modules and `pollan.py`.

The web modules hold no logic of their own: they authenticate, call `sessions`, `live`, `summary` and `exports`, and send the result as JSON or over a websocket. The `pollan.py` commands do the same from the terminal.

## How Redis is used

Redis holds everything about a session while it is running. SQLite only receives the answers (and the session's open and close times); once a session ends its Redis keys are deleted and SQLite is the only copy. Key names are built only in [pollan/keys.py](../pollan/keys.py), which also documents each key.

| Key | Type | Holds |
|---|---|---|
| `session:{id}:state` | hash | `status` (`running`/`ended`), `current_question_id` (empty between questions), `opened_at`, `question` (JSON, exactly what students receive), `correct` (JSON list, host-only) |
| `session:{id}:members` | set | emails allowed to receive questions and answer |
| `session:{id}:q:{qid}:answers` | hash | email → JSON `{"s": submission, "ts": time, "fp": fingerprint}` |
| `session:{id}:dirty` | set | `"qid:email"` entries whose answer changed since the last flush |
| `session:{id}:events` | pub/sub channel | JSON `{"event": "question_changed" \| "answer" \| "ended"}` |
| `auth:{token}` | string | a login (email, role, name); expires after 12 hours |

### What happens to those keys

1. **Start** (`sessions.start_session`): the group's members are added to `members`, then `open_question` writes `state` for question 1 and publishes `question_changed`. The `question` field never contains the correct answers; those sit beside it in `correct`.
2. **Answer** (`live.submit_answer`): the answer is refused unless the session is running, the student is in `members`, and the question id is the open one. The submission is then checked and normalised by its question type ([qtypes.py](../pollan/qtypes.py)), written to the `answers` hash (replacing any earlier answer by the same student), the entry is added to `dirty`, and `answer` is published.
3. **Live view** (`live.live_stats`): the host's bars are computed from the `answers` hash every time, not kept in counters, so a changed answer can't make them drift.
4. **Flush** (`flush.flush`, run every 2 seconds by `flusher.py`, and before results are read): entries are popped out of `dirty` first, then their answers are read and upserted into SQLite. If the SQLite write fails the entries go back into `dirty`. An answer that arrives mid-flush re-marks itself dirty, so it goes out on the next round.
5. **Next question** (`sessions.next_question`): `current_question_id` is blanked first, which stops new answers, then everything is flushed, the question is closed in SQLite, and the next one is opened.
6. **End** (`sessions.end_session`, and boot recovery for sessions a crash left running): `status` becomes `ended`, a **full** flush copies every answer in Redis (not just the dirty ones, in case `dirty` was lost), the session is marked ended in SQLite, `ended` is published, and every `session:{id}:*` key is deleted.

### Live updates

The websockets don't poll the data; they are woken up. [hub.py](../pollan/hub.py) runs one thread that subscribes to `session:*:events`. For each event it wakes the host sockets of that session (any event) and every student socket (question changes and the end, but not other students' answers). A woken socket reads the current state, and sends it only if it differs from what that client already has. A burst of answers is coalesced by a short pause, and sockets also re-check every 2 seconds in case an event was missed.

### Durability

The server should run with the append-only file on (`redis-server --appendonly yes --appendfsync everysec`; `pollan.py init` does this). Then a crash or unplug loses at most about a second of answers. On the next `serve` or `recover`, every session still marked running is flushed and ended.

## SQLite schema

The tables are `users`, `polls`, `questions`, `groups`, `sessions`, `session_questions` and `answers`; the full DDL, with constraints and comments, is in [pollan/schema.sql](../pollan/schema.sql).

`questions.type` is one of `mcq`, `msq`, `frq`, `slider`, `order`. A submission is a JSON list of option indexes (`mcq`/`msq`), `[value]` (`slider`), the item indexes in the student's order (`order`), or the raw text (`frq`).

The schema is only created if missing, so a `pollan.db` made before these types existed keeps the old `type` constraint: run `python pollan.py nuke` once, then `demo`.

## Web endpoints

| What it is | What it does |
|---|---|
| `GET /`, `GET /host` | The student and host pages. |
| `POST /api/login`, `GET /api/me` | Sign in with a seeded account and get a token. |
| `WS /ws/student?token=` | Server sends `waiting`, `question`, `ended` and `ack`; the student sends `answer`. |
| `WS /ws/host/{id}?token=` | Pushes the host's live view whenever it changes. |
| `GET /api/host/overview`, `POST /api/host/sessions` | Polls, groups and sessions; start a session. |
| `GET /api/host/sessions/{id}` (`/summary`, `/export/results`, `/export/attendance`, `/export/xlsx`), `POST .../next`, `POST .../end` | Run a session and read its results. |

## Adding a question type

1. A class in [pollan/qtypes.py](../pollan/qtypes.py) (how an answer is validated, graded, shown as text, tallied, and randomly generated for the simulator), registered in `TYPES`.
2. A `#tag` and its parsing rules in [pollan/parser.py](../pollan/parser.py).
3. An input in [pollan/static/student.js](../pollan/static/student.js) (`inputs`), and, if it is not a set of bars or a list of answers, a view in [pollan/static/host.js](../pollan/static/host.js).
4. Add it to the `type` constraint in `schema.sql` and to `tests/test_qtypes.py`.
