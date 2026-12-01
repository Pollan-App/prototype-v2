# Pollan database mockup

> [!NOTE]
> This is a heavily AI-assisted draft representative of what we want to see the final product be like, not a finished product. See [IMPLEMENTATION.md](IMPLEMENTATION.md) for implementation details.

## Purpose
Pollan is a classroom polling application: a host runs a poll, students answer from their own devices, and the host watches the results arrive live. This repository is a mockup of its **database side**, wrapped in a small web app so it can be demoed on real devices. The `combining-designs` branch brings in the other two prototypes: the look of the pages comes from *front-end-prototypes*, and the endpoints, websocket protocol and security from *backend-prototype1* (see [IMPLEMENTATION.md](IMPLEMENTATION.md)). It tests how answers flow through Redis (fast, live) into SQLite (permanent), and how the host sees live and final results.

The finished project will run locally on a Raspberry Pi behind a travel router, with no internet access. Nothing here depends on an outside service: the pages are plain HTML and JavaScript served by the app itself, and the font (Instrument Sans, SIL Open Font License) is stored in `pollan/static/fonts/`.

What the mockup demonstrates:

- making a poll in the host page with the poll builder, or uploading one from a markdown file (in the host page or the terminal),
- starting a session of that poll for a group, or open to everyone signed in,
- students answering from a phone or laptop browser over a websocket (or simulated students, from the terminal),
- the host's live view of answer counts, who has answered, free-response and fill-in-the-blank answers as a word cloud and/or a list, and shared-device alerts,
- a presenter mode that hides every student name and shows percentages, for projecting the results,
- a light, dark or match-the-device theme on both pages,
- periodic saving from Redis to SQLite, and sessions that carry on after a crash or unplug,
- end-of-session results: counts per option, scores, absentees, fingerprint collisions, and results and attendance CSV exports and an Excel workbook (for any past session too).

## Installation and testing

Prereqs: Python 3 and a Redis-compatible server (Redis or Valkey).

```
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt   # or requirements.txt to just run the app
pytest
```

`requirements.txt` lists what the app needs (`argon2-cffi`, `redis`, `starlette`, `uvicorn`, `websockets`, `xlsxwriter`); `requirements-dev.txt` adds the test tools (`fakeredis`, `httpx`, `openpyxl` to read the workbook back, `pytest`). The tests run without a server (they use `fakeredis`); only the `init`/`close` and `nuke` tests start a real one on port 6391 and are skipped if none is installed.

### Commands
Run them as `python pollan.py <command>`; `python pollan.py <command> --help` lists a command's options. For the demo, run `demo`, or `init`, `seed`, `upload` and `serve` in that order (see *Using the demo* below).

> [!IMPORTANT]
> A `pollan.db` made before this branch has the old schema and plain-text passwords, so nobody can sign in. Run `python pollan.py nuke` once, then `demo`.

| Command                                                 | What it does                                                                                                                                                                                                                                        |
| ------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `demo`                                                  | Does `init`, `seed`, `upload seed/sample_poll.md` and `serve`, skipping steps already done.                                                                                                                                                         |
| `nuke [--yes]`                                          | **Deletes everything** to start from zero: the SQLite file (and its `-wal`/`-shm`), every key in Redis, and `redis-data/`. It asks you to type `nuke` first unless `--yes`, and leaves `exports/` alone. Stop `serve` first, then run `demo` again. |
|                                                         |                                                                                                                                                                                                                                                     |
| `init`                                                  | Starts Redis in the background with the append-only file on (data and log in `redis-data/`). Does nothing if a server is already running there, and warns if that one has no append-only file.                                                      |
| `close`                                                 | Stops Redis. Refuses while a session is running unless you pass `--force`.                                                                                                                                                                          |
| `recover`                                               | Force-ends sessions left running by a crash and flushes Redis, without starting the server (`serve` resumes them instead).                                                                                                                          |
| `serve`                                                 | Runs the web app and prints the two addresses (default `0.0.0.0:8000`, so phones on the network can reach it). Ctrl+C stops it. A session left running by a crash carries on (see *If the app dies*).                                              |
|                                                         |                                                                                                                                                                                                                                                     |
| `start "TITLE" [--group NAME]`                          | Starts a session from the terminal (the host can also do this in the web app). Without `--group` it is open to every signed-in user.                                                                                                                |
| `simulate [SESSION_ID] [--users N]`                     | Plays simulated students in a session until it ends.                                                                                                                                                                                                |
| `seed`                                                  | Loads the fake users and groups from `seed/` (groups `CS492` with all 50 users, `CS101` with users 0-4). Does nothing if users already exist.                                                                                                       |
| `upload FILE.md`                                        | Parses the md and saves the poll. Errors if the file has no heading or a poll with that title exists.                                                                                                                                               |
| `sessions`                                              | Lists every session.                                                                                                                                                                                                                                |
| `export SESSION_ID [--results] [--attendance] [--xlsx]` | Writes a session's files to `exports/` (both CSVs unless you pick; `--xlsx` is the Excel workbook).                                                                                                                                                 |

