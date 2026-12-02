# Pollan backend: implementation plan

## Context

The spec (`docs/spec.md`), ADRs, glossary, schema and tests are written; `src/` holds only `storage/schema.sql`. This plan builds the backend in dependency order. Each phase can go to its own agent. Every phase ends when its test command passes **and** everything from earlier phases still passes. The phases follow the build order in AGENTS.md. Step 5 is split in two because it is much larger than the others.

Environment (checked): `.venv` has Python 3.15, fastapi 0.165, starlette 1.10, fakeredis 2.41, redis 8.2, uvicorn, websockets, argon2-cffi and httpx2. `redis-server` is on PATH.

**Rules every phase follows** (from AGENTS.md, repeated so each agent has them):
- Imports go one way: `api → logic → storage`. Inside `logic`: `accounts → polls → sessions → results`, and `questions/` imports nothing from `logic`. `logic` never imports FastAPI.
- Request bodies are read as raw JSON dicts with a `read_json(request)` helper and validated in `logic/`. Don't use pydantic body models: they make strict ints, "first error wins" and `field` paths hard.
- `logic/` raises the HTTP-free errors from `src/errors.py`, and `api/app.py` turns them into `{"error", "field"}`.
- Glossary words in identifiers and messages (participant, host, poll, session, group, roster, submission, response).
- At the end of a phase, tick its box in [TODO.md](../TODO.md).

**Dependency graph:** 1 → 2 → {3, 4} → 5a → 5b → 6 → 7. Phases 3 and 4 can run in parallel. 7a's `seed` part needs only 3 and 4, but `simulate` needs 5b.

---

## Phase 1: Skeleton (core foundation)

**Files to create**
- `src/__init__.py`, `src/__main__.py` (`sys.exit(main(sys.argv[1:]))`)
- `src/config.py`, `src/errors.py`
- `src/storage/__init__.py`, `src/storage/sqlite.py`
- `src/api/__init__.py`, `src/api/app.py`
- `src/logic/__init__.py`
- `src/cli.py`: argparse with all 7 subcommands registered. The ones not built yet print one line to stderr and return 1. `main(argv) -> int`. argparse errors exit 2.
- `src/storage/schema.sql`: add `PRAGMA user_version = 1;` (flag F1)

**Interfaces**
- `config.py`: frozen dataclasses `Participation(mode, min_fraction)` and `Config(port, redis_port, public_url, registration_email_domain, min_password_length, token_ttl_hours, fingerprint_policy, flush_interval_seconds, host_view_max_updates_per_second, participation)`.
  - `load_config(path)`: a missing or empty file gives the defaults. It parses with `tomllib`. An unknown key (top level or in `[participation]`), a bad value, or bad TOML raises `ConfigError` naming the key.
  - Ints must satisfy `type(x) is int`. Floats accept int or float but never bool. `redis_port` must differ from `port`. URLs must start with `http://` or `https://`. The domain must contain no `@`.
- `errors.py`: `ConfigError`, `SchemaVersionError`, and `PollanError(message, field=None)` with a `status` attribute. Subclasses: `BadRequest` 400, `Unauthorized` 401, `Forbidden` 403, `NotFound` 404, `Conflict` 409, `Unavailable` 503.
- `storage/sqlite.py`:
  - `connect(path)` sets `foreign_keys=ON`, `journal_mode=WAL`, `synchronous=NORMAL`, `busy_timeout=5000`, and `row_factory=sqlite3.Row`.
  - `init_db(path)`: if the file is new or empty, runs `schema.sql`. Otherwise, if `user_version != 1`, raises `SchemaVersionError` ("… run `python -m src reset`").
  - `SCHEMA_VERSION = 1`.
