# Pollan database mockup

> [!NOTE]
> This first commit is pretty vibe coded, little code was handwritten outside of planning documents and long conversations with claude. Further improvements and cleanups will follow suit. For now this serves as a rough draft.

## Purpose
Pollan is a classroom polling application: a host runs a poll, students answer from their own devices, and the host watches the results arrive live. This repository is a mockup of its **database side**, wrapped in a small web app so it can be demoed on real devices. It tests how answers flow through Redis (fast, live) into SQLite (permanent), and how the host sees live and final results.

The finished project will run locally on a Raspberry Pi behind a travel router, with no internet access. Nothing here depends on an outside service: the pages are plain HTML and JavaScript served by the app itself.

What the mockup demonstrates:

- uploading a poll from a markdown file,
- starting a session of that poll for a group,
- students answering from a phone or laptop browser over a websocket (or simulated students, from the terminal),
- the host's live view of answer counts,
- periodic saving from Redis to SQLite, and recovery after a crash or unplug,
- end-of-session results: counts per option, scores, absentees, fingerprint collisions, and results and attendance CSV exports and an Excel workbook (for any past session too).

## Installation and testing

Requirements: Python 3 and a Redis-compatible server (Redis or Valkey).

```
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt   # or requirements.txt to just run the app
pytest
```

`requirements.txt` lists what the app needs (`redis`, `starlette`, `uvicorn`, `websockets`, `xlsxwriter`); `requirements-dev.txt` adds the test tools (`fakeredis`, `httpx`, `openpyxl` to read the workbook back, `pytest`). The tests run without a server (they use `fakeredis`); only the `init`/`close` and `nuke` tests start a real one on port 6391 and are skipped if none is installed.

### Commands
Run them as `python pollan.py <command>`. For the demo, run `demo`, or `init`, `seed`, `upload` and `serve` in that order (see *Using the demo* below).

| Command | What it does |
|---|---|
| `demo [--host ADDR] [--port N]` | Shortcut for the four steps below: `init`, `seed`, `upload seed/sample_poll.md`, then `serve`. Safe to run again (steps already done are skipped). |
| `init` | Starts Redis in the background with the append-only file on (data and log in `redis-data/`). Does nothing if a server is already running there, and warns if that one has no append-only file. |
| `seed` | Loads `seed/users.sql` (fake users) and `seed/groups.sql` (groups CS492 with all 50 users, CS101 with users 0-4). Does nothing if users already exist. |
| `upload FILE.md [--creator EMAIL]` | Parses the md and saves the poll, e.g. `seed/sample_poll.md` saves "Test question". Errors if the file has no heading or a poll with that title exists. |
| `serve [--host ADDR] [--port N]` | Runs the web app and prints the two addresses (default `0.0.0.0:8000`, so phones on the network can reach it). Press **Ctrl+C** to stop it. Ends and flushes any session left running first. |
| `simulate [SESSION_ID] [--users N]` | Plays simulated students in a running session until it ends. |
| `start "TITLE" --group NAME` | Starts a session from the terminal (the host can also do this in the web app). |
| `sessions` | Lists every session. |
| `export SESSION_ID [--results] [--attendance] [--xlsx] [--out-dir DIR]` | Writes the CSVs of any session (both unless you pick one) to `exports/`. `--xlsx` writes the Excel workbook instead (on its own, or alongside whichever CSVs you pick). |
| `recover` | Ends sessions left running by a crash and flushes Redis, without starting the server. |
| `close [--force]` | Stops the local Redis server. Refuses while a session is running unless you pass `--force`. |
| `nuke [--yes]` | **Deletes everything** to start from zero: the SQLite file (and its `-wal`/`-shm`), every key in Redis, and `redis-data/`. Asks you to type `nuke` first unless `--yes`. Leaves `exports/` alone. Stop `serve` first. Run `demo` (or `init`, `seed` and `upload`) again afterwards. |

Global flags go before the command: `--db PATH` and `--redis-url URL`. Environment variables: `POLLAN_DB`, `POLLAN_REDIS`, `POLLAN_REDIS_DIR`, `POLLAN_FLUSH`, `POLLAN_EXPORTS`. The SQLite file defaults to `pollan.db`.

`init` and `close` run `redis-server` (or `valkey-server`) on the port in `--redis-url` and only manage a server on this machine. The append-only file is what keeps answers safe in a crash. You can also start Redis yourself with `redis-server --appendonly yes --appendfsync everysec`.

### Using the demo

After `serve` is running, in a browser:

