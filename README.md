# Pollan

A LAN polling system for a Raspberry Pi behind a travel router with no internet. The host builds polls and runs them as sessions. Participants sign in on their own devices and answer. The host watches responses arrive live, then gets attendance, the responses and CSV exports.

**Status:** working prototype. Every phase of the build is done and the test suite passes; open work is in [TODO.md](TODO.md).

## Running Pollan

You need Python 3.11+ and Redis. `start` uses the Redis already running on `127.0.0.1:6391` (`redis_port`), for example one run as a system service with append-only mode on. Or, with `redis-server` on your `PATH`, `start --start-redis` runs Redis itself and stops it when Pollan stops. One Redis serves one data folder: give each Pollan setup its own `redis_port`. `start` refuses when Pollan is already running on `port`.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt     # or requirements.txt to only run the server

.venv/bin/python -m src reset --yes               # empty database (refused while the server runs)
.venv/bin/python -m src create-host host@example.test --first Hal --last Host   # asks for the password twice
.venv/bin/python -m src seed                      # demo participants, two groups and a sample poll
.venv/bin/python -m src start --start-redis       # Ctrl+C stops it; a running session resumes next start
                                                  # (drop --start-redis when Redis already runs)
```

Run `create-host` before `seed`: the sample poll is only created once a host exists.

| What | Where |
|---|---|
| Participant page | (`start` prints the LAN address) |
| Host page | `http://127.0.0.1:8000/host` |
| Redis | `127.0.0.1:6391`; with `--start-redis`, data in `data/redis/` |

Both pages have an Auto / Light / Dark switch in the top bar. Each browser remembers its own choice, and Auto follows the device's setting.

The host page has a **Presenter mode** button in the top bar for sharing your screen with participants (`P` toggles it, `Esc` leaves it). It shows no names, emails, roster, device warnings or attendance figures; bars show percentages, and the type is bigger. Each browser remembers it. It only changes what is drawn: the page still receives everything.

Written answers (free response and fill in the blank) show as a **Word cloud**, a **List** of the newest 500 with who wrote each, or **Both**, live and in the summary. Each browser remembers the choice. In presenter mode the list shows the answers without names.

The **Polls** tab makes polls with a **Builder**, a form for every question type, or as **JSON**. The builder keeps its draft in the browser until you start a new poll. If the server refuses the poll, the builder shows why beside the box at fault. A poll that has been run can't change: **Edit a copy in the builder** copies it and edits the copy.

In a fill-in-the-blank question, participants type into a box where each blank sits in the prompt. For a scored one the host sees, after **Show answer** (and always in the summary), one bar per blank with the share who got it right, the accepted spellings (live only), and each answer's credit in the list.

**Configuration.** `start` runs on the defaults until you `cp data/config.example.toml data/config.toml` and edit it; the template lists every key. The data folder (`pollan.db`, `redis/`, `config.toml`) is `data/`, or `POLLAN_DATA_DIR` when set.

**Demo.** `seed` creates `p01@example.test` to `p30@example.test`, all with password `pollan-demo`. Start a session from the host page, then, in another terminal:

```sh
.venv/bin/python -m src simulate --participants 5   # 1 to 30 (default 20); answers until the session ends
.venv/bin/python -m src end-session                 # ends the running session, keeps the server up
.venv/bin/python -m src end-server                  # stops the server, and Redis if --start-redis started it
```

## Running behind nginx

On the Pi, dnsmasq points `pollan.com` at the Pi, nginx listens on port 80 and forwards to Pollan on `127.0.0.1:8000`, and systemd runs Pollan. The files for all three are in [Pollan-App/pollan-install](https://github.com/Pollan-App/pollan-install).

- **nginx must send `proxy_set_header X-Forwarded-For $remote_addr;`** in every location, `/ws/` included. Pollan trusts that header only from 127.0.0.1, and uses it to tell the CLI on the Pi (which may end the session and stop the server without signing in) from everyone else. Without it, every device on the network counts as local.
- `data/config.toml` sets `host = "127.0.0.1"`, so Pollan cannot be reached around nginx, `port = 8000` to match nginx, and `public_url = "http://pollan.com/"`, the address participants are shown.
- systemd runs `.venv/bin/python -m src start --start-redis` from the repo folder, so everything stays in the repo's `data/`. Pollan then runs its own Redis, with append-only mode on and its data in `data/redis/`, so `redis-server` must be on the `PATH`; the distribution's own Redis service is not needed.

## Testing

```sh
.venv/bin/pytest            # the default suite, with fake Redis
.venv/bin/pytest -m redis   # the opt-in tests that run `start` with a real redis-server
```

Commands, architecture and coding rules are in [AGENTS.md](AGENTS.md).

## Where things are

| Path | What it is |
|---|---|
| [AGENTS.md](AGENTS.md) | How to work on the code: commands, architecture, conventions |
| [docs/spec.md](docs/spec.md) | What the system does, in full. Settles every disagreement |
| [GLOSSARY.md](GLOSSARY.md) | The vocabulary to use everywhere |
| [docs/adr/](docs/adr/) | Why the big decisions went the way they did |
| [docs/implementation-plan.md](docs/implementation-plan.md) | How the build was done, phase by phase (historical) |
| [TODO.md](TODO.md) | Build progress and open work |
| [src/](src/) | The server: `api/` (HTTP and websockets), `logic/` (the rules), `storage/` (SQLite and Redis plumbing), `cli.py` |
| [src/storage/schema.sql](src/storage/schema.sql) | The database schema |
| [static/](static/) | The participant and host pages |
| [seed/](seed/) | Demo participants, groups and poll, loaded by `seed` |
| [data/config.example.toml](data/config.example.toml) | The configuration template and its defaults |

## Progress

All build phases in [TODO.md](TODO.md) are complete. Planned speedups and deferred features (*Later, not now*) are listed there too.
