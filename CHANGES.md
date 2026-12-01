# Changes in this update

Adds a theme switch, written-answer list views, fill-in-the-blank questions, presenter mode and an in-app poll builder.

## How to run it

You need Python 3 and Redis (or Valkey) installed.

```
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt        # requirements-dev.txt also adds the test tools
python pollan.py demo                  # starts Redis, makes the demo users and polls, starts the server
```

Then open these in a browser:

- Host: `http://localhost:8000/host`, sign in as `host@gmail.com` / `67`
- Students: `http://<your computer's address>:8000/` (the host page shows it), sign in as `0@gmail.com` / `0`, `1@gmail.com` / `1`, and so on
- Optional, in a second terminal while a session is running: `python pollan.py simulate --users 30` for fake students

Stop with Ctrl+C, then `python pollan.py close` to stop Redis. Run the tests with `pytest`.
If you already have a `pollan.db`, it upgrades itself. To start from zero, run `python pollan.py nuke` and then `demo`.

## Features

| Feature | How to use it | Main files |
|---|---|---|
| **Light / dark theme** | *Auto / Light / Dark* switch in the top bar of both pages; remembered per browser | `static/theme.js` (new), `style.css`, both `.html` heads |
| **Listed responses** | On free-response and fill-in-the-blank results: *Word cloud / List / Both*; list shows up to 500 answers, newest first | `static/host.js`, `live.py`, `summary.py` |
| **Fill in the blank** | Markdown tag `#fib`, blanks written `___`, one `- answer` bullet per blank (`a \| b` = alternatives); no bullets = not scored | `qtypes.py`, `parser.py`, `static/student.js`, `static/common.js`, `schema.sql` |
| **Presenter mode** | Button on the live view and results page, or press `P` (`Esc` exits). Hides roster, names, device warnings and attendance; bars show percentages; bigger type | `static/host.js`, `style.css` |
| **Poll builder** | *Polls* tab, *Build in the app*. All six question types; draft kept in the browser; *Edit a copy in the builder* on saved polls | `static/builder.js` (new), `polls.py`, `routes.py` (`POST /polls`) |

## Where to look in the code

Every new piece has comments explaining what it does and why.

- `pollan/qtypes.py`: the `FillBlank` class (grading, what is stored, what students are sent)
- `pollan/parser.py`: reads `#fib` questions from markdown
- `pollan/polls.py`: `create_poll`, used by the builder; it shares `_save_poll` with markdown uploads
- `pollan/db.py`: `_migrate`, the automatic upgrade of old databases
- `pollan/live.py` and `pollan/summary.py`: the written-answer lists and ✓/✗ marks sent to the host
- `pollan/static/builder.js`: the whole poll builder. Start at `pollBuilder()`
- `pollan/static/host.js`: presenter mode (search `presenter`), `writtenAnswers`, `chart`, `pollsTab`
- `pollan/static/theme.js`: the theme switch

## Other changes

- Existing `pollan.db` files are upgraded in place for the new `fib` type (`db._migrate`), so no `nuke` is needed.
- The live results message has a new `marks` field (right/wrong per answer, scored fill-in-the-blank only). Free-response entries keep their old `[email, text]` shape.
- `seed/fill_in_blank_poll.md` is a new demo poll, and `demo` uploads it too. `sample_poll.md` is unchanged because tests depend on it.
- README, IMPLEMENTATION and TODO are updated.

## Caveats

- Presenter mode only changes what is drawn; the host page is still sent the names.
- Fill-in-the-blank is all-or-nothing across blanks, with no partial credit. Spelling must match an accepted answer.
- Simulated students can't answer fill-in-the-blank correctly (they never see the answers).

## Tests

About 55 new tests in `test_parser`, `test_qtypes`, `test_store` and `test_summary_sim`, plus two in `test_web`. Run `pytest` before relying on it: the `test_web` tests and four CLI tests could not run in the environment where this was written.
