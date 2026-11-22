# Implementation notes

How Pollan is built. For what it does, how to run it and why it is designed this way, see the [README](README.md).

The endpoints, the websocket protocol, password hashing, hashed tokens and the fingerprint policy follow *backend-prototype1*. The pages follow *front-end-prototypes*. Everything else (question types, Redis layout, flushing, results, exports, CLI, simulator) is this repository's own. Where the two disagreed, these were the choices:

| | Here | backend-prototype1 |
|---|---|---|
| Framework | FastAPI, raw `sqlite3` with `schema.sql` | FastAPI, SQLAlchemy |
| Live updates | Redis pub/sub, so another process (`simulate`) wakes the sockets too | in-process hub |
| Ids | integers; a poll is named by its first heading | random session ids; poll id chosen at upload |
| Answers | option **indexes** (ordering needs them; duplicate or LaTeX options stay unambiguous) | option text |
| Roles | `host` / `user` | `admin` / `student` |
| Summary of a running session | allowed (it flushes first) | 409 until stopped |
| Question types | `mcq`, `msq`, `frq`, `slider`, `order` | `mcq`, `frq` |

## How the Python code is split up

```
pollan.py            the command line (argument parsing and one small function per command)
pollan/
  core/              the logic and storage, used by both the web app and the CLI (imports neither)
    errors.py          PollanError (a problem the user can fix) and NotFound / Conflict / Invalid, with HTTP statuses
    config.py, db.py   settings; opening SQLite, seeding, timestamps
    security.py        argon2 password hashing, login tokens and their SHA-256
    schema.sql         the SQLite tables
    parser.py          poll markdown -> questions
    qtypes.py          the question types: validate, grade, show and tally an answer, check a definition (one class per type)
    keys.py            Redis key names and how entries inside them are encoded
    polls.py           saving a poll; listing, editing and deleting its questions
    sessions.py        starting, advancing and ending a session; finding sessions; resuming after a crash
    live.py            while a question is open: fetching it, answering, device checks, the host's live results
    flush.py           Redis -> SQLite copy;   flusher.py  the background thread that runs it every 2 s
    summary.py         a session's results and raw answer lists, from SQLite;   exports.py  the CSV and Excel files
    sim.py             simulated students;   redisctl.py  start/stop a local Redis
    auth.py            accounts: registering, signing in and out, finding a token's user
  api/               the web app (FastAPI), transport only (see its docstring)
    app.py           create_app: pages, static files, the {"error": ...} format, start-up and shutdown
    deps.py          shared dependencies: context, SQLite connection, signed-in user / host, the session in the path
    schemas.py       request bodies (Pydantic)
    hub.py           Redis events -> websocket wake-ups;   context.py  what the handlers share
    routers/         one file per resource, each an APIRouter:
      auth.py          /auth/register, /auth/login, /auth/logout, /auth/me
      info.py          /info
      groups.py        /groups
      polls.py         /polls
      questions.py     /questions (upload, list), /questions/{id} (read, edit, delete), /questions/{id}/responses
      sessions.py      /sessions (list, start), /sessions/current, /sessions/{id}, /next, /stop
      results.py       /sessions/{id}/summary, /responses, /export.csv, /export/{kind}
      live.py          WS /ws/session/{id} (students) and /ws/session/{id}/host
  static/            the student and host pages (no build step), style.css and the font
seed/                sample_poll.md, users.sql (fake users, plain demo passwords that `seed` hashes), groups.sql
tests/               pytest suite
```

The modules in `core` only import from modules above them in this order: `errors`, `config`, `security`, `db`, `keys`, `qtypes`, `parser`, then `polls`, `flush`, `sessions`, `live`, `flusher`, then `summary`, `exports`, `sim`, `auth`, `redisctl`. Nothing in `core` imports `pollan.api` or `pollan.py`, so the logic can be tested, or driven from the terminal, without the web app.

The `api` package holds no logic of its own: its routers authenticate (through the dependencies in `deps.py`), call `core`'s `polls`, `sessions`, `live`, `summary` and `exports`, and send the result as JSON or over a websocket. The `pollan.py` commands do the same from the terminal. Both import it as `from pollan.core import sessions` (or `from ..core import ...` inside `api`).

