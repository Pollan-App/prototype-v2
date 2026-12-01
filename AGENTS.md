# AGENTS.md

Pollan: a LAN polling server (FastAPI + SQLite + Redis) for a Raspberry Pi. Every build phase is done (`TODO.md`); work now is fixes, the speedups in `TODO.md`, and the spec's *Later, not now*.

## Sources of truth

- `docs/spec.md` defines every behavior: status codes, messages, JSON shapes, ordering, close codes. Read the section for the area you are changing before touching it.
- `tests/` are written from the spec. **The spec wins, then the tests, then your code.** When a test and the spec disagree, stop and report it to the user; edit tests only when they ask.
- `GLOSSARY.md` names things. Use its words in code, messages and identifiers: participant (never user/student), host, poll, session, group, roster, submission, response.
- `docs/adr/` explains the big decisions. Reopening one needs the user's agreement.
- `src/storage/schema.sql` is the authoritative schema (`PRAGMA user_version = 1`, no migrations).

## Commands

```sh
.venv/bin/pytest                          # default run, excludes the real-Redis test
.venv/bin/pytest tests/api/test_auth.py   # one area
.venv/bin/pytest -m redis                 # opt-in test with a real redis-server
.venv/bin/python -m src <command>         # the CLI: start, seed, reset, create-host, simulate, end-session, end-server
```

Python 3.11+ (`tomllib` for config). Dependencies are minimum versions in `requirements*.txt`; add new ones there. `static/` has no tests: run `node --check static/*.js` and walk through the pages by hand (`README.md` has the demo setup).

## Architecture boundaries

Layout is in the spec's *File structure*; keep to it.

- `api/` → `logic/` → `storage/`, one direction only. `api/` parses requests and shapes responses; every rule lives in `logic/`. `logic/` never imports FastAPI.
- Inside `logic/`: `accounts` → `polls` → `sessions` → `results`; a module imports only from earlier ones. `logic/questions/` imports nothing from `logic/`.
- SQL lives in `logic/` modules. `storage/` is plumbing only: connections, schema, Redis process, key names (`keys.py`), flush.
- A question type is one class in `logic/questions/` registered in the registry, with `validate`, `grade`, `tally`, `public_view`. Type-specific behavior lives only there; type-specific fields live only in the `data` JSON column.
- The CLI calls `logic/` directly, except `end-session`, `end-server` and `simulate`, which go through HTTP on `127.0.0.1:<port>`.

## Test seams

The tests import exactly these names; their signatures are fixed by the spec's *Tests* section:
`src.config.load_config`, `src.errors.ConfigError`, `src.errors.SchemaVersionError`, `src.api.app.create_app(config, data_dir, redis)`, `src.storage.sqlite.connect`, `src.cli.main(argv) -> int`, `app.state.request_stop`. Everything else is reached through HTTP, websockets and the CLI, so internal names are yours to choose.

- `create_app` receives an **async** Redis client (fakeredis in tests); use `redis.asyncio` APIs throughout and never construct a client inside the app.
- The data folder comes from the `data_dir` argument, or `POLLAN_DATA_DIR` in the CLI. Never hardcode `data/`.
- The CLI reads passwords with `getpass.getpass` and confirmations with `input`, looked up at call time (`getpass.getpass(...)`, not `from getpass import getpass`) so tests can patch them.
- Tests make Redis fail with `redis_server.connected = False`; catch Redis connection errors and map them to the spec's `unavailable` / 503 behavior.

## Conventions that tests check everywhere

- Every HTTP error is `{"error": "<sentence>", "field": "<input>"}` with `field` only when one input is at fault. Override FastAPI's 422 handler and unknown-route 404 to use it.
- Timestamps come from the server: UTC ISO 8601 with milliseconds and `Z`.
- People are sorted by last name, then first name, ignoring case; the host sees email beside every name.
- JSON integers are strict: `1.5`, `"1"` and `true` are not whole numbers (check `type(x) is int`).
- Responses are stored raw and graded only when tallies, the host view or results are built. Results are computed on demand, never stored.
- Correct answers, passwords, hashes and raw fingerprints never reach participants or any response body that the spec does not list them in.

## Gotchas

- `start` gives the app a `redis.asyncio` client on a `BlockingConnectionPool`. redis-py's default async pool refuses the 101st concurrent connection, which a burst of answers or a "next" to every socket reaches; keep the blocking pool.
- Redis replies may be `bytes` or `str` depending on the client; read them through `keys.text()`.
- SQLite work from async code goes through one of two thread pools: `api.accounts.in_db` (FastAPI's, for requests, including slow argon2 sign-ins) or `storage.sqlite.run` (the live path: answers, the flush, session changes). Keep the live path off FastAPI's pool so sign-ins never stall answers.
- Whatever changes the running session (start, next, end, flush) holds `app.state.flush_lock`. Answers do not; they `WATCH` the state hash so nothing is written after a question closes.
- `redis-server` runs in its own process session so Ctrl+C reaches Pollan's final flush before Redis stops; `stop_redis` stops it. A `kill -9` of Pollan leaves Redis running.
