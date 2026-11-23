# Pollan spec (draft)

What the backend must do. Terms are defined in [GLOSSARY.md](../GLOSSARY.md); the reasons behind the big decisions are in [docs/adr/](adr/). This is a spec, not an implementation guide. Tests will be written from it, and the code from the tests.

The existing `static/` pages are the starting point for the API. Where they disagree with this spec (for example the `user` role and `first_name`/`last_name`), the spec wins and `static/` is updated to match.

## Product

Pollan runs on a Raspberry Pi behind a travel router with no internet. Participants join the network, sign in, and answer a host's polls on their own devices. The host sees responses arrive live, and afterwards gets scores, attendance and exports.

## Rules

1. **One session at a time.** Starting a session while one is running is refused (409).
2. **Host-paced, forward only.** Exactly one question is open at a time. "Next" closes it and opens the following one. There is no going back and no timers. The last question is closed by ending the session.
3. **One response per participant per question.** Responding again replaces the earlier response (the last one wins). Responses are accepted only for the open question, and only from a participant allowed in the session.
4. **Who may join.** A session is either for one group (only its members may join) or has no group (any signed-in participant may join). Hosts can never join or answer: the participant socket and the answer path refuse the host role, and a host cannot be put in a group.
5. **Correct answers stay with the host.** Participants never receive them during a session.
6. **Used polls are frozen.** A poll that has been run in a session cannot be edited, only duplicated. Unused polls can be edited and deleted.
7. **Late joiners** see the current question when they connect.
8. **Grading** is exact match, and free response is never graded. A single-choice question with no correct option marked is not scored. The score is the number of correct graded responses.
9. **Attendance.** The host's configuration defines "present": `any` (answered at least one question) or `fraction` (answered at least `min_fraction` of the questions in the poll). Absent means a group member who is not present. A session with no group has no roster, so everyone who responded is present and nobody is absent.
10. **Shared devices.** The browser reports a device fingerprint, an opaque string; the rules below do not care how it was produced, so the simple scheme used at first can be replaced by a dedicated library later. When a second participant answers from a device already used by another one, the host gets an alert (`alert` policy), or the second participant is refused (`block` policy).

## Data

| Entity | Fields |
|---|---|
| Participant | `email` (primary key, lowercase), `password_hash`, `display_name`, `role` (`host` or `participant`) |
| Token | `token_hash` (SHA-256), `email`, `expires_at`. Only the hash is stored |
| Group | `id`, `name` (unique, renamable), and a set of participant emails. A group used by any session cannot be deleted |
| Poll | `id`, `title` (unique), `created_at`, `creator` |
| Question | `id`, `poll`, `position`, `type`, `prompt`, plus the fields of its type |
| Session | `id`, `poll`, `group` (null means no group), `status` (`running` or `ended`), `current_question`, `start_time`, `end_time` |
| Session question | which questions a session opened, with `opened_at` and `closed_at` |
| Response | `session`, `question`, `participant`, `submission`, `timestamp`, `fingerprint`. One per participant per question |

SQLite holds all of it, and [src/storage/schema.sql](../src/storage/schema.sql) is the authoritative definition. Question-type fields live in one JSON `data` column, so a new type needs no schema change. A session copies its group's roster when it starts, so later edits to a group never change old attendance. Redis holds only the live response buffer, tallies and events of the running session (see ADR 0001).

## Storage

**SQLite** is opened on every connection with `foreign_keys = ON`, `journal_mode = WAL`, `synchronous = NORMAL` and `busy_timeout = 5000`. Requests use a short-lived connection each. One background thread runs the flush and writes each batch in a single transaction. `schema.sql` sets `PRAGMA user_version = 1`. There are no migrations while this is a prototype: if the file's version differs from the code's, `start` refuses and says to run `reset`.

**Redis** is a child process of `start`, with its data in `data/redis/`, append-only mode on and `everysec`, on `redis_port` (default 6391). `start` refuses to run if that port is in use. Keys have fixed names under the `pollan:live:` prefix, with no session id in them. The state hash stores the `session_id`, and startup checks it against SQLite, discarding keys that don't match. Ending a session, or `reset`, deletes every `pollan:live:*` key. While a session runs, Redis holds:

- the open question's public view (so participants and late joiners need no SQLite read) and its correct answer, host-only
- the roster, as a set of emails (absent when the session has no group)
- every participant's raw response to every question of the session, as `{submission, timestamp, fingerprint}`, so the host's live view can show who answered what and not only counts
- the set of responses not yet flushed
- the fingerprint map and the alerts
- the event channel

Responses are stored raw and never graded when written. Grading happens when the host's view is built and when results are computed.

**Acknowledgement and durability.** `answer_ack` is sent once the response is in Redis, not in SQLite. With append-only `everysec`, a power cut can lose up to about a second of acknowledged responses. The flush runs every `flush_interval_seconds`, and always completes before a question closes ("next") and before a session ends.