- `api/app.py`:
  - `create_app(config, data_dir, redis)` stores `config`, `db_path` and `redis` on `app.state`. Its lifespan runs `init_db`.
  - Exception handlers for `PollanError`, `RequestValidationError` (→ 400), and Starlette `HTTPException` (404/405, in the error shape).
  - `read_json(request) -> dict`: malformed JSON or a body that isn't an object → 400.
  - Routes: `GET /` serves `static/student.html`, `GET /host` serves `static/host.html`, `/static` is mounted with `StaticFiles` (path resolved from the repo root), and `GET /info`.
  - `/info` returns `public_url` if set. Otherwise it returns `http://<LAN ip>:<port>/`, where the IP comes from the UDP-connect trick (no packet is sent), or `null`.

**Tests:** `.venv/bin/pytest tests/logic/test_config.py tests/logic/test_database.py tests/api/test_pages_and_info.py`

---

## Phase 2: Accounts, tokens, guards, `create-host`, `reset`, stop endpoint

**Files:** `src/logic/accounts.py`, `src/api/accounts.py`, `src/api/app.py` (include the router, lifespan, `/server/stop`), `src/cli.py`.

**Interfaces**
- `logic/accounts.py`:
  - `normalize_email(s)`: trim, then lowercase.
  - `check_email(email, domain)`: exactly one `@` with text on both sides. If a domain is configured, the part after `@` must equal it exactly.
  - `check_password(pw, min_len)`: length from `min_len` to 128.
  - `check_name(value, field)`: trimmed, 1 to 64 characters.
  - `register(conn, config, body)`: checks fields in order email, password, first_name, last_name. Missing or wrong type → 400 with that `field`. Returns the signed-in body. A duplicate email → 409.
  - `login(conn, config, body)`: 400 for a missing field; unknown email or wrong password → the same 401, "wrong email or password".
  - `issue_token(conn, email, ttl_hours)`: `secrets.token_urlsafe(32)`; stores the hex SHA-256 only.
  - `account_for_token(conn, token) -> Account | None`: deletes the token if it is expired.
  - `logout(conn, token)`, `delete_expired_tokens(conn)`.
  - `create_host(conn, config, email, first, last, password)`: refuses if a host already exists or the email is already registered.
  - `sort_people(rows)`: last name, then first name, ignoring case. Every later phase reuses it.
  - `now_iso()`: UTC `YYYY-MM-DDTHH:MM:SS.mmmZ`, a few lines. It lives here because `accounts` is first in the `logic` chain, so every later module can import it, and no new file is needed (F3). It is strictly increasing within the process: if the clock hasn't moved, it returns the last value + 1 ms (F9).
  - Passwords are hashed with argon2 `PasswordHasher`.
- `api/accounts.py`:
  - `/auth/register` (201), `/auth/login`, `/auth/logout` (always 204), `/auth/me`.
  - FastAPI dependencies `signed_in`, `host_only` (no or bad token → 401, participant → 403), `participant_only`, and `host_or_loopback`. The last one skips the token when `request.client.host` is `127.0.0.1` or `::1`.
- `api/app.py`:
  - The lifespan also calls `delete_expired_tokens`.
  - `POST /server/stop` (`host_or_loopback`) returns 202 `{stopping: true}` and calls `app.state.request_stop()` after the response, using a background task.
- `cli.py`:
  - Data folder: `POLLAN_DATA_DIR` or `data/`. Config is `<data>/config.toml`.
  - `create-host EMAIL --first --last` reads the password with `getpass.getpass` twice. On mismatch or a rule failure, it prints one line to stderr and exits 1.
  - `reset [--yes]`:
    - Prompts "Delete all data? [y/N] " with `input`. Any answer other than `y`/`yes` → exit 0.
    - Refuses (exit 1) if `server_is_running(config)`. That check is `GET http://127.0.0.1:<port>/info` with `urllib.request` and a short timeout. Use stdlib: `httpx2` is dev-only.
    - Wipes **in place**: `DELETE` from every table and from `sqlite_sequence` in one transaction. A live app may hold the file, so don't unlink it.
    - Empties `<data>/redis/`. That last step is tested in phase 7, but write it now.
  - Shared helpers: `init_db` before any command that touches the DB.