Global flags go before the command: `--db PATH` and `--redis-url URL`. Environment variables: `POLLAN_DB`, `POLLAN_REDIS`, `POLLAN_REDIS_DIR`, `POLLAN_FLUSH`, `POLLAN_EXPORTS`, `POLLAN_EMAIL_DOMAIN` (who may register, default `stevens.edu`) and `POLLAN_FINGERPRINT_POLICY` (`alert`, the default, or `block`). The SQLite file defaults to `pollan.db`.

`init` and `close` run `redis-server` (or `valkey-server`) on the port in `--redis-url` and only manage a server on this machine. The append-only file is what keeps answers safe in a crash. You can also start Redis yourself with `redis-server --appendonly yes --appendfsync everysec`.

### Using the demo

After `serve` is running, in a browser:

- **Host:** `http://localhost:8000/host`, sign in as `host@gmail.com` / `67`. The tabs are *Run session* (pick a class, or *Open to everyone*, and a poll, then *Start poll*; move on with *Next question*, and finish with *End session*), *Polls* (*Build in the app*, or *Upload Markdown*: paste a poll file, *Check and save*), *Results* (every session's summary) and *Export* (the files of any session). *Show answer* reveals the correct bars (and, for fill in the blank, the accepted answers and a tick or cross on each answer), so they stay hidden while the screen is projected.
- **Poll builder** (*Polls* tab, *Build in the app*): give the poll a title, add questions of any type, tick the correct options, then *Save poll*. For a fill-in-the-blank question type `___` where each blank goes (or press *Insert blank*) and list what is accepted for each. Your draft is kept in the browser until you save it, *Copy* duplicates a question, and clicking a saved poll offers *Edit a copy in the builder* (a saved poll itself cannot be edited yet).
- **Presenter mode** (button on the live view and the results page, or press `P`; `Esc` leaves it): the roster, the names under written answers, shared-device warnings, attendance and the student table are all left out, bars show percentages, and the type gets bigger. It only changes what is drawn on the host's screen: the page is still sent the names, so shared-device warnings are waiting in *Results* afterwards.
- **Written answers** (free response and fill in the blank) can be shown as a *Word cloud*, a *List* (every answer, newest first) or *Both*.
- **Theme:** *Auto / Light / Dark* in the top bar of both pages (Auto follows the device); the choice is remembered in the browser.
- **Students:** `http://<this machine's address>:8000/` (`serve` prints it, and the host page shows it) on phones or other tabs. Sign in as `0@gmail.com` / `0`, `1@gmail.com` / `1`, and so on up to 49, or *Create an account* with an `@stevens.edu` email (a new account is in no group, so it only sees open sessions). Students in a group see that group's session; everyone else waits.
- **Simulated students**, from a second terminal, once a session is running: `python pollan.py simulate --users 30`. They follow the host's questions, answer at random times, and show up in the live view like real ones.

Use `CS101` (5 members) to see non-members being turned away; `CS492` contains every user. The simulated students share 100 fake devices, so the host page soon shows *Shared device detected*; two students signed in from the same browser trigger it too.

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
| `#fib` | `fib` | type a short text into each blank (`___`) of the question | correct only if every blank matches one of its accepted answers (ignoring capitals and extra spaces); no answer lines = not scored |

The tag goes at the very end of the question line and is removed from the prompt. Without a tag, checkbox options mean `#mcq_1` (`#mcq_m` if several are marked) and no options mean `#frq`; `#range`, `#order` and `#fib` always need their tag. A tag that does not match the lines under it (for example `#frq` with checkboxes, or `#range` without three numbers) is an error when you upload, naming the line.

A fill-in-the-blank question marks each blank with three or more underscores and lists what is accepted for each blank, in order, as plain bullets, with `|` between alternatives:

```
6. A ____ is last in, first out and a ____ is first in, first out. #fib
	- stack
	- queue | line
```

There must be one bullet per blank (or none at all, to collect answers without scoring), and blanks inside a code block count too (`for i in ___(3):`). Students see the blanks numbered and get one box for each.

A prompt can go on over more lines, and can include a fenced code block (```` ``` ```` or `~~~`, shown as code and never as LaTeX), as long as it all comes before the question's options:

````
1. What does this print? #mcq_1
	```python
	for i in range(3):
	    print(i)
	```
	- [x] 0 1 2
	- [ ] 1 2 3
````

### A session, step by step

1. **Upload.** The md becomes a reusable poll with ordered questions. LaTeX such as `$x^{2}$` is stored as raw text.
2. **Start.** Starting checks the poll and group exist and that the group has no running session. It creates a session, copies the group's members into Redis, and opens question 1.
3. **Students connect.** A student signs in; their page asks `GET /sessions/current` every 2 seconds until one of their groups (or an open session) is running, then opens that session's websocket and signs in on it with its first message, sending a device fingerprint. They receive the open question (prompt and options only, never the correct answers). If the device was already seen as another student in this session, the host gets an alert (or, with `POLLAN_FINGERPRINT_POLICY=block`, the second student is refused).
4. **Question loop.**
   - An answer is accepted only from a group member and only for the currently open question. It is written to Redis; sending another answer replaces the first (the last one wins). The page confirms each answer.
   - The host's page, pushed over its own websocket whenever something changes (at most 4 times a second), shows a bar per option, how many members have answered out of the total, and who has. For free-response questions it shows a word cloud and the latest responses instead.
   - Every 2 seconds the changed answers are saved to SQLite.
   - **Next question** flushes, closes the question, and opens the next; every student's page switches. The last question has no next: the host presses **End session**.
5. **End.** **End session** does a final flush, marks the session `ended`, and deletes the session's Redis keys. SQLite is then the only copy. Students see "session ended".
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

Stopping `serve`, or unplugging the machine, ends nothing by itself. The next `serve` resumes every session still marked `running`: students' pages reconnect by themselves, and the host's *Run session* tab lists the session under *Running now* to continue or end. If Redis lost the session too, it is rebuilt from SQLite: the open question, the group, and every answer that had been flushed. With AOF `everysec`, at most about a second of answers can be lost to a power cut (up to 2 seconds if Redis itself lost its data). `pollan.py recover` instead flushes and ends those sessions without starting the server.

## Stack

| Piece | Role |
|---|---|
| **Python** | `argparse` CLI, the session and live-answer logic, simulated students, results and exports. |
| **argon2-cffi** | Password hashing. |
| **Starlette + uvicorn** | The web app: JSON endpoints plus websockets. |
| **xlsxwriter** | Writes the Excel export (pure Python, no other dependencies). |
| **Plain HTML/JS** | A student page and a host page in `pollan/static/`, no build step and no outside libraries (the router has no internet). Light and dark themes follow the device setting unless the user picks one. |
| **Redis** | Live state: the open question, who may answer, the answers themselves, what still needs saving, devices seen, and the events that drive live updates. |
| **SQLite** | Permanent storage (foreign keys on, WAL mode), including logins. |
| **pytest + fakeredis** | The test suite. |

For how the code is organised, how Redis is used, the database schema, the web endpoints and the websocket protocol, see [IMPLEMENTATION.md](IMPLEMENTATION.md).

## Design choices

- **Poll vs. session.** A poll is the reusable question list from the md file. A session is one run of a poll for one group. This keeps results from different runs apart, so the same group can run the same poll again and sessions are told apart by `session_id` and `start_time`. A group can have only one running session.
- **Redis first, SQLite second.** Answers go to Redis so the live view is fast; SQLite gets them in batches. SQLite therefore lags Redis by up to about 2 seconds but is never ahead. The results and export endpoints flush a running session first.
- **Last answer wins.** A student can change their answer until the question closes. Each answer is stored once per `(session, question, user)` and replaced by upsert.
- **Only group members take part.** Membership is a Redis set filled at `start`, so the check never touches SQLite. A session started without a group is open to every signed-in user; its roster is whoever took part, so it has no absentees. A non-member is sent no question, and their answers are rejected and logged. Questions sent to students never include the correct answers; only the host's view does.
- **Late answers are rejected.** An answer for any question other than the open one is refused. Closing a question stops new answers first and flushes second, so nothing accepted is lost.
- **Counts come from the answers themselves.** The live bars are tallied from the answers hash instead of separate counters, so a changed answer cannot make them drift.
- **Live updates ride on Redis pub/sub.** Every change publishes an event; one listener thread turns events into wake-ups for the websocket handlers, which then read the current state. A burst of answers is coalesced into a few pushes, and students are only woken for question changes, not for each other's answers.
- **Safe flushing.** Changed entries are taken out of the dirty set before they are read, so an answer that arrives mid-flush is flushed on the next round. If the SQLite write fails, the entries go back in the dirty set. The final flush and crash recovery copy every answer in Redis, not just the dirty ones, in case the dirty set was lost.
- **A crash doesn't end a session.** A session left running carries on at the next `serve`, rebuilt from SQLite if Redis lost it. `recover` is the way to force-end instead.
- **The last question has no "next".** Both prototypes agree: `next` on the last question is refused (409), and the host ends the session.
- **Six question types.** `mcq` (pick one) and `msq` (pick all that apply) have options and a `correct` list; `frq` (free response, up to 512 characters) has no correct answer and is never scored; `fib` (fill in the blank) keeps no options and stores the accepted spellings of each blank in `correct` (`[["stack"], ["queue", "line"]]`, `[]` = not scored), and a student's answer is one text per blank; `slider` stores `[min, max]` as its options and `[value]` as its answer (at most 100 apart); `order` stores its items in the correct order and `correct` as `[0, 1, ...]`. An `mcq`/`msq` with nothing marked is shown but not scored. The type is chosen by the `#tag` in the poll file, so a question labelled "choose one" can still have several right answers.
- **Question pills.** Every question shows an Obsidian-style pill (`#choose-one`, `#choose-all`, `#free-response`, `#slider`, `#ordering`, `#fill-in-the-blank`) on the student and host pages, so it is clear how to answer.
- **Accessible inputs.** Sliders have a number box beside them (min on the left, max on the right); order blocks are dragged with a mouse or finger, with up/down buttons as the keyboard and screen-reader route.
- **Histogram for many choices.** The host sees horizontal bars for up to six answer choices and a column histogram (axes flipped) for more, which is what a slider produces.
- **Order questions are shuffled at runtime.** When the question opens, the server shuffles the items once (never leaving them solved) and sends each with its stored index; students answer with the list of indexes in their order, which is graded against `[0, 1, ...]`. Everyone sees the same shuffle.
- **Fingerprints per answer.** Each answer stores a fingerprint, and the report counts them per user, and lists students who used several devices. While the session runs, the host is alerted as soon as one device appears as a second student. A collision means the same fingerprint under two different users, an estimate rather than proof. The student page computes a stand-in from the browser's properties and a canvas rendering (FingerprintJS itself would be vendored locally, since the router has no internet); two students signed in from the same browser therefore collide, which is an easy way to see the report work. Simulated students get a random number from 1 to 100.
- **Absent means no answers.** Absentees are the group's members with no answers in the session, using the group as it is now. A later membership change would change an old session's absentee list; a roster snapshot is left for later.
- **Accounts.** Passwords are hashed with argon2, and only a SHA-256 of each login token is stored (a copied database can't be used to sign in). Signing out deletes the token and closes its websockets. Tokens are sent as the websocket's first message, never in a URL, since URLs end up in logs. The seeded demo accounts keep their short `@gmail.com` passwords (`seed` hashes them); registering needs an email in `POLLAN_EMAIL_DOMAIN` and 8 characters or more.
- **Fill in the blank is graded leniently but exactly.** Capitals and extra spaces don't matter, but spelling does: list every spelling you want to accept (`queue | line`). It is all-or-nothing across the blanks, like the other types, and there is no partial credit.
- **Kept out for now:** see the TODOs at the end.

## Disclaimers

This is a rough demo of the database side, not a finished or secure product.

- **Mostly vibe coded.** Little of the code was handwritten; expect rough edges and cleanups.
- **Not secure.** There is no HTTPS, so passwords and tokens cross the network in the clear, logins aren't rate limited, and the seeded demo accounts have trivial passwords. Only run it on a private network.
- **Fingerprints are a stand-in.** They come from browser properties and a canvas rendering, not FingerprintJS, and the browser supplies them, so they can be faked. Two students in the same browser collide, and a collision is an estimate, not proof of anything (which is why the default policy alerts rather than blocks).
- **Can lose about a second of answers.** On a crash or power cut, Redis with AOF `everysec` can lose roughly the last second. Sessions left running are force-ended on the next `serve` or `recover`, not resumed.
- **Absentees use the current roster.** Changing a group's members changes the absentee list of old sessions.
- **One host, one machine.** No several hosts at once, and `init`, `close` and `nuke` only manage a Redis server on this machine. Run a single server process: the connected-student count and logout's socket closing are kept in its memory.
- **Presenter mode is cosmetic.** It hides names on the host's screen only; the host page is still sent them.
- **Limited content.** No media on questions, LaTeX is rendered by a small built-in renderer (common commands only), and free-response answers are never graded. Slider and order questions are all-or-nothing: no partial credit for being close.
- **`nuke` is irreversible.** It deletes the SQLite file and all Redis data with no backup. CSVs already in `exports/` are kept.
- **Tests are not exhaustive.** They use `fakeredis`, so real-Redis behaviour is only covered by the one `init`/`close` test.
