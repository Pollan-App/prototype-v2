# Implementation progress

Phases from [docs/implementation-plan.md](docs/implementation-plan.md). Tick a box only when the phase's test command passes and every earlier phase's command still passes.

- [x] 1. Skeleton: config, errors, SQLite, app, pages (`test_config.py`, `test_database.py`, `test_pages_and_info.py`)
- [x] 2. Accounts, tokens, guards, `create-host`, `reset`, `/server/stop` (`test_auth.py`, `test_accounts_cli.py`)
- [x] 3. Groups and participants (`test_groups.py`)
- [x] 4. Polls and the five question types (`test_polls.py`, `test_question_definitions.py`)
- [x] 5a. Sessions over HTTP, Redis live state, flush, resume (`test_sessions.py`, part of `test_live_storage.py`)
- [x] 5b. Websockets, answers, device check, host live view (`test_live_*.py`, `test_server_stop.py`)
- [x] 6. Results and CSVs (`test_results.py`)
- [x] 7. The rest of the CLI, seed data, real Redis (`tests/cli/`, `pytest -m redis`)
- [x] 8. `static/` changes (manual walkthrough)

## Speedups

Measure on the Pi first (a burst of 100–200 participants), then take these roughly in order.

Within the spec:

- [ ] Install `uvloop` and `httptools` (`uvicorn[standard]` in `requirements.txt`); uvicorn uses them automatically.
- [ ] Participant lobby: poll `GET /sessions/current` every 4–5 s instead of 2 s (each poll is a token check in SQLite).
- [ ] Host header pill: read `GET /sessions/current` instead of `GET /sessions`, which computes attendance for every session.
- [ ] Give the live path's default thread pool more workers at startup (a 4-core Pi gets 8).
- [ ] Host view: load the session, its frozen questions, the roster and names once per host socket, so each update reads only Redis.
- [ ] If the Pi still struggles, set `host_view_max_updates_per_second` (e.g. 5) in `config.toml`.
- [ ] `simulate` and `seed`: sign in and hash passwords in parallel (CLI only).

Need a spec decision first:

- [ ] Lower argon2's memory cost for faster sign-ins (the spec makes argon2's cost the only brake on password guessing).
- [ ] Re-check a socket's token from memory instead of SQLite on each answer (would miss logouts and `reset` until reconnect).

## Later, not now

Deferred features, moved out of the spec. Each one goes into `docs/spec.md` before it is built.

- [ ] Guest join by name only.
- [ ] A results screen and a "reveal answer" button for participants.
- [ ] Editing the configuration from the web interface.
- [ ] Dividing attendance by the questions actually opened, for sessions ended early.
- [ ] Excel export.
- [ ] Login rate limiting.
- [ ] A dedicated device-fingerprint library.
- [x] A proper question builder in the host interface (moved into the spec, *Changes `static/` needs* item 4).
- [ ] Account changes (name, email, password) and what they mean for old results.
- [ ] Real schema migrations once there is data worth keeping.
- [ ] A SQLite-only mode, to be tested in its own branch.
- [ ] A clock check for the Pi, to be tested on the hardware: it has no battery-backed clock, and with no internet it restarts at the time it was switched off, so an RTC module or a warning at `start` may be needed.

Network naming (DNS on the router) is handled outside this repo.