**Timestamps** are set by the server, never taken from the client: UTC ISO 8601 with milliseconds (`2026-11-23T14:05:09.123Z`). A resubmitted answer gets a new timestamp.

**Deletion.** Participants are never deleted through the API. A poll can be deleted only while unused, and a group only while no session has used it. Sessions and responses are never deleted, except by `reset`. This keeps old summaries and exports reproducible.

**Stored submissions** are JSON: `mcq` an integer (the option index), `msq` a sorted list of integers, `order` a list of integers in the participant's order, `slider` an integer, `frq` a string. Each type's class validates its own submission before it is written.

**Starting up.** `start` checks SQLite for a `running` session. If there is none, it starts normally. If there is one, it brings it back with everything it can: if Redis holds the same `session_id`, it resumes as is; otherwise it rebuilds the open question, the roster, the flushed responses and the fingerprint map from SQLite. Responses that were never flushed are lost, and alerts already raised are not raised again. Participants' pages reconnect by themselves, and the host sees the session as running.

**When Redis fails.** Redis is a child of the server, so this should be rare. There is no fallback to SQLite, because two write paths mean two sets of bugs. A participant's answer gets an `error` with code `unavailable` and the page keeps the answer for a retry. "Next" and "End" are refused with a 503 if the flush cannot complete. The host sees a "storage unavailable" banner.

**Ending a session** runs in this order: final flush, close the open question (`closed_at`), set `status = 'ended'` and `end_time`, delete the `pollan:live:*` keys. If the flush fails, nothing changes and the session stays running. Because the keys are deleted last, repeating `end-session` after an interruption is always safe.

**The host's live view** is recomputed from the raw Redis responses on every event, at most 4 times a second. There are no incremental counters, so there is one source of truth.

**Device check.** The fingerprint is checked on every answer. It records `(email, fingerprint)` in Redis, and the stored `responses.fingerprint` feeds the post-session report. With `alert`, the host is notified; with `block`, the answer is refused with the error code `device_blocked`.

## Question types

Every type is one class with the same four capabilities: `validate` (check a definition and a submission), `grade`, `tally`, and `public_view` (the definition without the answers). Adding a type means adding one class. A question is JSON, and only `type` and `prompt` are shared:

```json
{"type": "mcq",    "prompt": "What is 2+2?", "options": ["3","4"], "correct": [1]}
{"type": "msq",    "prompt": "...",          "options": ["2","3","4"], "correct": [0,2]}
{"type": "frq",    "prompt": "..."}
{"type": "slider", "prompt": "...",          "min": 0, "max": 30, "correct": 21}
{"type": "order",  "prompt": "...",          "options": ["O(1)","O(log n)","O(n)"]}
```

| Type | Participant submits | Correct when |
|---|---|---|
| `mcq` | the index of one option | it is in `correct` (several may be correct; empty means not scored) |
| `msq` | a list of option indexes | the set equals `correct` exactly |
| `frq` | text, at most 512 characters | never graded |
| `slider` | a whole number from `min` to `max` | equals `correct` |
| `order` | the options' indexes in the participant's order | equals the listed order. The server shuffles the options for participants |

Prompts are plain text. LaTeX and code are rendered by the frontend. Invalid definitions are rejected with a message that names the field.

## Accounts and login

- Registration creates a `participant`. Hosts are created locally with the CLI `create-host`, never through the API.
- Email domain and password length are enforced from the configuration (an empty domain allows any email).
- Sign-in returns a token. Tokens expire after `token_ttl_hours`, several devices may be signed in at once, and signing out deletes just that token.
- Passwords and hashes are never returned by any endpoint.

## Configuration

`data/config.toml`, read at startup. `data/config.example.toml` is committed as the template. Keys: `port`, `registration_email_domain`, `min_password_length`, `token_ttl_hours`, `fingerprint_policy`, `flush_interval_seconds`, `participation.mode`, `participation.min_fraction`. The host page shows the effective participation rule and does not edit it yet.

`data/` is tracked, but only for `config.example.toml`. The runtime files in it (`pollan.db`, `redis/`, `config.toml`) are gitignored.

## API (from `static/`, to be confirmed endpoint by endpoint)

Errors are `{"error": "message"}` with a fitting status. Authenticated calls send `Authorization: Bearer <token>`.

| Area | Endpoints |
|---|---|
| Info | `GET /info` (the address participants open) |
| Auth | `POST /auth/register`, `/auth/login`, `/auth/logout`, `GET /auth/me` |
| Groups (host) | `GET /groups`, create or replace, delete, and assign participants; `GET /participants` |
| Polls (host) | `GET /polls`, `POST /polls` (`{title, questions: [...]}`), read, edit, delete, duplicate; add, edit, reorder and delete a question while the poll is unused |
| Sessions | `GET /sessions` (host), `GET /sessions/current` (any signed-in participant), `POST /sessions` (`{poll_id, group_id \| null}`), `POST /sessions/current/next`, `POST /sessions/current/end` |
| Results (host) | `GET /sessions/{id}/summary`, `/export/results.csv`, `/export/attendance.csv` |
| Server (host, or localhost) | `POST /server/stop` |