- **Host:** `http://localhost:8000/host`, sign in as `host@gmail.com` / `67`. Pick the poll and a group, press *Start session*, and move through the questions with *Next question* / *End session*.
- **Students:** `http://<this machine's address>:8000/` (`serve` prints it) on phones or other tabs. Sign in as `0@gmail.com` / `0`, `1@gmail.com` / `1`, and so on up to 49. Students in a group see that group's session; everyone else just sees "waiting".
- **Simulated students**, from a second terminal, once a session is running: `python pollan.py simulate --users 30`. They follow the host's questions, answer at random times, and show up in the live view like real ones.

Start `serve` **before** starting a session: `serve` treats any session still marked running as left over from a crash and ends it. Use `CS101` (5 members) to see non-members being turned away; `CS492` contains every user.

When you are done: Ctrl+C stops `serve`, and `python pollan.py close` stops Redis. To wipe everything and test from zero: `python pollan.py nuke`, then `demo` again.

## Workflow

### The poll file

This is designed to be easily created with Obsidian.

```
# Test question                       <- the first heading is the poll's name
1. What is 2+2? #mcq_1                <- each numbered item is a question; a trailing #tag picks its type
	- [ ] 3                           <- checkbox lines are the options; [x] marks a correct one
	- [x] 4
2. Which are even? #mcq_m
	- [x] 2
	- [ ] 3
	- [x] 4
3. What's your name? #frq             <- no options: free response
4. What century are we on? #range     <- three bullets: min, max, correct (whole numbers)
	- 0
	- 30
	- 21
5. Order these, most to least efficient #order   <- nested numbered items, listed in the CORRECT order
	1. $O(1)$
	2. $O(\log n)$
	3. $O(n)$
```

| Tag | Type | Students | Grading |
|---|---|---|---|
| `#mcq_1` | `mcq` | pick **one** option | correct if the pick is any option marked `[x]` (several can be right); none marked = not scored |
| `#mcq_m` | `msq` | pick **all that apply** | correct only if the picks are exactly the `[x]` set |
| `#frq` | `frq` | type up to 512 characters | never scored |
| `#range` | `slider` | slide to a whole number from min to max | correct only on the exact value |
| `#order` | `order` | put the items in order (they arrive shuffled) | correct only for the exact order |

The tag goes at the very end of the question line and is removed from the prompt. Without a tag, checkbox options mean `#mcq_1` (`#mcq_m` if several are marked) and no options mean `#frq`; `#range` and `#order` always need their tag. A tag that does not match the lines under it (for example `#frq` with checkboxes, or `#range` without three numbers) is an error when you upload, naming the line.

### A session, step by step

1. **Upload.** The md becomes a reusable poll with ordered questions. LaTeX such as `$x^{2}$` is stored as raw text.
2. **Start.** Starting checks the poll and group exist and that the group has no running session. It creates a session, copies the group's members into Redis, and opens question 1.
3. **Students connect.** A student signs in and their page opens a websocket. If one of their groups has a running session they receive the open question (prompt and options only, never the correct answers); otherwise the page waits and picks the session up when it starts.
4. **Question loop.**
   - An answer is accepted only from a group member and only for the currently open question. It is written to Redis; sending another answer replaces the first (the last one wins). The page confirms each answer.
   - The host's page, pushed over its own websocket whenever something changes, shows a bar per option plus how many members have answered out of the total. For free-response questions it shows the latest responses instead.
   - Every 2 seconds the changed answers are saved to SQLite.
   - **Next question** flushes, closes the question, and opens the next; every student's page switches. On the last question the button is **Finish**.
