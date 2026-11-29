# Pollan

A LAN polling system for a Raspberry Pi behind a travel router with no internet. The host builds polls and runs them as sessions. Participants sign in on their own devices and answer. The host watches responses arrive live, then gets attendance, the responses and CSV exports.

**Status: being rebuilt from scratch.** There is no backend code yet. The old prototype is gone from the working tree and remains in git history. Only `static/` (the web pages) carries over, and it needs a few changes (see below).

## Where things are

| Object of the project| Description |
|---|---|
| [GLOSSARY.md](GLOSSARY.md) | The vocabulary: Account, Host, Participant, Poll, Question, Session, Group, Roster, Submission, Response. Use these words everywhere. |
| [docs/spec.md](docs/spec.md) | The rules, data, question types, API, websockets, CLI, configuration and file structure. |
| [docs/adr/](docs/adr/) | Why the big decisions went the way they did. |
| [src/storage/schema.sql](src/storage/schema.sql) | The database schema. |
| [data/config.example.toml](data/config.example.toml) | The configuration template. Runtime files in `data/` are gitignored. |
| `static/` | The web pages. |

## How we are working

Spec first, then tests, then code. Tests are written from the spec, through the API and the CLI, one area at a time. The implementation is then written to make them pass. If a test and the spec disagree, the spec is fixed first.

## Decisions so far

- SQLite is the source of truth. Redis only buffers live responses (ADR 0001).
- One session runs at a time (ADR 0003). Hosts never answer. Participants must be registered.
- Questions and polls exist only in the database and are created through JSON. No markdown (ADR 0004).
- The server controls itself over localhost HTTP. There is no pid file (ADR 0002).
- Email is the account key. Five question types, pluggable. Excel export dropped.
- One host per deployment, enforced by `create-host`. Scoring is optional (a question with a correct answer is scored) and separate from attendance.
- Accounts have a first and last name; people are listed by last name.
- The host's live view updates after every response, with an optional cap in the configuration.
- Starting a session opens its first question. Attendance counts responses only, under the rule copied into the session at start.
- Stopping the server never ends a session: the next `start` resumes it.
- Results are computed on demand from what is saved, never stored. Attendance divides by all the questions in the poll.
- Storage rules (SQLite settings, Redis contents, durability, recovery, failures, deletion) are in the spec's *Storage* section.
- Code layout: `api/` (thin HTTP) calls `logic/` (the rules) calls `storage/` (plumbing).

## Progress

- [x] Cleared the old prototype
- [x] Vocabulary, spec (first draft), four ADRs
- [x] Storage, Redis, recovery and failure rules
- [x] Schema, config template, file structure
- [x] Spec details needed before tests (below)
- [ ] Tests, then implementation (see build order)
- [ ] `static/` changes

## Where we left off

The database and storage side of the spec is settled (see *Storage* in the spec). The rest of the spec is now settled too: every API body, the websockets, question types, results, configuration, the CLI, the Redis keys and the test plan. Tests for steps 1 to 5 (skeleton, accounts, groups, polls, sessions) are written and fail until the code exists. All tests come before any code. Next: tests for results and the CSV exports, then the rest of the CLI, `simulate` and the seed data.

## To do

### 1. Finish the spec (before writing tests)

- [x] **API bodies.** Request and response JSON, status codes and error messages for every endpoint. Done: the error format, `/auth/*`, `/info`, groups, `/participants`, polls, sessions, results and server.
- [x] **Websocket messages.** The fields of `question`, `answer_ack`, `error`, `results`, `fingerprint_alert` and `session_ended`, and what the host's live `results` payload contains for each question type.
- [x] **Question types in detail.** Limits, definition errors, submission errors and tallies.
- [x] **Session lifecycle.** Preconditions for starting (poll exists, has questions, group exists, none running), what "next" does on the last question, what a reconnecting or late participant receives, and what ending does to an open question.
- [x] **Redis key names.** The exact keys and their encodings (the contents and rules are settled).
- [x] **Results.** The exact summary fields, how attendance is computed, the fingerprint report, and the CSV columns and file names.
- [x] **Accounts.** Email normalization, the rules for passwords and names, login error behavior (no revealing which accounts exist), and what happens to tokens on `reset`.
- [x] **Poll and group edits.** How duplicate, reorder, rename and assign work, and the rules when something is in use.
- [x] **Configuration.** Defaults, validation, and what happens when `config.toml` is missing or invalid.
- [x] **CLI behavior.** Arguments, output, exit codes, the confirmation on `reset`, and what the seed data contains (participants, groups, a sample poll in JSON).
- [x] **Test plan.** The test tooling (pytest, FastAPI's test client, fake Redis, a temporary database), and a list of cases per area.
- [x] **Dependencies.** Python 3.11+, `requirements.txt` and `requirements-dev.txt` (see *Tests* in the spec).

### 2. Tests, then code, in this order

1. Skeleton: config, database and schema, `start` serving `static/`
2. Accounts: register, login, tokens, roles, guards
3. Groups
4. Polls and questions, with the five types
5. Sessions with the Redis live path, the websockets and the flush
6. Results and the CSV exports
7. The rest of the CLI, `simulate`, and the seed data

### 3. `static/` changes

1. Rename the `user` role to `participant`, and "student" to "participant" in the text.
2. Drop the login call after registering, and list people by last name.
3. Switch to `/sessions/current/...` and `WS /ws/session/current[/host]`, and use `group_id`, `name` and `participant_url`.
4. Polls tab: a JSON box instead of the markdown box, showing the field-level errors.
5. Remove the Excel workbook button.
6. Add a basic groups screen.
7. Add a "stop server" button for the host.
8. Read the live `results` and `question` messages as now specified (`people`, `responded`, `connected`, `tally`; `order` options as `[{index, text}]`; `allowed`).

### 4. Later

Guest join by name. A results screen and a "reveal answer" button for participants. Editing the configuration from the web interface. Excel export. Login rate limiting. Attendance divided by the questions actually opened, for sessions ended early. A SQLite-only mode, to be tried in its own branch. A dedicated device-fingerprint library. A proper question builder in the host interface. Account changes (name, email, password) and what they mean for old results. Real schema migrations once there is data worth keeping. A clock check for the Pi, to be tested on the hardware.