The summary has, per question, the counts per option with the correct ones marked (or the list of free-response answers). Per participant it has the score, and it also has attendance with the absentees, and a fingerprint report. CSVs protect cells starting with `=`, `+`, `-` or `@` against formula injection. The Excel workbook is dropped for now.

## Websockets

Both sockets take `{"type": "auth", "token": ...}` as the first message (a participant adds `"fingerprint"`), within a timeout. Tokens stay out of URLs.

| Socket | Server to client | Client to server |
|---|---|---|
| `WS /ws/session/current` (participant) | `question` (public view, group, the participant's saved answer), `answer_ack`, `error` (`code`, `detail`), `session_ended` | `answer` (`question_id`, `submission`) |
| `WS /ws/session/current/host` | `results` (live counts, who has answered, free-response items, at most 4 per second), `fingerprint_alert`, `session_ended` | none |

Close codes: 4400 bad first message, 4401 unauthorized, 4403 forbidden (wrong role, not in the group, device blocked), 4404 no session, 4408 auth timeout, 4410 session ended.

## Command line

| Command | Does |
|---|---|
| `start` | Starts Redis and the app in the foreground, prints the address, resumes a session left running by a crash. Ctrl+C shuts down gracefully |
| `seed` | Loads fake participants and groups (JSON) |
| `reset` | Wipes SQLite and Redis (asks first) |
| `create-host EMAIL` | Prompts for a password and creates a host |
| `simulate [--participants N]` | Plays fake participants in the running session |
| `end-session` | Ends the running session and keeps the server up (calls the server) |
| `end-server` | Stops the server and Redis (calls the server) |

## File structure

Three layers. `api/` is the whole HTTP surface and stays thin, `logic/` holds the rules from this spec and never imports FastAPI, and `storage/` is plumbing with no rules. The CLI, `simulate` and the tests use `logic/` directly.

```
GLOSSARY.md  README.md  requirements*.txt
docs/            spec.md, adr/
static/          the web pages (frontend)
data/            config.example.toml (tracked); pollan.db, redis/, config.toml at runtime (ignored)
seed/            demo participants and groups as JSON
src/
  __main__.py  config.py  errors.py

  api/                 the whole HTTP surface, one file per logic module
    app.py               builds the app, error format, startup and shutdown, POST /server/stop
    accounts.py          /auth/*, /groups, /participants, and the guards (signed in, host only, participant only, loopback only)
    polls.py             /polls, /polls/{id}/questions
    sessions.py          /sessions/*, including the summary and the CSV exports
    sockets.py           the participant and host websockets

  logic/
    accounts.py          accounts, passwords, tokens, and groups
    polls.py             create, edit, duplicate, delete; frozen once used
    sessions.py          start, next, end, resume; the open question's responses, tallies, device checks
    results.py           summary, scores, attendance, CSV exports
    questions/           mcq.py msq.py frq.py slider.py order.py, and a registry (the pluggable part)

  storage/
    sqlite.py  schema.sql  redis.py  keys.py  flush.py

  cli.py               start, seed, reset, create-host, simulate, end-session, end-server
tests/
  conftest.py          app with a temporary database and fake Redis
  api/ logic/          written from the spec
```

**Dependencies run one way.** `api` calls `logic`, and `logic` calls `storage`. Inside `logic`, the order is `accounts`, then `polls`, then `sessions`, then `results`, and a module may import only from the ones before it. `questions/` is imported by `polls`, `sessions` and `results`, and imports nothing from `logic`.

**SQL lives in the `logic` modules.** `storage/` only supplies connections, the schema, and the Redis process, keys and flush. When a module outgrows one file (`sessions.py` is the likely one), it becomes a package with the same name, and its imports don't change.

## Changes `static/` needs

The pages are a starting point, and these changes bring them in line with the spec. None of them are done yet.

1. Rename the `user` role to `participant`, and "student" to "participant" in the text.
2. Replace `first_name` and `last_name` with a single `display_name` in registration and wherever names are shown.
3. Switch to `/sessions/current/...` and `WS /ws/session/current[/host]`, and use `group_id` instead of `group_name` when starting a session.
4. Polls tab: replace the markdown box with a JSON box, and show the field-level errors the server returns. A proper question builder comes later.
5. Remove the Excel workbook button from the export tab.
6. Groups: a simple screen to create a group and assign participants (only the API exists to begin with).
7. Add a "stop server" button in the host header.

## Later, not now

Guest join by name only. A results screen and a "reveal answer" button for participants. Editing the configuration from the web interface. Dividing attendance by the questions actually opened, for sessions ended early. Excel export. A SQLite-only mode, to be tested in its own branch. Network naming (DNS on the router) is handled outside this repo.
