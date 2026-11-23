# Pollan

A LAN polling system for a Raspberry Pi behind a travel router with no internet. The host builds polls and runs them as sessions. Participants sign in on their own devices and answer. The host watches responses arrive live, then gets scores, attendance and CSV exports.

**Status: being rebuilt from scratch.** There is no backend code yet. The old prototype is gone from the working tree and remains in git history. Only `static/` (the web pages) carries over, and it needs a few changes (see below).

## Where things are

| Object of the project| Description |
|---|---|
| [GLOSSARY.md](GLOSSARY.md) | The vocabulary: Host, Participant, Poll, Question, Session, Group, Response. Use these words everywhere. |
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
- Results are computed on demand from what is saved, never stored. Attendance divides by all the questions in the poll.
- Storage rules (SQLite settings, Redis contents, durability, recovery, failures, deletion) are in the spec's *Storage* section.
- Code layout: `api/` (thin HTTP) calls `logic/` (the rules) calls `storage/` (plumbing).

## Progress

- [x] Cleared the old prototype
- [x] Vocabulary, spec (first draft), four ADRs
- [x] Storage, Redis, recovery and failure rules
- [x] Schema, config template, file structure
- [ ] Spec details needed before tests (below)
- [ ] Tests, then implementation (see build order)
- [ ] `static/` changes

## Where we left off

The database and storage side of the spec is settled (see *Storage* in the spec). Next session: write the API request and response bodies, starting with `/auth/*` (the first slice), then the remaining items in section 1 below. After that, tests from the spec, then code.

## To do

### 1. Finish the spec (before writing tests)

- [ ] **API bodies.** Request and response JSON, status codes and error messages for every endpoint. The spec has only the endpoint list so far, and this is the biggest gap.
- [ ] **Websocket messages.** The fields of `question`, `answer_ack`, `error`, `results`, `fingerprint_alert` and `session_ended`, and what the host's live `results` payload contains for each question type.
- [ ] **Question types in detail.** The submission format and the tally output of each type, the limits (text length, option count, slider range, poll size), and the validation errors a bad definition produces.
- [ ] **Session lifecycle.** Preconditions for starting (poll exists, has questions, group exists, none running), what "next" does on the last question, what a reconnecting or late participant receives, and what ending does to an open question.
- [ ] **Redis key names.** The exact keys and their encodings (the contents and rules are settled).
- [ ] **Results.** The exact summary fields, how score and attendance are computed, the fingerprint report, and the CSV columns and file names.
- [ ] **Accounts.** Email normalization, the rules for passwords and display names, login error behavior (no revealing which accounts exist), and what happens to tokens on `reset`.
- [ ] **Poll and group edits.** How duplicate, reorder, rename and assign work, and the rules when something is in use.
- [ ] **Configuration.** Defaults, validation, and what happens when `config.toml` is missing or invalid.
- [ ] **CLI behavior.** Arguments, output, exit codes, the confirmation on `reset`, and what the seed data contains (participants, groups, a sample poll in JSON).
- [ ] **Test plan.** The test tooling (pytest, FastAPI's test client, fake Redis, a temporary database), and a list of cases per area.
- [ ] **Dependencies.** Update `requirements*.txt` and settle the Python version.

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
2. Use a single `display_name` instead of `first_name` and `last_name`.
3. Switch to `/sessions/current/...` and `WS /ws/session/current[/host]`, and use `group_id`.
4. Polls tab: a JSON box instead of the markdown box, showing the field-level errors.
5. Remove the Excel workbook button.
6. Add a basic groups screen.
7. Add a "stop server" button for the host.

### 4. Later

Guest join by name. A results screen and a "reveal answer" button for participants. Editing the configuration from the web interface. Excel export. Attendance divided by the questions actually opened, for sessions ended early. A SQLite-only mode, to be tried in its own branch. A dedicated device-fingerprint library. A proper question builder in the host interface. Account changes (name, email, password) and what they mean for old results. Real schema migrations once there is data worth keeping.
