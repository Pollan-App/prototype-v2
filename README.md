# Pollan

A LAN polling system for a Raspberry Pi behind a travel router with no internet. The host builds polls and runs them as sessions. Participants sign in on their own devices and answer. The host watches responses arrive live, then gets attendance, the responses and CSV exports.

**Status:** being rebuilt from scratch. The spec and tests are written; the backend is not. The old prototype lives in git history.

## Getting started

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest
```

Commands, build order and coding rules are in [AGENTS.md](AGENTS.md).

## Where things are

| Path | What it is |
|---|---|
| [AGENTS.md](AGENTS.md) | How to work on the code: commands, build order, architecture, conventions |
| [docs/spec.md](docs/spec.md) | What the system does, in full. Settles every disagreement |
| [GLOSSARY.md](GLOSSARY.md) | The vocabulary to use everywhere |
| [docs/adr/](docs/adr/) | Why the big decisions went the way they did |
| [docs/implementation-plan.md](docs/implementation-plan.md) | The build, phase by phase, with each phase's files, interfaces and test command |
| [TODO.md](TODO.md) | Which phases are done |
| [src/storage/schema.sql](src/storage/schema.sql) | The database schema |
| [data/config.example.toml](data/config.example.toml) | The configuration template |
| `static/` | The web pages; the changes they need are in the spec's *Changes `static/` needs* |

## Progress

The build is tracked in [TODO.md](TODO.md), phase by phase, following [docs/implementation-plan.md](docs/implementation-plan.md). Deferred work is listed in the spec under *Later, not now*.