### Adding an endpoint

Put it in the router of its resource in `pollan/api/routers/` (or a new router file, added to `ROUTERS` in `app.py`, for a new resource). Host-only routers declare `dependencies=[Depends(require_host)]` once; take `user=Depends(current_user)`, `db=Depends(get_db)`, `ctx=Depends(get_ctx)` or `info=Depends(session_info)` as needed. Write plain `def` endpoints (FastAPI runs them in a thread pool, which the blocking Redis and SQLite calls need); raise a `PollanError` subclass or `HTTPException`, and the app turns it into `{"error": ...}`. A JSON body gets a model in `schemas.py`. Add the route to `ROUTES` in `tests/test_web.py`.

Setting `POLLAN_API_DOCS=1` serves the interactive API docs at `/docs` (and `/redoc`, `/openapi.json`). They are off by default because their scripts come from a CDN, which the offline Pi can't reach.

## How Redis is used

Redis holds everything about a session while it is running. SQLite receives the answers (and the session's open and close times); once a session ends its Redis keys are deleted and SQLite is the only copy. Key names are built only in [pollan/core/keys.py](pollan/core/keys.py), which also documents each key.

| Key | Type | Holds |
|---|---|---|
| `session:{id}:state` | hash | `status` (`running`/`ended`), `current_question_id` (empty between questions), `opened_at`, `question` (JSON, exactly what students receive, including `total`), `correct` (JSON list, host-only), `open` (`1` if the session has no group) |
| `session:{id}:members` | set | emails allowed to receive questions and answer (unused for an open session) |
| `session:{id}:q:{qid}:answers` | hash | email → JSON `{"s": submission, "ts": time, "fp": fingerprint}` |
| `session:{id}:dirty` | set | `"qid:email"` entries whose answer changed since the last flush |
| `session:{id}:fp:{fingerprint}` | set | emails seen on that device in this session |
| `session:{id}:alerts` | list | JSON `fingerprint_alert` messages, oldest first |
| `session:{id}:events` | pub/sub channel | JSON `{"event": "question_changed" \| "answer" \| "alert" \| "ended"}` |

Logins are not in Redis: they are rows of the `tokens` table in SQLite.

### What happens to those keys

1. **Start** (`sessions.start_session`): the group's members are added to `members`, then `open_question` writes `state` for question 1 and publishes `question_changed`. The `question` field never contains the correct answers; those sit beside it in `correct`.
2. **Device check** (`live.check_device`, when a student's socket signs in or an answer comes from a new fingerprint): the email is added to the device's set. If someone else is already in it, an alert is appended to `alerts` and `alert` is published. With the `block` policy the student is taken back out of the set and refused.
3. **Answer** (`live.submit_answer`): the answer is refused unless the session is running, the student may take part, and the question id is the open one. The submission is then checked and normalised by its question type ([qtypes.py](pollan/core/qtypes.py)), written to the `answers` hash (replacing any earlier answer by the same student), the entry is added to `dirty`, and `answer` is published.
4. **Live results** (`live.live_stats`): the host's bars are computed from the `answers` hash every time, not kept in counters, so a changed answer can't make them drift. The roster (who has answered) comes from `members` and the users table.
5. **Flush** (`flush.flush`, run every 2 seconds by `flusher.py`, and before results are read): entries are popped out of `dirty` first, then their answers are read and upserted into SQLite. If the SQLite write fails the entries go back into `dirty`. An answer that arrives mid-flush re-marks itself dirty, so it goes out on the next round.
6. **Next question** (`sessions.next_question`): refused on the last question. Otherwise `current_question_id` is blanked first, which stops new answers, then everything is flushed, the question is closed in SQLite, and the next one is opened.
7. **End** (`sessions.end_session`, from the host's *End session* or `pollan.py recover`): `status` becomes `ended`, a **full** flush copies every answer in Redis (not just the dirty ones, in case `dirty` was lost), the session is marked ended in SQLite, `ended` is published, and every `session:{id}:*` key is deleted.

### Live updates

The websockets don't poll the data; they are woken up. [api/hub.py](pollan/api/hub.py) runs one thread that subscribes to `session:*:events`. For each event it wakes the host sockets of that session (any event) and that session's student sockets (question changes and the end, but not other students' answers). A woken socket reads the current state, and sends it only if it differs from what that client already has. A burst of answers is coalesced, the host gets at most one `results` message every 0.25 s, and sockets also re-check every 2 seconds in case an event was missed.

### Durability and resuming

The server should run with the append-only file on (`redis-server --appendonly yes --appendfsync everysec`; `pollan.py init` does this). Then a crash or unplug loses at most about a second of answers.

On the next `serve`, `sessions.resume` picks up every session still marked running. If Redis still has it, it carries on as it was (and if the crash came between closing one question and opening the next, the question SQLite has open is opened again). If Redis lost it, `sessions.ensure_live` rebuilds it from SQLite: `members` from the group, `state` from the session's current question, the device sets from the stored fingerprints, and the open question's flushed answers. The sockets and the `next` endpoint call `ensure_live` as well, so a Redis restart while the server runs is repaired the same way.

## SQLite schema

The tables are `users`, `tokens`, `polls`, `questions`, `groups`, `sessions`, `session_questions` and `answers`; the full DDL, with constraints and comments, is in [pollan/core/schema.sql](pollan/core/schema.sql).

`questions.type` is one of `mcq`, `msq`, `frq`, `slider`, `order`. A submission is a JSON list of option indexes (`mcq`/`msq`), `[value]` (`slider`), the item indexes in the student's order (`order`), or the raw text (`frq`). `sessions.group_name` is NULL for a session open to everyone.

The schema is only created if missing, so a `pollan.db` made before a schema change keeps the old tables: run `python pollan.py nuke` once, then `demo`.

## Web endpoints

Send `Authorization: Bearer <token>` on everything except register, login and `/info`. Errors are `{"error": message}` with 400 (bad request), 401 (not signed in), 403 (wrong role or group), 404, 409 (the state forbids it) or 422 (invalid input).

| Endpoint | Access | Purpose |
|---|---|---|
| `GET /`, `GET /host` | Public | The student and host pages. |
| `GET /info` | Public | `{"student_url"}`: the address students should open. |
| `POST /auth/register` | Public | Create a user: `{"email", "password", "first_name", "last_name"}`. The email must be in `POLLAN_EMAIL_DOMAIN`. |
| `POST /auth/login` | Public | `{"token", "email", "role", "name", "expires_at"}`; tokens last 12 hours. |
| `POST /auth/logout` | Signed in | Delete the token and close its websockets (204). |
| `GET /auth/me` | Signed in | `{"email", "role", "name"}`. |
| `GET /polls`, `GET /groups` | Host | Polls with their question counts; groups with their sizes. |
| `POST /questions` | Host | Upload a poll: `{"markdown"}` → 201 `{"poll_id", "title", "questions"}`. Parse errors are 422 and name the line; a title in use is 409. |
| `GET /questions?poll_id=` | Host | Questions, with their correct answers. |
| `GET`, `PUT`, `DELETE /questions/{id}` | Host | Read, change (`prompt`, `type`, `options`, `correct`, checked again) or delete one question. 409 once it has been asked, or while its poll runs. |
| `GET /questions/{id}/responses` | Host | Every answer to it, across sessions. |
| `GET /sessions` | Host | Every session, newest first. |
| `POST /sessions` | Host | Start: `{"poll_id", "group_name"}` (a null group is open to everyone) → 201 with `current_question`. |
| `GET /sessions/current` | Signed in | `{"session_id", "title", "group_name"}` of the session this user should join, or `session_id: null`. |
| `GET /sessions/{id}` | Signed in (in the group) | Status, `current_question` and `connected_students`. |
| `POST /sessions/{id}/next` | Host | Close the question and open the next. 409 on the last question. |
| `POST /sessions/{id}/stop` | Host | End the session and flush its answers. 409 if it already ended. |
| `GET /sessions/{id}/summary` | Host | Scores, tallies, word counts, attendance and the device report. |
| `GET /sessions/{id}/responses` | Host | Every answer, as readable text with `is_correct`. |
| `GET /sessions/{id}/export.csv` | Host | The same, as a CSV (`session_<id>_answers.csv`). |
| `GET /sessions/{id}/export/{results\|attendance\|xlsx}` | Host | The results and attendance CSVs and the workbook (see the README). |

## Websockets

The first message on either socket must be the login, within 10 seconds: the token goes in the message rather than the URL, because URLs end up in logs.

### Student: `WS /ws/session/{id}`

```jsonc
// client first; the fingerprint is required
{"type": "auth", "token": "...", "fingerprint": "..."}

// server, on connect and on every new question; your_answer restores the student's choice after a reconnect
{"type": "question", "session_id": 3, "title": "Week 9", "group_name": "CS101", "your_answer": null,
 "question": {"question_id": 12, "position": 1, "total": 8, "type": "mcq", "prompt": "...", "options": ["A", "B"]}}
// (an order question also has "ids": each shuffled item's stored index)

// client; sending again replaces the earlier answer while the question is open
{"type": "answer", "question_id": 12, "submission": [1]}

// server
{"type": "answer_ack", "question_id": 12, "submission": [1], "timestamp": "..."}
{"type": "error", "code": "question_closed", "detail": "This question is not open."}

// server, when the session ends, then it closes the socket (1000)
{"type": "session_ended", "session_id": 3}
```

The other error codes are `bad_submission`, `bad_message`, `bad_fingerprint`, `device_blocked` and `not_member`.

### Host: `WS /ws/session/{id}/host`

```jsonc
{"type": "auth", "token": "..."}

// server, whenever something changes (at most 4 times a second)
{"type": "results", "session_id": 3, "session": {...}, "connected_students": 30, "shared_devices": [],
 "question": {...}, "correct": [0], "total_responses": 28, "roster_size": 30,
 "roster": [{"email", "name", "answered"}],
 "labels": ["A", "B"], "counts": [20, 8], "good": [0],        // bars (question types with options)
 "responses": [["email", "text"]], "answer_counts": {"deadlock 🔒": 4}}  // or, for free response, these instead
// "question" is null between two questions

{"type": "fingerprint_alert", "fingerprint": "...", "email": "b@...", "also_seen_as": ["a@..."], "blocked": false}
{"type": "session_ended", "session_id": 3}
```

The host only listens; commands go through the HTTP endpoints.

### Close codes

| Code | Meaning |
|---|---|
| `4400` | The first message was malformed, or the fingerprint is missing. |
| `4401` | The token is invalid or expired, or the user signed out. |
| `4403` | Wrong role, not in the session's group, or the device is blocked. |
| `4404` | No such session. |
| `4408` | No auth message within 10 seconds. |
| `4410` | The session has already ended. |

## The pages

`static/common.js` holds what both pages share: the element builder `h()` (text goes in as text, never as HTML, because answers are user input), the LaTeX renderer, `rich()` for prompts with code blocks, the sign-in and registration forms, the API client and the fingerprint. `style.css` defines every colour as a variable on `:root`, again for dark mode, so new components should use those variables.

## Adding a question type

1. A class in [pollan/core/qtypes.py](pollan/core/qtypes.py) (how an answer is validated, graded, shown as text, tallied, randomly generated for the simulator, and how a definition is checked), registered in `TYPES`.
2. A `#tag` and its parsing rules in [pollan/core/parser.py](pollan/core/parser.py).
3. An input in [pollan/static/student.js](pollan/static/student.js) (`inputs`) and its text in `answerText`, and, if it is not a set of bars or a list of answers, a view in [pollan/static/host.js](pollan/static/host.js). Its pill and name go in `TYPE_TAGS` and `TYPE_NAMES` in `common.js`.
4. Add it to the `type` constraint in `schema.sql` and to `tests/test_qtypes.py`.