5. **End.** **End session** (or finishing the last question) does a final flush, marks the session `ended`, and deletes the session's Redis keys. SQLite is then the only copy. Students see "session ended".
6. **Results.** Read from SQLite only:
   - per question, how many chose each option with the correct one marked (or the list of free-response answers),
   - per student, the score (graded multiple-choice only),
   - participation and the list of absentees,
   - fingerprint report: each student's fingerprints with counts, and any fingerprint seen under two different users,
   - **Export results**: one row per group member, one column per question, plus the score (`session_<id>.csv`),
   - **Export attendance**: one row per group member with `present` / `absent` (present = answered at least one question), how many questions they answered out of the questions asked, and the session id, poll, group and start time on every row so several sessions' files can be combined (`session_<id>_attendance.csv`).

   - **Export workbook**: one Excel file (`session_<id>.xlsx`) with the sheets `Summary`, `Results`, `Attendance` and one sheet per question named `Q1`, `Q2`, ... (the prompt, a count per option with the correct one highlighted, and each student's answer). Every cell is written as plain text or a number, never a formula, so a free-response answer such as `=1+1` stays text. The CSVs get the same protection a different way: text starting with `=`, `+`, `-` or `@` gets a leading apostrophe (which Excel hides), so it can't run as a formula when the file is opened. The side effect is that an answer like `-5` appears as `'-5` in the raw CSV.

   The host's page lists every past session; click one to see its results and download the CSVs or the workbook. `pollan.py export SESSION_ID` writes the same files from the terminal.

### If the app dies

Stopping `serve`, or unplugging the machine, ends nothing by itself. The next `serve` (or `pollan.py recover`) finds every session still marked `running`, flushes everything left in Redis to SQLite, marks it `ended`, and deletes its Redis keys. With AOF `everysec`, at most about a second of answers can be lost to a power cut.

## Stack

| Piece | Role |
|---|---|
| **Python** | `argparse` CLI, the session and live-answer logic, simulated students, results and exports. |
| **Starlette + uvicorn** | The web app: JSON endpoints plus websockets. |
| **xlsxwriter** | Writes the Excel export (pure Python, no other dependencies). |
| **Plain HTML/JS** | A student page and a host page in `pollan/static/`, no build step and no outside libraries (the router has no internet). |
| **Redis** | Live state: the open question, who may answer, the answers themselves, what still needs saving, logins, and the events that drive live updates. |
| **SQLite** | Permanent storage (foreign keys on, WAL mode). |
| **pytest + fakeredis** | The test suite. |

### SQLite schema

```
users(email, hashed_pass, first_name, last_name, role)
polls(poll_id, title, created_at, creator_email)
questions(question_id, poll_id, position, prompt, type, answers, correct)
groups(group_name, email)
sessions(session_id, poll_id, group_name, status, current_question_id, start_time, end_time)
session_questions(session_id, question_id, opened_at, closed_at)
answers(session_id, question_id, user_email, submission, timestamp, fingerprint)
```

`questions.type` is one of `mcq`, `msq`, `frq`, `slider`, `order`. A submission is a JSON list of option indexes (`mcq`/`msq`), `[value]` (`slider`), the item indexes in the student's order (`order`), or the raw text (`frq`).

The schema is only created if missing, so a `pollan.db` made before these types existed keeps the old `type` constraint: run `python pollan.py nuke` once, then `demo`.

The full DDL, with constraints, is in [pollan/schema.sql](pollan/schema.sql).

### Redis keys

| Key | Type | Holds |
|---|---|---|
| `session:{id}:state` | hash | status, current question id, the question as students receive it, and `correct` (host-only, never sent to students) |
| `session:{id}:members` | set | emails allowed to receive questions and answer |
| `session:{id}:q:{qid}:answers` | hash | email -> answer, timestamp, fingerprint |
| `session:{id}:dirty` | set | answers changed since the last flush |
| `session:{id}:events` | pub/sub | question changed, answer, ended: wakes the websocket handlers |
| `auth:{token}` | string | a login (email, role, name), expires after 12 hours |

### Web endpoints

| What it is| What it does |
|---|---|
| `GET /`, `GET /host` | The student and host pages. |
| `POST /api/login`, `GET /api/me` | Sign in with a seeded account and get a token. |
| `WS /ws/student?token=` | Server sends `waiting`, `question`, `ended` and `ack`; the student sends `answer`. |
| `WS /ws/host/{id}?token=` | Pushes the host's live view whenever it changes. |
| `GET /api/host/overview`, `POST /api/host/sessions` | Polls, groups and sessions; start a session. |
| `GET /api/host/sessions/{id}` (`/summary`, `/export/results`, `/export/attendance`), `POST .../next`, `POST .../end` | Run a session and read its results. |

### Code

```
pollan.py        CLI entry: init, close, seed, upload, serve, start, simulate, recover, sessions, export
pollan/          config, schema.sql, db, parser, polls, sessions, live (answers + host view), flush/flusher (Redis -> SQLite), keys (Redis key names), web/routes/sockets/hub/auth/context (the web app), static/ (pages),
                 redisctl (init/close), sim (simulated students), summary (results), exports (CSV and Excel)
tests/           pytest suite
seed/            sample_poll.md, users.sql (fake users), groups.sql
```

## Design choices

- **Poll vs. session.** A poll is the reusable question list from the md file. A session is one run of a poll for one group. This keeps results from different runs apart, so the same group can run the same poll again and sessions are told apart by `session_id` and `start_time`. A group can have only one running session.
- **Redis first, SQLite second.** Answers go to Redis so the live view is fast; SQLite gets them in batches. SQLite therefore lags Redis by up to about 2 seconds but is never ahead. The results and export endpoints flush a running session first.
- **Last answer wins.** A student can change their answer until the question closes. Each answer is stored once per `(session, question, user)` and replaced by upsert.
- **Only group members take part.** Membership is a Redis set filled at `start`, so the check never touches SQLite. A non-member is sent no question, and their answers are rejected and logged. Questions sent to students never include the correct answers; only the host's view does.
- **Late answers are rejected.** An answer for any question other than the open one is refused. Closing a question stops new answers first and flushes second, so nothing accepted is lost.
- **Counts come from the answers themselves.** The live bars are tallied from the answers hash instead of separate counters, so a changed answer cannot make them drift.
- **Live updates ride on Redis pub/sub.** Every change publishes an event; one listener thread turns events into wake-ups for the websocket handlers, which then read the current state. A burst of answers is coalesced into a few pushes, and students are only woken for question changes, not for each other's answers.
- **Safe flushing.** Changed entries are taken out of the dirty set before they are read, so an answer that arrives mid-flush is flushed on the next round. If the SQLite write fails, the entries go back in the dirty set. The final flush and crash recovery copy every answer in Redis, not just the dirty ones, in case the dirty set was lost.
- **Crash means force-end.** A session left running is ended on the next `serve` rather than resumed, after saving everything from Redis.
- **Five question types.** `mcq` (pick one) and `msq` (pick all that apply) have options and a `correct` list; `frq` (free response, up to 512 characters) has no correct answer and is never scored; `slider` stores `[min, max]` as its options and `[value]` as its answer (at most 100 apart); `order` stores its items in the correct order and `correct` as `[0, 1, ...]`. An `mcq`/`msq` with nothing marked is shown but not scored. The type is chosen by the `#tag` in the poll file, so a question labelled "choose one" can still have several right answers.
- **Question pills.** Every question shows an Obsidian-style pill (`#choose-one`, `#choose-all`, `#free-response`, `#slider`, `#ordering`) on the student and host pages, so it is clear how to answer.
- **Accessible inputs.** Sliders have a number box beside them (min on the left, max on the right); order blocks are dragged with a mouse or finger, with up/down buttons as the keyboard and screen-reader route.
- **Histogram for many choices.** The host sees horizontal bars for up to six answer choices and a column histogram (axes flipped) for more, which is what a slider produces.
- **Order questions are shuffled at runtime.** When the question opens, the server shuffles the items once (never leaving them solved) and sends each with its stored index; students answer with the list of indexes in their order, which is graded against `[0, 1, ...]`. Everyone sees the same shuffle.
- **Fingerprints per answer.** Each answer stores a fingerprint, and the report counts them per user. A collision means the same fingerprint under two different users, an estimate rather than proof. The student page computes a stand-in from the browser's properties and a canvas rendering (FingerprintJS itself would be vendored locally, since the router has no internet); two students signed in from the same browser therefore collide, which is an easy way to see the report work. Simulated students get a random number from 1 to 100.
- **Absent means no answers.** Absentees are the group's members with no answers in the session, using the group as it is now. A later membership change would change an old session's absentee list; a roster snapshot is left for later.
- **Fake accounts.** `@gmail.com` emails and placeholder passwords, compared as plain text; there is no real hashing, and tokens travel in the websocket URL. Fine for a demo on a private network, not beyond it.
- **Kept out for now:** see the TODOs at the end.

## Disclaimers

This is a rough demo of the database side, not a finished or secure product.

- **Mostly vibe coded.** Little of the code was handwritten; expect rough edges and cleanups.
- **Not secure.** Accounts are fake `@gmail.com` addresses with placeholder passwords compared as plain text (no hashing), tokens travel in the websocket URL, and there is no HTTPS. Only run it on a private network.
- **Fingerprints are a stand-in.** They come from browser properties and a canvas rendering, not FingerprintJS. Two students in the same browser collide, and a collision is an estimate, not proof of anything.
- **Can lose about a second of answers.** On a crash or power cut, Redis with AOF `everysec` can lose roughly the last second. Sessions left running are force-ended on the next `serve` or `recover`, not resumed.
- **Absentees use the current roster.** Changing a group's members changes the absentee list of old sessions.
- **One host, one machine.** No several hosts at once, and `init`, `close` and `nuke` only manage a Redis server on this machine.
- **Limited content.** No media on questions, no LaTeX rendering (stored as raw text), and free-response answers are never graded. Slider and order questions are all-or-nothing: no partial credit for being close.
- **`nuke` is irreversible.** It deletes the SQLite file and all Redis data with no backup. CSVs already in `exports/` are kept.
- **Tests are not exhaustive.** They use `fakeredis`, so real-Redis behaviour is only covered by the one `init`/`close` test.

## TODOs
Ideas for new versions:

- [ ] Real password hashing and tokens that don't travel in URLs (plus HTTPS if it ever leaves the private network).
- [ ] FingerprintJS vendored locally, replacing the stand-in fingerprint.
- [ ] Snapshot the group roster when a session starts, so old absentee lists don't change.
- [ ] Resume a session after a crash instead of force-ending it.
- [ ] Upload polls from the web app instead of the terminal.
- [ ] Media on questions and LaTeX rendering.
- [ ] Grading of free-response answers.
- [ ] Polls that don't need a group.
- [ ] Even more question types (matching, image answers)
- [ ] An Obsidian plugin to quickly make the polls and options for them