**Tests:** `.venv/bin/pytest tests/api/test_auth.py tests/cli/test_accounts_cli.py tests/api/test_server_stop.py -k "not session and not flush"`, plus phase 1.

---

## Phase 3: Groups and participants (can run in parallel with 4)

**Files:** `src/logic/accounts.py` (group functions), `src/api/accounts.py` (routes).

**Interfaces**
- Functions: `list_groups`, `get_group`, `create_group(conn, body)`, `rename_group`, `set_members`, `delete_group`, `list_participants`.
- Names: trimmed, 1 to 64 characters, unique ignoring case. Renaming a group to a different case of its own name is fine.
- `members`: must be a list of strings, else 400 `field: "members"`. Emails are normalized and deduplicated. If any are unknown or belong to the host, return one 400 naming them all, and change nothing.
- `used` = `EXISTS (SELECT 1 FROM sessions WHERE group_id = ?)`. Deleting a used group → 409.
- Members are sorted with `sort_people`.
- `/participants` lists participant accounts only, each with `group_ids`.

**Tests:** `.venv/bin/pytest tests/api/test_groups.py -k "not used_by_a_session and not used_group"`. The two excluded tests need sessions; they must pass by the end of 5a.

---

## Phase 4: Polls and the five question types (can run in parallel with 3)

**Files:** `src/logic/questions/{__init__,base,mcq,msq,frq,slider,order}.py`, `src/logic/polls.py`, `src/api/polls.py`.

**Interfaces**
- `questions/__init__.py`: `REGISTRY = {"mcq": Mcq(), ...}`.
- `questions/base.py`: helpers only, including `is_int(x)` (`type(x) is int`), the options checker, and `DefinitionError(field, message)` / `SubmissionError(reason)`. It imports only `src.errors`.
- Each type class provides:
  - `fields`: the allowed keys besides `type` and `prompt`.
  - `validate(data) -> normalized data`: checks the definition. It reports unknown fields, options (2 to 10 options, **each option 1 to 200 characters** after trimming, no duplicates after trimming), `correct`, and `min`/`max` (with the error on `max` when `min < max` fails or the range exceeds 1000). It fills the `correct` default: `[]` for mcq/msq, `None` for slider.
  - `validate_submission(data, submission) -> stored form`: msq sorted, frq trimmed; otherwise raises `SubmissionError` with the spec's fixed reason. This is where the **512-character** limit applies: an `frq` *response* must be non-empty and at most 512 characters after trimming. The 200 limit above is for *option labels* in a definition; the two limits are separate (spec lines 88 and 139).
  - `is_scored(data)` and `grade(data, submission) -> bool`.
  - `tally(data, responses)`: `responses` are `{email, first_name, last_name, submission, timestamp}`. It returns the shapes in the spec, including the empty shapes.
  - `public_view(data)`: no `correct`. For `order`, it returns `options` as `[{index, text}]`, shuffled with `random.shuffle`. If the shuffle equals the original order and there is more than one option, it rotates by one. It is called once when the question opens, and the result is stored in `question:public`.
  - `readable(data, submission)`: the CSV text (flag F5).
- `logic/polls.py`:
  - `validate_poll(body)` returns the first error, in this order:
    1. title (trimmed, 1 to 120 characters)
    2. `questions` (a list of 1 to 100 items)
    3. per question: `questions[i]` is an object, then `.type`, then `.prompt` (trimmed, 1 to 2000 characters), then the type's `validate`.
  - Type errors are re-raised with the full path `questions[i].<field>` and the message `"question {i+1}: {message}"`, for example "question 3: option 2 is empty".
  - `create`, `get`, `list_polls`, `replace`, `rename`, `delete`, `duplicate`:
    - `replace` returns 409 if the poll is used. It deletes the old questions and inserts new ones, so the question ids are new.
    - `duplicate` titles the copy `<title> (copy)`, then `(copy 2)`, and so on.
    - Title conflicts are checked case-insensitively, excluding the poll itself.
    - A poll is used when `EXISTS sessions.poll_id`.
  - The question row is `type`, trimmed `prompt`, and `data` = JSON of the type's fields. The response shape is `{question_id, position, type, prompt, **data}`.
