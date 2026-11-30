# Implementation progress

Phases from [docs/implementation-plan.md](docs/implementation-plan.md). Tick a box only when the phase's test command passes and every earlier phase's command still passes.

- [x] 1. Skeleton: config, errors, SQLite, app, pages (`test_config.py`, `test_database.py`, `test_pages_and_info.py`)
- [x] 2. Accounts, tokens, guards, `create-host`, `reset`, `/server/stop` (`test_auth.py`, `test_accounts_cli.py`)
- [x] 3. Groups and participants (`test_groups.py`)
- [ ] 4. Polls and the five question types (`test_polls.py`, `test_question_definitions.py`)
- [ ] 5a. Sessions over HTTP, Redis live state, flush, resume (`test_sessions.py`, part of `test_live_storage.py`)
- [ ] 5b. Websockets, answers, device check, host live view (`test_live_*.py`, `test_server_stop.py`)
- [ ] 6. Results and CSVs (`test_results.py`)
- [ ] 7. The rest of the CLI, seed data, real Redis (`tests/cli/`, `pytest -m redis`)
- [ ] 8. `static/` changes (manual walkthrough)

Deferred work is listed in the spec under *Later, not now*.
