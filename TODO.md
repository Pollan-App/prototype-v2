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

Deferred work is listed in the spec under *Later, not now*.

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