- `api/polls.py`: the 7 endpoints, all `host_only`.

**Tests:** `.venv/bin/pytest tests/api/test_polls.py tests/api/test_question_definitions.py -k "not a_used_poll and not poll_is_used"`. The excluded tests need sessions and must pass by the end of 5a.

---

## Phase 5a: Sessions over HTTP, Redis live state, flush, resume

**Files:** `src/storage/keys.py`, `src/storage/flush.py`, `src/logic/sessions.py`, `src/logic/results.py` (only `present_count` for now), `src/api/sessions.py`, `src/api/app.py` (lifespan).

**Interfaces**
- `storage/keys.py`: `PREFIX = "pollan:live:"` and the names `STATE`, `QUESTION_PUBLIC`, `QUESTION_CORRECT`, `ROSTER`, `responses(qid)`, `UNFLUSHED`, `DEVICES`, `ALERTS`, `SEEN`, `EVENTS`. Also `async delete_all(redis)`, which uses `SCAN` with the prefix.
- `storage/flush.py`:
  - `async flush(redis, db_path, session_id)`:
    1. `SMEMBERS unflushed`, then `SREM` those members.
    2. `HGET` each response.
    3. Upsert all of them in **one** SQLite transaction, run with `asyncio.to_thread`.
    4. On any failure, `SADD` the members back and re-raise.
  - Removing the members before reading means a response replaced mid-flush is never lost.
  - A single `asyncio.Lock` on `app.state` serializes the loop and the final flushes.
  - `flush_loop(app)` runs every `flush_interval_seconds`. It logs and swallows Redis errors so the loop never dies. See flags F4 and F6.
- `logic/sessions.py`. Redis `ConnectionError`/`RedisError` is caught and mapped to `Unavailable`.
  - `start(conn, redis, config, host_email, body)`:
    - Checks in order: 400 (strict ints for `poll_id`, int-or-null for `group_id`), 404 for an unknown poll or group, then 409 if a session is running.
    - Inserts the session with the participation rule copied from config. Copies `group_members` to `session_members`. Opens question 1 in `session_questions`. Then calls `load_live(...)`.
  - `load_live` writes the state hash (`session_id`, `question_id`, `position`, `total`, `closed=0`), `question:public` (from `public_view`), `question:correct` (only if the question has a `correct` value), and `roster` (only when the session has a group).
  - `next(...)`:
    - 404 if no session is running; 409 "this is the last question; end the session".
    - Then: `HSET closed 1`, flush, write `closed_at` and open the next question in SQLite, update the Redis state, and publish a `question` event.
    - If the flush fails: `HSET closed 0` (best effort) and return 503.
  - `end(...)`: same close and flush steps, then set `status='ended'` and `end_time`, publish `session_ended`, and run `delete_all`. If the flush fails, return 503 and change nothing.
  - `resume_on_startup(conn, redis)`:
    - No running session: run `delete_all`.
    - Redis `state.session_id` matches the running session: keep Redis as is.
    - Otherwise: `delete_all`, then rebuild from SQLite: the state and public/correct of the open question (an `order` question gets a new shuffle, which is accepted: F2), the roster, the `responses:<qid>` hashes from stored responses, `seen` (everyone who responded), and `devices`. A device's owner is the earliest stored response's email per fingerprint (flag F7). Alerts are not rebuilt.
  - `current_for(conn, account)` returns `{session: null}` or `{session_id, title, group_name, allowed}`. `allowed` is false for the host and true when there is no group; otherwise it is roster membership from `session_members`.
  - `list_sessions(conn)` returns rows newest first. `roster_size` is null when there is no group.
