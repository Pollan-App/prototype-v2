# AGENTS.md

Pollan: a LAN polling server (FastAPI + SQLite + Redis) for a Raspberry Pi. Every build phase is done (`TODO.md`); work now is fixes and the speedups and deferred features (*Later, not now*) in `TODO.md`.

## Sources of truth

- `docs/spec.md` defines every behavior: status codes, messages, JSON shapes, ordering, close codes. Read the section for the area you are changing before touching it.
- `tests/` are written from the spec. **The spec wins, then the tests, then your code.** When a test and the spec disagree, stop and report it to the user; edit tests only when they ask.
- `GLOSSARY.md` names things. Use its words in code, messages and identifiers: participant (never user/student), host, poll, session, group, roster, submission, response.
- `docs/adr/` explains the big decisions. Reopening one needs the user's agreement.
- `src/storage/schema.sql` is the authoritative schema (`PRAGMA user_version = 1`, no migrations).

## Commands

```sh
.venv/bin/pytest                          # default run, excludes the real-Redis tests
.venv/bin/pytest tests/api/test_auth.py   # one area
.venv/bin/pytest -m redis                 # opt-in tests with a real redis-server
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

## Making changes

**Order of work.** A change in behavior starts in `docs/spec.md`, with the user's agreement, then gets tests written from the spec, then code. A change that keeps behavior (refactor, speedup) needs no spec edit, but the tests must stay untouched and green.

**Done means:**

- `.venv/bin/pytest` and `.venv/bin/pytest -m redis` both pass, with no new skips or `-k` exclusions. For `static/`, `node --check static/*.js` passes and the affected pages work by hand.
- New behavior has tests in `tests/api/`, `tests/logic/` or `tests/cli/`: one success case, plus one case per error the spec lists.
- The docs match: a new config key goes in `config.py`'s rules, `data/config.example.toml` and the spec's table; a CLI or setup change goes in `README.md`; deferred work goes in `TODO.md`; a new durable trap goes under *Gotchas* below.

**Reuse the canonical helper** instead of writing a near-copy:

- SQLite from async code: `api.accounts.in_db` (request handlers) or `storage.sqlite.run` (the live path). From sync code: `storage.sqlite.call`.
- Request parsing and guards: `read_json`, `signed_in`, `host_only` and `host_or_loopback` in `api/accounts.py`.
- Questions: `polls.questions()` gives `{question_id, position, type, prompt, data}`; `polls.definition()` gives the merged host view. Type behavior goes through `REGISTRY`.
- `now_iso()` and `sort_people()` from `logic/accounts.py`; `sessions.shared_devices()` for live and stored responses alike.
- Redis key names come only from `storage/keys.py` and always start with `PREFIX`, so `delete_all` covers them.

**Keep the event loop free and round trips few.** Async code never makes a blocking call (SQLite, files, argon2): it hands that work to a thread through the helpers above. Batch Redis calls in a pipeline, and pass `count=keys.SCAN_COUNT` to scans. Map Redis failures to `Unavailable` / `unavailable`, as `sessions._redis_errors` does.

**Keep modules small and direct.** When a module nears 1000 lines, turn it into a package with the same name, so its imports don't change. Delete code that nothing calls, and add a flag, option or abstraction only when something uses it now. Each module's docstring names the spec sections it implements; comments explain why, not what.

**Dependencies** are minimum versions in `requirements.txt` (server) or `requirements-dev.txt` (tests). The CLI talks HTTP with the standard library (`urllib`); `httpx2` is dev-only.

## Gotchas

- `start` gives the app a `redis.asyncio` client on a `BlockingConnectionPool`. redis-py's default async pool refuses the 101st concurrent connection, which a burst of answers or a "next" to every socket reaches; keep the blocking pool.
- Redis replies may be `bytes` or `str` depending on the client; read them through `keys.text()`.
- SQLite work from async code goes through one of two thread pools: `api.accounts.in_db` (FastAPI's, for requests, including slow argon2 sign-ins) or `storage.sqlite.run` (the live path: answers, the flush, session changes). Keep the live path off FastAPI's pool so sign-ins never stall answers.
- Whatever changes the running session (start, next, end, flush) holds `app.state.flush_lock`. Answers do not; they `WATCH` the state hash so nothing is written after a question closes.
- Behind nginx, every connection comes from 127.0.0.1, and the loopback check (`host_or_loopback`) depends on `create_app`'s `ProxyHeadersMiddleware` to see the real client from `X-Forwarded-For`. Keep it on, keep `trusted_hosts` to 127.0.0.1 only, and keep uvicorn's own `proxy_headers` off in `_serve` so there is one path, the one the tests use. Trusting any other address, or an nginx config without the header, lets anyone on the LAN end the session or stop the server.
- `start` uses the Redis already on `redis_port` and never stops it; only `start --start-redis` runs `redis-server` as a child. That child runs in its own process session so Ctrl+C reaches Pollan's final flush before Redis stops; `stop_redis` stops it. A `kill -9` of Pollan leaves it running.
- The app's startup (`resume_on_startup`) rebuilds or empties the live keys in Redis before uvicorn binds `port`. So `start` checks that no Pollan runs on `port`, and that `port` is free, before it serves; otherwise a second `start` would wipe a running session. Live keys aren't namespaced, so one Redis serves one data folder.