- `logic/results.py`: `present_count(conn, session_id)` follows the session's copied rule and counts stored responses only. It grows into the full results module in phase 6.
- `api/sessions.py`:
  - `POST /sessions` (201, the row as `GET /sessions` lists it), `GET /sessions`, `GET /sessions/current` (`signed_in`), `POST /sessions/current/next`.
  - `POST /sessions/current/end` uses `host_or_loopback`.
  - The api layer combines `sessions` and `results` for the `present` field.
- `api/app.py` lifespan:
  - Startup: `init_db`, delete expired tokens, `resume_on_startup`, then start `flush_loop`.
  - Shutdown: cancel the loop, then run a final flush if a session is running, swallowing errors.

**Tests:** `.venv/bin/pytest tests/api/test_sessions.py tests/api/test_groups.py tests/api/test_polls.py tests/api/test_question_definitions.py tests/api/test_server_stop.py -k "not final_flush"`, then `.venv/bin/pytest tests/logic/test_live_storage.py -k "next_while_redis or end_while_redis or when_no_session_is_running or roster_key_holds"`, plus everything earlier.

---

## Phase 5b: Websockets, answers, device check, host live view

**Files:** `src/api/sockets.py`, `src/logic/sessions.py` (answer path, views), `src/api/app.py` (event hub in the lifespan).

**Interfaces**
- `logic/sessions.py` additions:
  - `participant_question_msg(redis, email)` builds `question` with `saved` (that participant's stored submission, or null).
  - `answer(conn, redis, config, account, token, msg)` runs these steps in order:
    1. Re-check the token. If it is expired → `unauthorized`.
    2. `question_id` is not the open question, or `closed=1` → `question_closed`.
    3. `validate_submission` → `invalid_submission`.
    4. Device check against `devices` (`HSETNX` makes the first answer the owner). If another participant owns the device: under `block`, return `device_blocked`, push an alert, store nothing. Under `alert`, push an alert and store the response.
    5. Store `{submission, timestamp, fingerprint}` with `HSET responses:<qid>`, `SADD unflushed`, `SADD seen`, then publish a `response` event.
  - Any Redis error → `unavailable`.
  - Alerts: `{email, also_seen_as, blocked}`. `also_seen_as` is the device owner plus anyone else who answered from that fingerprint, sorted, without the alert's own email. The alert is pushed to the `alerts` list and published as an event.
  - `host_results_msg(conn, redis, connected)`:
    - `question` is the full definition with `correct`, `position` and `total`. `responded` counts the open question's responses.
    - `people`: the roster with names from SQLite, or with no group, the `seen` members. Sorted with `sort_people`; `answered` refers to the open question.
    - `shared_devices`: grouped from the fingerprints in all `responses:*` hashes (≥2 emails, each list sorted).
    - `tally`: the type's `tally`.
- `api/sockets.py`:
  - Handshake: the first message must arrive within 10 s, else close 4408. This is one `asyncio.wait_for` around the first receive (F8). Closes: not JSON, wrong type or no token → 4400. A participant socket without a non-empty `fingerprint` → 4400. Bad or expired token → 4401. Wrong role → 4403. No running session → 4404. Not on the roster → 4403 (participant socket).
  - Participant socket: after the handshake, it publishes a `connect` event and sends `question`. On a `question` event it re-sends with `saved`. On `session_ended` it sends that message, then closes 4410. On a socket error it sends `error`, then closes 4401 or 4403 for `unauthorized` and `device_blocked`. On disconnect it publishes `disconnect`.
  - Host socket: sends `results` on connect and on every event, throttled by `host_view_max_updates_per_second`. With the cap, the first event after a quiet spell is sent at once and the rest are combined at the end of the interval. It forwards `fingerprint_alert`, and handles `session_ended` and close 4410.
  - **Event hub**: one task per app subscribes to `pollan:live:events` with `redis.pubsub()`. It fans events out to per-socket `asyncio.Queue`s and re-subscribes after a short sleep if Redis drops, so sockets stay open while Redis is down.
  - `connected` is an in-process counter of open participant sockets.

**Tests:** `.venv/bin/pytest tests/api/test_live_participant.py tests/api/test_live_host.py tests/logic/test_live_storage.py tests/api/test_server_stop.py`, plus everything earlier. At this point the whole default suite except `test_results.py` and `tests/cli/test_server_cli.py`/`test_seed_and_simulate.py` passes.

---

## Phase 6: Results and CSVs

**Files:** `src/logic/results.py`, `src/api/sessions.py` (the 4 routes).

**Interfaces**
- `summary(conn, session_id)` reads SQLite only, so a running session shows what has been saved so far.
  - `questions`: every poll question with `opened` (it has a `session_questions` row), `responded`, and `tally`. Names for `frq` `latest` are joined from accounts.
  - `attendance`: `question_total` is the number of questions in the poll. A participant is present under the copied rule: `any` means ≥1 response; `fraction` means responded / question_total ≥ min_fraction. Absent means a roster member who is not present.
  - `scores`: `None` if no question is scored. Otherwise it lists the roster ∪ everyone who responded, scored with `grade`.
  - `shared_devices`: `{emails, responses}` from stored fingerprints with ≥2 emails. Raw fingerprints are never included.
  - All people lists are sorted with `sort_people`.
- `results_csv`, `attendance_csv`, `scores_csv` (409 if nothing is scored) are built with the `csv` module.
  - Encoding: UTF-8 with a BOM.
  - Formula guard: a cell starting with `= + - @` gets a leading `'`, unless the cell parses as a number.
  - Sorting: by position, then `sort_people`.
  - `response` uses the type's `readable`. `correct` is `yes`/`no`, or empty when the question is not scored.
- `slug(title)` and the file name `pollan-<id>-<slug>-<kind>.csv` go in a `Content-Disposition: attachment` header.
- `present_count` now reuses the attendance code.

**Tests:** `.venv/bin/pytest tests/api/test_results.py`, then the full `.venv/bin/pytest`. Only `tests/cli/test_server_cli.py` and `test_seed_and_simulate.py` may still fail.

---

## Phase 7: The rest of the CLI, seed data, real Redis

**Files:** `seed/participants.json`, `seed/groups.json`, `seed/poll.json`, `src/cli.py`, `src/storage/redis.py`.

**7a: seed, end-session, end-server, simulate, reset's Redis folder**
- `seed` uses logic functions directly:
  - 30 participants `p01`–`p30` with password `pollan-demo`. Accounts that already exist are skipped.
  - Groups of 20 (`p01`–`p20`) and 10 (`p21`–`p30`), skipped if the name exists.
  - A sample poll with one question of each type, skipped if the title exists, and **only if a host exists** (flag F10).
- `end-session` / `end-server` POST to `http://127.0.0.1:<port>` with `urllib`. If the connection is refused: print "server is not running" and exit 1. A 404 from end → print "no session running" and exit 0.
- `simulate --participants N`:
  - `N` must be from 1 to 30, enforced by an argparse type, so a bad value exits 2.
  - Checks the server, then signs in `p01`..`pN` and checks `GET /sessions/current`. No session → exit 1.
  - Runs one asyncio task per participant with the `websockets` client and fingerprint `simulate-pNN`.
  - On each `question`, it sleeps uniform(0.5, 5), then sends a random valid submission built from the public view. A newer question cancels the pending answer.
  - Exits 0 when every task has seen `session_ended`/4410.

**7b: `start` and Redis as a child**
- `storage/redis.py`: `start_redis(data_dir, port) -> Popen` runs `redis-server --port N --bind 127.0.0.1 --dir <data>/redis --appendonly yes --appendfsync everysec --save ""`, then waits for `PING`. `stop_redis(proc)` uses `SHUTDOWN`, or terminate and wait.
- `start` runs these checks in order before launching anything, exiting 1 with one sentence on stderr:
  1. `load_config`
  2. `init_db` (version check)
  3. `redis_port` free (bind test)
- Then it starts Redis, creates a `redis.asyncio` client, runs `create_app`, builds a `uvicorn.Server`, and sets `app.state.request_stop = lambda: setattr(server, "should_exit", True)`.
- It prints the address (and a note when running on the defaults), then calls `server.run()`. Ctrl+C runs the same graceful path, and the lifespan runs the final flush. Finally it stops Redis and returns 0.

**Tests:** `.venv/bin/pytest tests/cli/`, then `.venv/bin/pytest -m redis`, then the full `.venv/bin/pytest` is green.

---

## Phase 8: `static/` changes, the minimum for the pages to use the whole backend

No tests cover this phase; it is checked by hand. The aim is the smallest change that lets the pages drive every endpoint and message from phases 1–7. It is not a redesign: keep the existing look and helpers (`h`, `rich`, `chart`, `wordCloud`, the order drag list).

**Files:** `static/common.js`, `static/student.js` → `static/participant.js`, `static/student.html` → `static/participant.html` (also update the path `GET /` serves in `src/api/app.py`), `static/host.js`, `static/host.html`.

**`common.js` (shared)**
- `/info` → read `participant_url`. If it is `null`, leave the header empty.
- `auth.api()`: attach the server's `field` to the thrown error, so forms can point at the input.
- Login and register both return `{token, expires_at, account}`. `auth.set` stores the token, and the role check uses `account.role`.
- Register already signs in, so drop the login call that follows it.
- Wording: "student" → "participant". Names are `first_name last_name` (add a `fullName(p)` helper).

**Participant page** (`participant.js`)
- Role `participant`. Show the participant's name from `first_name`/`last_name`.
- Lobby: `GET /sessions/current` → `{session}`. If `session.allowed` is false, show "You're not in this session's group" and keep polling. Otherwise connect to `WS /ws/session/current`.
- `question` message:
  - Read `msg.saved` (not `your_answer`) and `msg.session.group_name`.
  - mcq sends an **integer**; msq sends a sorted list.
  - slider reads `q.min`/`q.max` and sends an integer.
  - order reads `options` as `[{index, text}]` and sends the list of `index` values.
  - `answerText` changes to match.
- Error codes: `invalid_submission`, `question_closed`, `unavailable` (keep the answer on screen and say "try again"), `device_blocked`. Close codes 4401, 4403, 4404 and 4410 are handled as today.

**Host page** (`host.js`, `host.html`)
- Header: name from `first_name`/`last_name`. Add a **Stop server** button: it confirms, warns when a session is running, then `POST /server/stop`.
- Nav: add a **Groups** tab.
- **Run tab**:
  - Groups list `g.name`/`g.group_id`; polls show `question_count`. Start with `POST /sessions {poll_id, group_id}`.
  - Next and End use `/sessions/current/next` and `/sessions/current/end`. A 503 from either shows a "storage unavailable" banner (F12).
- **Live view** (`WS /ws/session/current/host`):
  - Read `people`, `responded`, `roster_size` (null means "N answered"), `connected`, `shared_devices` and `fingerprint_alert`.
  - A single `tallyView(question, tally)` renders all types: mcq/msq use `chart(labels, counts, correct)`; slider uses `chart` over `values`; order shows `mean_position` per option, with the correct order = `question.options`; frq uses `wordCloud` from `groups` plus the `latest` list.
  - Show/Hide answer stays in the page.
- **Polls tab**: replace the markdown box with a JSON box (an example poll prefilled). Save does `POST /polls`. Clicking a saved poll loads its JSON (ids and positions stripped) with these actions:
  - **Save changes** (`PUT`, disabled when `used`)
  - **Rename** (`PATCH`)
  - **Duplicate**
  - **Delete** (disabled when `used`)

  Server errors show the message and `field`.
- **Groups tab** (new):
  - The list comes from `GET /groups`. Create a group by name. Rename and delete it (delete is disabled when `used`).
  - Member editor: checkboxes from `GET /participants` (name + email), saved with `PUT /groups/{id}/members`.
- **Results**:
  - The session table uses `group_name`, `present` and `roster_size`.
  - The summary view reads the new shape: the attendance present/absent lists, the scores table (or "not scored" when `null`), the `shared_devices` report, and each question through `tallyView`.
  - The participation rule shows from `session.rule`.
- **Export**: buttons for `results.csv`, `attendance.csv`, and `scores.csv` (this one is hidden when the summary's `scores` is null). The file name comes from `Content-Disposition`. Remove the Excel and Raw buttons.

**Check:** `.venv/bin/pytest tests/api/test_pages_and_info.py` still passes (the root page has `/static/common.js` and no `/static/host.js`). Then do the manual walkthrough in *Verification*.

---

## Ambiguities and gaps: decisions

**Decided**
- **F1. Done in phase 1:** add `PRAGMA user_version = 1;` to `schema.sql` and fix its stale "see db.py" comment.
- **F2. The `order` shuffle is a plain random shuffle.** If Redis is lost and the session is rebuilt, participants see a new order. That is accepted, and nothing needs storing.
- **F3. No `clock.py`.** `now_iso()` is a few lines in `logic/accounts.py`, imported wherever a timestamp is made.
- **F4. The flush is an asyncio task**, with its SQLite writes run through `asyncio.to_thread` (the spec's "background thread" in practice).
- **F5. Each question type gets a `readable()` method** for the CSV text.
- **F10. `seed` creates the sample poll only when a host exists**, and prints a note otherwise.
- **F7, F9, F11, F12, F13, F14:** as proposed (earliest timestamp owns a device; strictly increasing timestamps; ping Redis before `POST /sessions`; a banner on 503; 405 errors in the error shape; an alert on every answer from a non-owner).

**F6. What `logic/` and `storage/` are for, and where the flush goes**
- `logic/` holds **the rules**: every decision the spec makes. It decides who may join, what counts as a valid poll or submission, the order of the close and end steps, attendance and scores. It owns the SQL that reads and writes those things. It knows nothing about HTTP (no FastAPI), so the CLI can call it directly.
- `storage/` is **plumbing with no rules**:
  - `sqlite.py` opens connections with the right pragmas and creates or checks the schema.
  - `keys.py` holds the Redis key names.
  - `redis.py` starts and stops the `redis-server` child.
  - `flush.py` copies buffered responses from Redis to SQLite.
- The flush makes no decisions: it moves rows. So it fits `storage/` (the spec puts it there), even though it contains one SQL statement, the response upsert. **Proposal:** keep that one upsert in `flush.py` as the single exception to "SQL lives in `logic/`". The alternative is to pass a writer function in from `logic/`, which adds indirection for no gain.

**F8. Do we need the auth timeout?** The spec requires it ("within a timeout", close code 4408). Without it, a socket that connects and never sends `auth` stays open forever and holds a connection on the Pi. Over a room of phones on flaky Wi-Fi, those add up. The cost is one `asyncio.wait_for(..., 10)` around the first receive, and there is no extra state. **Proposal:** keep it. Dropping it would also mean removing 4408 from the spec, which is more change than keeping it.

**No conflicts found** between the tests and the spec. Tests that depend on later phases are listed with the `-k` filters above.

## Verification

- Each phase: its listed command, plus all earlier phases' commands.
- End: `.venv/bin/pytest` (default suite) and `.venv/bin/pytest -m redis` are both green.
- Manual check (after phase 8):
  1. `python -m src reset --yes`, then `create-host`, `seed` and `start`.
  2. Host page: create a group, edit a poll in the JSON box, and start a session for the group.
  3. Open the participant page on a phone or second browser, and run `simulate --participants 5`.
  4. Watch the live view, press Next to the end, then open Results and download the three CSVs.
  5. Stop the server from the header button.
