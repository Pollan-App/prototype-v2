# Merging the `front-end` redesign into `dev`

## Background

- `front-end` is one commit, `5d92f57` ("Added light modes, fill-in-the-blank, presenter mode and poll builder"). It sits on top of `721dffb`.
- Since then, `dev` has gained 34 commits that rewrote the old `pollan/` package as `src/` (`api/` → `logic/` → `storage/`), moved `pollan/static/` to `static/`, renamed `student.*` to `participant.*`, switched polls from Markdown to JSON (ADR 0004), and took out database migrations.
- More than half of `5d92f57` is server code written against files that no longer exist on `dev`. **So we don't `git merge`.** We port each feature onto a branch made from `dev`, and use `front-end` only as a reference:

```sh
git show front-end:pollan/static/host.js                  # one old file
git diff 721dffb front-end -- pollan/static/               # what the redesign changed
git show front-end:CHANGES.md                              # the author's own summary
```

## Ground rules (from `AGENTS.md`)

- **The spec wins, then the tests, then the code.** A change in behavior starts in `docs/spec.md` (with the team's agreement), then gets tests written from the spec, then code.
- `static/` has no automated tests. The checks there are `node --check static/*.js` plus walking through the pages by hand.
- Names come from `GLOSSARY.md`: participant (never student/user), host, poll, session, and so on.
- No migrations: `schema.sql` stays at `user_version = 1`. Type-specific fields go only in the `data` JSON column.
- Done means `.venv/bin/pytest` and `.venv/bin/pytest -m redis` both pass, with no new skips.

---

## How we work: one conversation per step

Each step below, and in Step 5 each unit of work, gets its **own Claude conversation**. This file is the only thing passed between them, so it has to be complete enough for a conversation that knows nothing else.

**Starting a conversation**, say: *"Read `docs/merging-frontend.md` and do Step N"* (or *"unit X of Step 5"*). The conversation then:

1. Reads this whole file, `AGENTS.md`, and the spec sections the step names.
2. Checks the *Progress log* to see that earlier steps are done, and doesn't redo or reopen anything under *Decisions*. A real problem with a decision is raised with the user, not fixed quietly.
3. Works only on its own step.

**Before ending a conversation:**

1. Tick the step's checkboxes in this file.
2. Add a line to the *Progress log*: the date, the step, the commits or branch, and anything the next conversation needs to know (surprises, deviations, follow-ups).
3. Record any new decision the user made under *Decisions*, with the date.
4. Leave the working tree committed, so the next conversation starts clean.

Step 4 writes each unit's plan **into this file** (under *Unit plans*), so the Step 5 conversation for that unit has everything it needs.

## Step 0: Set up

- [x] Commit or stash the uncommitted changes on `dev` (`README.md`, `TODO.md`, `docs/spec.md`).
- [x] `git switch -c ui-port dev`
- [x] Confirm the baseline is green: `.venv/bin/pytest && .venv/bin/pytest -m redis`.

## Step 1: Inventory what `front-end` tested and decide what each test becomes

The old tests check the old modules, so they can't be copied over. They do record what the redesign meant to do. Here is what happens to each one (reviewed 2026-12-02 against `git diff 721dffb front-end -- tests/` and `front-end:pollan/qtypes.py`):

| Old test (on `front-end`) | What it checks | Verdict | Goes to (on `dev`) |
|---|---|---|---|
| `test_parser.py`: `test_fill_in_the_blank`, `..._without_answers_is_not_scored`, `..._blanks_may_sit_in_a_code_block`, `..._errors` | Markdown `#fib` parsing | **Translate, in part.** Keep the rules: blank counting (including inside code), unscored when `correct` is absent, one spelling list per blank, no empty spellings, no `options`. Drop the Markdown-only ones: the tag being stripped, numbers as answers (JSON spellings are strings), "stray text after its options" | `tests/api/test_question_definitions.py` |
| `test_parser.py`: `..._answers_can_be_numbers_and_stay_with_their_question` | Markdown bullets that look like numbers | **Drop.** JSON has no such ambiguity, and a non-string spelling is just an invalid spelling (covered by the definition errors) | — |
| `test_qtypes.py`: `..._counts_blanks` | Blank counting; `public_view` gives `blanks` and hides `correct` | **Translate** | `tests/api/test_question_definitions.py`, `test_live_participant.py` |
| `test_qtypes.py`: `..._graded_blank_by_blank_ignoring_case_and_spacing` | Grading | **Translate, with partial credit.** Old: all or nothing. New: blanks right ÷ blanks | `tests/api/test_results.py`, `test_live_host.py` |
| `test_qtypes.py`: `..._answers_need_one_text_per_blank` | Submission validation | **Translate, with two reversals.** A plain string is now refused, even with one blank (*Decisions*). The old "a prompt with no blank still gets one box" fallback goes, because a `fib` prompt without a blank can no longer be saved | `tests/api/test_live_participant.py` |
| `test_qtypes.py`: `..._text_and_tally` | One-line text of a response; tally | **Translate.** The text form is kept (*Decisions*: "stack \| line", "x \| –"). The tally changes from Correct/Not correct to one count per blank, plus `groups`, `latest` and `mean_credit` | `tests/api/test_live_host.py`, `test_results.py` |
| `test_qtypes.py`: `..._definition_checks` | Definition errors | **Translate.** Each error becomes a 400 with a `field` path. Add the limits that `front-end` lacked: at most 10 blanks, and no exact duplicate spellings | `tests/api/test_question_definitions.py` |
| `test_qtypes.py`: `test_tidy_and_defaults` | Trimming and defaults | **Keep only the `fib` part:** spellings are stored trimmed, and an omitted `correct` comes back as `[]`. The `mcq`/`order`/`frq`/`slider` parts are already tested on `dev` | `tests/api/test_question_definitions.py` |
| `test_store.py`: `test_fill_in_the_blank_live`, `..._without_answers_lists_but_does_not_score` | A live `fib` session, scored and unscored | **Translate** | `tests/api/test_live_host.py`, `test_live_participant.py` |
| `test_store.py`: `test_written_answers_keep_the_shape...`, `test_many_written_answers_are_all_listed` | The list of written answers sent to the host | **Translate** as the `frq`/`fib` tally's `latest`, capped at 500. `dev` has no test of `latest` yet, so this adds the first. The "old `[email, text]` shape" part is moot, since `dev` already has its own shape | `tests/api/test_live_host.py` |
| `test_store.py`: `test_editing_a_question_into_fill_in_the_blank` | Changing a question's type | **Translate** as `PUT /polls/{id}` on an unused poll, which replaces an `mcq` with a `fib` (`dev` has no per-question edits). Its two errors become 400s with a `field` | `tests/api/test_polls.py` |
| `test_store.py`: `test_create_poll_saves_every_type`, `test_a_built_poll_can_be_run` | The builder's backend | **Keep one test:** a poll with every type, including scored and unscored `fib`, is created by `POST /polls` and runs through "next" to the end | `tests/api/test_polls.py` |
| `test_store.py`: `test_create_poll_rejects_bad_input`, `test_create_poll_title_must_be_new` | The builder's validation | **Drop,** except the three `fib` rows (no blank, wrong number of spelling lists, an empty spelling list), which go with the definition errors above. `dev` has its own, different limits (title 120, 100 questions) and already tests them | (`test_question_definitions.py`) |
| `test_store.py`: `test_an_older_database_is_upgraded_in_place`, `test_a_new_database_needs_no_upgrade` | Migrations | **Drop.** `dev` has no migrations, and `fib` needs no schema change (`data` JSON column) | — |
| `test_summary_sim.py`: `test_summary_and_exports_of_fill_in_the_blank` | Results and exports for `fib` | **Translate.** Drop the `.xlsx` line, since `dev` dropped the workbook | `tests/api/test_results.py` |
| `test_summary_sim.py`: `test_simulated_students_can_answer_fill_in_the_blank` | `simulate` handles `fib` | **Translate** | `tests/cli/test_seed_and_simulate.py` |
| `test_web.py`: `test_create_poll_from_the_builder` | `POST /polls` end to end, with roles | **Drop.** `POST /polls`, 409 title taken, 401 and 403 are already tested on `dev` (`test_polls.py`); the `fib` part is covered by the rows above | — |
| `test_web.py`: `test_a_fill_in_the_blank_session_over_http` | `fib` reaches participants without its answers | **Translate** | `tests/api/test_live_participant.py` |

- [x] Read each old test (`git show front-end:tests/<file>`) and confirm or change the verdict above.
- [x] Write a list of the **behaviors** the kept tests pin down (below). Those become the spec text in Step 2.

### Behaviors to specify (the Step 2 and Step 3 checklist)

`fib` definition (`validate`, 400 with `field`; the error goes on the first bad input, as for other types):

1. A blank is a run of **three or more** underscores in the prompt. `__` is not a blank, and neither are the underscores in `my_var` or `_x_y_`. Runs inside a code block count, e.g. `for i in ___(3):`.
2. The prompt has **1 to 10 blanks**. With none, or more than 10, the error is on `questions[i].prompt`.
3. `correct` is optional. Omitted, it is returned as `[]`, and the question is not scored.
4. When given, `correct` is a list with **exactly one list of spellings per blank**. Not a list, or the wrong length, puts the error on `questions[i].correct`; the message names both counts ("the prompt has 2 blanks but `correct` has 1").
5. Each spelling list holds **1 to 20** spellings. An empty list, or more than 20, puts the error on `questions[i].correct[j]`.
6. Each spelling is a string of **1 to 128 characters after trimming**. An empty or blank spelling, or one that isn't a string, puts the error on `questions[i].correct[j][k]`. Spellings are stored trimmed.
7. **Exact duplicate** spellings within one blank are refused, compared after trimming and case-sensitive, as options are. So `["stack", " stack "]` is refused, but `["stack", "Stack"]` and `["a b", "a  b"]` are allowed (*Decisions*).
8. A `fib` has no `options` field. Sending one is refused as an unknown field, as on `frq`.
9. A `fib` can be created with `POST /polls`, replaced into an unused poll with `PUT /polls/{id}` (for example, an `mcq` becomes a `fib`), and run like any other type.

`fib` for participants (`public_view` and submissions):

10. The `question` message carries `blanks` (the count) and the prompt. It never carries `correct` or any accepted spelling, live or on reconnect.
11. A submission is a **list of strings, one per blank**. Each is trimmed, and the stored form (echoed in `answer_ack`) is the trimmed list.
12. These get `invalid_submission`: a plain string (even with one blank), `null`, an object, a list of the wrong length, a non-string item, every blank empty after trimming, or any blank over 128 characters. Some blanks may be left empty (`["a", ""]`) as long as one is filled.
13. Like every type, the last submission wins, and only the open question accepts submissions.

`fib` grading, text and tally:

14. **Credit = blanks right ÷ blanks.** A blank is right when it equals one of that blank's spellings, ignoring capitals (casefold) and how the spaces fall (trimmed, inner runs collapsed). Position matters: swapped answers are wrong, and an empty blank is never right. Examples: `["  stack ", "LINE"]` against `[["Stack"], ["queue", "line"]]` → 1; `["stack", "pile"]` → 0.5; `["queue", "stack"]` → 0; `["A    B", "x"]` against `[["a b"], ["x"]]` → 1.
15. **One-line text** (in `groups`, `latest` and the `response` column of `results.csv`): a single blank is its text; several are joined with `" | "`, and an empty blank shows as `–`. Examples: `stack | line`, `x | –`, `Paris`.
16. **Tally** = one count per blank of the responses that got that blank right, plus `groups` (as `frq`, merged by the same normalization, so `" Queue "` and `"queue"` count as one), `latest` (as below) and `mean_credit`. An unscored `fib` has no per-blank counts and no `mean_credit`, only `groups` and `latest`. With no responses, the shape stays the same and nothing is counted. (The exact key names are Step 2's to choose.)

Written-answer list (`frq` and `fib`):

17. `latest` is newest first, **at most 500** (up from 50 for `frq`), with the fields `frq` already has. A scored `fib` entry also carries its `credit`; `frq` entries and unscored `fib` entries carry none.
18. The summary reuses the tally, so `latest` and `groups` also show after the session.

Partial credit, every type (from *Decisions*; no old test, since `front-end` didn't have it):

19. `msq`: (correct ticked − wrong ticked) ÷ correct, never below 0. `order`: items in their correct position ÷ items. `mcq` and `slider`: 1 or 0. The examples under *Decisions* become test cases.
20. A participant's score is the **sum of credits**. Rounding to 2 decimals happens only when shown and in the CSVs, and sums use unrounded values.
21. Every scored question's tally gets `mean_credit`, the average credit of its responses, or `null` with none.
22. `results.csv`: `correct` (`yes`/`no`) becomes `credit`, a number from `0` to `1` with 2 decimals, empty for unscored questions. `scores.csv` and `summary.scores[].score` hold the sum, rounded to 2 decimals in the CSV.

Results and simulate for `fib`:

23. The summary shows a scored `fib` with its per-blank counts and an unscored one without, both with their `latest` and `groups`. Scores include `fib` credit, and `results.csv` has the one-line text and the credit (empty when unscored).
24. `simulate` answers `fib` with a random word or two per blank. These are valid submissions that are accepted, and they almost always earn 0.

## Step 2: Write the spec changes (team agrees before any code)

- [x] **Partial credit (changes `dev`'s current behavior).** `grade` returns a credit from 0 to 1 instead of right/wrong. Rules to update in `docs/spec.md`:
  - *Rules* §8 says "Grading is exact match" and a score counts questions answered correctly. Change it so a score is the **sum of credits**.
  - The *Question types* table: replace the "Correct when" column with a "Credit" column (the rules are under *Decisions* below).
  - *Results*: `scores[].score` and `scores.csv` hold a sum of fractions, rounded as in *Decisions*.
  - `results.csv`: the `correct` column (`yes`/`no`) is renamed `credit`, as in *Decisions*.
  - *Tallies*: every scored question's tally gets `mean_credit` (see *Decisions*).
- [x] **Fill-in-the-blank:** a new entry under *Question types* covering its `data` shape, `validate` errors (with their `field`), grading (partial credit as in *Decisions*; ignores case and extra spaces), what `public_view` hides, the tally, and an unscored variant.
- [x] **Written-answer list:** raise `latest` in the `frq` tally to 500, give `fib` the same, and add `credit` to scored entries (see *Decisions*).
- [x] **Poll builder:** under *Changes `static/` needs*, item 4 already says "a builder comes later". Note that it posts to the existing `POST /polls` and shows the returned field errors. No new endpoint.
- [x] **Theme and presenter mode:** add a line under *Pages* (stored per browser; presenter mode hides names, roster, device warnings and attendance). Presenter mode is for sharing the host's screen with participants. It only hides things on screen: the host page still receives names.
- [x] Update `TODO.md` (tick "a proper question builder") and `GLOSSARY.md` if any new term appears ("blank", "presenter mode").

## Step 3: Write the tests from the spec

- [x] For every spec change in Step 2, write tests in `tests/api/`, `tests/logic/` or `tests/cli/`: one success case, plus one per error the spec lists. Use the inventory from Step 1 as a checklist.
- [x] Run them. They should **fail** (red) for the right reason, not because of a typo or import error.
- [x] Partial credit changes behavior that `dev` already tests: `msq` and `order` grading, `scores`, `results.csv` and `scores.csv` in `tests/api/test_results.py` and nearby. The team has agreed to this change, so update those **existing** tests to the new spec too, in their own commit, so the diff shows exactly which expectations moved.
- [x] Commit the spec and the tests together. From now on the tests are fixed. Implementing agents must not edit them, and must report back if a test looks wrong.

## Step 4: Write a plan for each agent

One plan per unit of work, small enough to review on its own, written into *Unit plans* below so a fresh conversation can pick it up. Each plan names its spec section, the tests it must turn green, the files it may touch, and the `front-end` files to use as a reference.

| # | Unit of work | Depends on | Touches | Checked by |
|---|---|---|---|---|
| A | Theme switch (`theme.js`, CSS, both page heads) | — | `static/` only | `node --check`, by hand |
| B | Presenter mode | — | `static/host.js`, `style.css` | `node --check`, by hand |
| G | Partial credit: `grade` returns 0–1 for every type; scores, summary and CSVs use sums of credits | Steps 2–3 | `src/logic/questions/*`, `src/logic/results.py`, `static/host.js` (score display) | Step 3 tests |
| C | `fib` question type (backend) | Steps 2–3, G | `src/logic/questions/fib.py`, registry, `simulate` | Step 3 tests |
| D | Written-answer list (backend message and host view) | Steps 2–3 | `src/logic/results`/`sessions`, `static/host.js` | Step 3 tests and by hand |
| E | `fib` in the pages (participant input, host chart) | C | `static/participant.js`, `host.js`, `common.js` | By hand |
| F | Poll builder (sends JSON to `POST /polls`) | C (to offer `fib`) | `static/builder.js`, `host.js` | By hand |

- [x] A and B can start right away and in parallel; they touch different code than C and D.
- [x] G goes first among the backend units, because `fib` is built on credits. D can run alongside G. C follows G, and E and F follow C.
- [x] Several units edit `static/host.js` (B, D, E, F, G). Run them one after another, or give each agent its own worktree and merge in order.
- [x] Each plan ends with the same checklist: both pytest runs green, `node --check static/*.js`, docs updated (`README.md` and the `config.py` rules if a config key changes), and one commit per unit.

## Unit plans

### How the units run

- **Order: A, B, G, D, C, E, F, one at a time.** Each unit gets a branch `unit-<letter>` made from the current `ui-port`. It merges back after review, before the next unit starts. This changes Step 4's table in two ways:
  - D now runs after G instead of alongside it, because both edit `src/logic/questions/base.py`, `frq.py` and `static/host.js`, and C reuses D's written-answer helper.
  - A and B now run first, so that D, E and F add their name displays to a page that already has presenter mode.
- **The tests are fixed.** If one looks wrong, stop and tell the user, and don't edit it. At the end of Step 3 the default run had 61 failed, 31 errors and 480 passed. The 92 red tests split exactly by unit: G 12, D 2, C 78. A unit turns its own tests green, and nothing that was green may turn red. Red tests left over must belong to later units.
- **On Windows the venv is `.venv/Scripts/pytest.exe`,** not `.venv/bin/pytest`.

### Unit checklist (every unit ends with this)

- [ ] `.venv/bin/pytest`: the unit's tests are green, nothing else changed colour, and there are no new skips or `-k`.
- [ ] `.venv/bin/pytest -m redis` is green. It needs `redis-server` on the PATH.
- [ ] `node --check static/*.js` passes.
- [ ] `AGENTS.md` is followed:
  - `api/` → `logic/` → `storage/`, and `logic/questions/` imports nothing from `logic/`.
  - Names come from `GLOSSARY.md`: participant, never student.
  - Each module's docstring names its spec sections.
  - No dead code.
  - Type behavior goes through `REGISTRY`.
- [ ] Docs match. Update `README.md` for any change you can see in a page or the CLI. No unit adds a config key; if one seems needed, stop and ask the user.
- [ ] One commit on `unit-<letter>`. Tick the unit in Step 5 and add a line to the *Progress log*.

### Unit A: Theme switch

- **Spec:** *Pages*. Both pages have a light and a dark theme, stored per browser.
- **Tests:** none, since `static/` has none. Check by hand.
- **May touch:** new `static/theme.js`, `static/style.css`, `static/host.html`, `static/participant.html`.
- **Reference:**
  - `git show front-end:pollan/static/theme.js`
  - `git diff 721dffb front-end -- pollan/static/style.css pollan/static/host.html pollan/static/student.html`
- **How:**
  - Keep `front-end`'s Auto / Light / Dark switch in the top bar of both pages, stored in `localStorage`.
  - Load `theme.js` in `<head>` before the stylesheet applies, so a reload doesn't flash the wrong theme.
  - The reference says "student"; here it is "participant".
  - No server change.
- **By hand:** both pages in each setting. A reload keeps the choice, and Auto follows the OS setting.

### Unit B: Presenter mode

- **Spec:** *Pages* (presenter mode). It is for sharing the host's screen with participants. It hides things on screen only; the host page still receives names.
- **Tests:** none. Check by hand.
- **May touch:** `static/host.js`, `static/style.css`, and `static/host.html` if the toggle goes in the header.
- **Reference:** `git diff 721dffb front-end -- pollan/static/host.js pollan/static/style.css`. Search for `presenter`.
- **How:**
  - Follow `front-end`:
    - A button on the live view and the results page.
    - `P` toggles presenter mode and `Esc` leaves it.
    - Bars show percentages, and the type is bigger.
    - The setting is stored per browser.
  - Hide every name and email, the `people` list and roster, `shared_devices`, `fingerprint_alert` banners, and attendance figures, both live and in the summary.
  - Don't render those parts at all, rather than covering them with CSS, so nothing can leak while the screen is shared.
  - Write the hiding as one helper, for example `presenting()` plus a function that renders a person. D, E and F will need it for the names in the written-answer list.
- **By hand:** a session with a group, an alert raised by two participants on one device, the summary and the exports tab, each with presenter mode on and off.

### Unit G: Partial credit

- **Spec:** rule 8; *Question types* (the *Credit* column and the credit examples); *Tallies* (`mean_credit`, "Every scored question"); *Results* (`score`); *CSV files* (`credit` in `results.csv`, `score` in `scores.csv`).
- **Tests to turn green (12):**
  - `tests/api/test_live_host.py`: `test_mcq_tally`, `test_msq_tally_counts_each_ticked_option`, `test_slider_tally_lists_chosen_values_in_order`, `test_order_tally_is_the_mean_position_of_each_option`.
  - `tests/api/test_results.py`: `test_summary_questions_part`, `test_attendance_divides_by_every_question_even_when_ended_early`, `test_scores`, `test_scores_do_not_affect_attendance`, `test_results_csv`, `test_scores_csv`, `test_the_credit_examples`, `test_scores_add_unrounded_credits`.
- **May touch:** `src/logic/questions/base.py`, `mcq.py`, `msq.py`, `slider.py`, `order.py`, `frq.py` (its `grade` only), `src/logic/results.py`, `static/host.js`.
- **Reference:** none. `front-end` had no partial credit.
- **How:**
  - `grade(data, submission)` returns a credit from 0 to 1. Update the docstring in `base.py` to say so. By type:
    - `mcq` and `slider`: 1 or 0.
    - `msq`: `max(0, (correct ticked − wrong ticked) / len(correct))`.
    - `order`: the number of items in their correct position, divided by the number of items.
  - Put `mean_credit` in one place, the base class. For example, `tally()` calls the type's own counting and, when `is_scored(data)`, adds `mean_credit`: the unrounded mean of `grade` over the responses, or `None` with none. An unscored question has **no** `mean_credit` key.
  - `results.py`:
    - `_scores` sums unrounded credits, and the summary's `score` is that unrounded float.
    - `results.csv` gets a `credit` column, formatted `f"{c:.2f}"` and empty when the question isn't scored.
    - `scores.csv`'s `score` is formatted `f"{s:.2f}"`.
    - Rename `_grade` to describe a credit.
  - `static/host.js`:
    - `tallyView` shows `mean_credit` as a percentage when it is present and not null.
    - The summary shows scores with 2 decimals.
  - Remember for the final PR: past sessions are re-graded (*Decisions*).

### Unit D: The written-answer list

- **Spec:** *Tallies*. For `frq`, `latest` is newest first, at most 500, and the cap is fixed, not a setting.
- **Tests to turn green (2):**
  - `tests/api/test_live_host.py::test_the_written_answer_list_keeps_the_newest_500`
  - `tests/api/test_results.py::test_the_summary_keeps_the_newest_500_written_answers`
- **May touch:** `src/logic/questions/frq.py`, `src/logic/questions/base.py`, `static/host.js`, `static/style.css`.
- **Reference:** `git diff 721dffb front-end -- pollan/live.py pollan/summary.py pollan/static/host.js`. Search for `writtenAnswers` and "Word cloud / List / Both".
- **How:**
  - Raise `LATEST_SHOWN` from 50 to 500.
  - Move the building of `groups` and `latest` out of `Frq.tally` into a helper in `base.py`, so C's `fib` reuses it instead of copying it. Suggested shape:
    - `written_answers(responses, text_of, credit_of=None) -> {groups, latest}`.
    - `text_of` turns a stored submission into its one-line text.
    - When `credit_of` is given, each `latest` entry gets a `credit`.
  - `frq` entries never carry `credit`.
  - On the page, add `front-end`'s Word cloud / List / Both switch to `frq` results. The list shows all of `latest`, newest first, and scrolls. In presenter mode it shows the texts without names, using B's helper.
- **By hand:** `simulate --participants 30` on a poll with an `frq`. Try each view, live and in the summary, with presenter mode on.

### Unit C: Fill in the blank (backend)

- **Spec:**
  - *Question types*: the `fib` row, *Fill in the blank*, *One-line text*, the `fib` bullet under *Tallies*, and the paragraph on tallies with no responses.
  - *Limits* (`fib`) and *Invalid definitions*.
  - *Stored submissions* (`fib`).
  - *Participant messages* (`blanks`).
  - The `seed` and `simulate` rows under *Command line*.
- **Tests to turn green (78), every red test left after G and D:**
  - `tests/api/test_question_definitions.py`: the 33 `fib` cases.
  - `tests/api/test_polls.py`: the 6 `fib` tests.
  - `tests/api/test_live_participant.py`: the 28 `fib` tests.
  - `tests/api/test_live_host.py`: the 6 `fib` tests.
  - `tests/api/test_results.py`: `test_the_summary_shows_fib_tallies`, `test_scores_include_fib_credit`, `test_results_csv_has_the_fib_one_line_text_and_credit`.
  - `tests/cli/test_seed_and_simulate.py`: `test_seed_loads_a_sample_poll_with_every_type`, `test_simulate_answers_a_fib_with_a_word_or_two_per_blank`.

  After C the whole default run is green.
- **May touch:**
  - New `src/logic/questions/fib.py`.
  - `src/logic/questions/__init__.py`, to register `fib`.
  - `src/logic/questions/base.py`.
  - `src/logic/polls.py`, only for the host-view hook described below.
  - `seed/poll.json`.
  - `src/cli.py` only if `simulate` needs it. It shouldn't, because it calls `random_submission(public)` and the public view carries `blanks`.
- **Reference:**
  - `git show front-end:pollan/qtypes.py`: class `FillBlank`, with the blank pattern, normalization and public view.
  - `git show front-end:seed/fill_in_blank_poll.md`: demo content.
  - `git show front-end:tests/test_qtypes.py`: edge cases.
- **The design point: how many blanks a question has.**
  - The problem:
    - Type methods get only `data`, which leaves out the prompt.
    - An unscored `fib` has `correct: []`, so nothing in `data` gives the number of blanks.
    - `public_view`, `validate_submission` and `tally` all need that number.
  - Recommended fix:
    - `validate` receives the prompt as well. Add an optional `prompt` argument that other types ignore, passed from `polls._check_question`.
    - `fib.validate_fields` stores the derived `blanks` in `data`. The spec puts type fields in `data`, and no schema change is needed.
    - Add one base hook, for example `host_view(data)`, which returns `data` unchanged by default. `fib` overrides it to drop `blanks`, and `polls.definition()` uses it, because the tests expect `GET /polls/{id}` to return exactly the definition that was sent.
    - `blanks` is still not an accepted input field: a client that sends `blanks` is refused as an unknown field, since `fields = ("correct",)`.
  - If you choose another approach, the tests still decide. Record the choice in the *Progress log*.
- **How:**
  - **Blanks:** a blank is `re.finditer(r"_{3,}", prompt)`, so a longer run counts as one blank and `__` isn't a blank. Allow 1 to 10, or the error is on `prompt`. The base already caught an empty prompt.
  - **Field paths:** they are relative to the question, as in `mcq.py`, for example `"correct"`, `"correct[1]"`, `"correct[1][0]"`. `polls.validate_poll` adds the `questions[i].` prefix.
  - **Messages:** the wrong-count message is "the prompt has 2 blanks but correct has 3". Spellings have the duplicate check from `check_options`: compared after trimming, case-sensitive, and stored trimmed.
  - **Submissions:** a list with exactly `blanks` items, each passing `is_text`, at most 128 characters after trimming, and at least one non-empty. Store each item trimmed. Use one fixed reason sentence.
  - **Grading:** compare `" ".join(s.split()).casefold()` on both sides. An empty blank is never right. The credit is blanks right ÷ blanks.
  - **One-line text:** one blank gives its text; several are joined with `" | "`, an empty one showing as `"–"` (U+2013). `readable` uses it too.
  - **Tally:**
    - `{blanks, right, groups, latest}`, with `mean_credit` added by G's base code.
    - `groups` and `latest` come from D's `written_answers`, with `credit` passed when scored.
    - An unscored `fib` returns only `{blanks, groups, latest}`.
    - `groups` use `frq`'s lowercase normalization, and grading uses casefold. This is a Step 2 choice.
  - **`public_view`:** `{"blanks": n}`. Never `correct` and never a spelling.
  - **`random_submission(public)`:** one or two random words per blank, every blank filled.
  - **Seed:** add one scored `fib` to `seed/poll.json`. `test_seed_twice_changes_nothing` must stay green.

### Unit E: `fib` in the pages

- **Spec:** item 9 of *Changes `static/` needs*; *Participant messages*.
- **Tests:** none. Check by hand.
- **May touch:** `static/participant.js`, `static/host.js`, `static/common.js`, `static/style.css`.
- **Reference:** `git diff 721dffb front-end -- pollan/static/student.js pollan/static/common.js pollan/static/host.js pollan/static/style.css`
- **How:**
  - **Participant page:**
    - Split the prompt on `/_{3,}/` and put a text box (`maxlength` 128) where each blank was. Send the list.
    - Restore the boxes from `saved`.
    - Allow sending once one box is filled.
    - Add `answerText` for `fib`, using the one-line text.
  - **`common.js`:** add `fib` to `TYPE_NAMES`, and to `TYPE_TAGS` if that is still used.
  - **Host page:**
    - In `tallyView`, a scored `fib` shows `right` as one bar per blank, as a share of `responded`. Every `fib` shows the word cloud from `groups` and D's list from `latest`, with each scored entry's `credit`.
    - `questionList` describes a `fib`: its blanks, its accepted spellings, or "not scored".
    - Add a `fib` to the Polls tab's sample JSON.
    - Presenter mode shows no names, using B's helper.
- **By hand:**
  - Run `seed` and `start --start-redis`, then `simulate`.
  - Use a scored and an unscored `fib`, both live and in the summary.
  - Check light, dark and presenter mode, and a phone-width window.

### Unit F: Poll builder

- **Spec:** item 4 of *Changes `static/` needs*; *Limits*; *Invalid definitions*.
- **Tests:** none. The server side is already tested by the `POST` and `PUT /polls` tests.
- **May touch:** new `static/builder.js`, `static/host.js` (`pollsTab`), `static/host.html` (a script tag), `static/style.css`.
- **Reference:**
  - `git show front-end:pollan/static/builder.js`: start at `pollBuilder()`.
  - `git diff 721dffb front-end -- pollan/static/host.js`: the `pollsTab` part.
- **How:**
  - `front-end` posted its own shape to its own server. Here the builder builds the spec's JSON, the same JSON the JSON box takes, and uses only the existing endpoints:
    - A new poll goes to `POST /polls`.
    - An unused poll is replaced with `PUT /polls/{id}`.
    - A used poll is frozen, so offer "Edit a copy": `POST /polls/{id}/duplicate`, then `PUT` the copy.
  - The builder offers all six types.
  - The server returns only the first error, with a `field` path such as `title`, `questions[2].options[1]` or `questions[0].correct[1][0]`. Show it beside that input.
  - Checks in the browser are hints only; the server decides.
  - Keeping a draft in the browser, as `front-end` does, is optional.
  - No new endpoint.
- **By hand:**
  - Build and run a poll with every type.
  - Trigger each kind of field error.
  - Edit an unused poll, and edit a copy of a used one.
  - Use the builder in light and dark mode.

## Step 5: Implement and review each unit

One conversation per unit, in the order Step 4 sets. Start it with *"Read `docs/merging-frontend.md` and do unit X of Step 5"*.

- [ ] An agent implements one unit on its own branch or worktree, made from `ui-port`.
- [ ] A second pass reviews it against the spec and `AGENTS.md` (for example, with `/code-review`) before it merges into `ui-port`.
- [ ] Walk through the affected pages by hand (`README.md` has the demo setup).

## Step 6: Final pass over the whole thing

- [x] Read the full diff `dev...ui-port` as one change. Check for duplicated helpers, glossary words, the layering rules and leftover dead code.
- [x] Both pytest runs green, `node --check static/*.js` passes.
- [x] Walk through every page in light, dark and presenter mode, as host and as participant, with every question type, including `simulate` with a few dozen participants.
- [x] Check that no correct answers reach participants (the `fib` `public_view`) and that presenter mode hides every name, email, roster and attendance figure on screen. Check this while actually sharing the screen.
- [x] The spec, `README.md` and `TODO.md` match what was built.
- [x] Open the PR `ui-port` → `dev`, crediting `5d92f57` and its author. Its description also covers `f303ffa` (`start --start-redis`: without the flag, `start` uses a Redis already on `redis_port`), which reaches `dev` only through this PR (*Decisions*).

---

## Progress log

| Date | Step | What happened (commits, branch, notes for the next conversation) |
|---|---|---|
| 2026-12-02 | Planning | Plan written and all decisions below made. Nothing implemented yet. Next: Step 0. |
| 2026-12-02 | Step 0 (partial) | Uncommitted `README.md`/`TODO.md`/`docs/spec.md` edits were already in `stash@{0}` (on `dev` at `fb24980`); left stashed. It touches `docs/spec.md` and `TODO.md`, which Step 2 edits, so pop or drop it before then. Branch `ui-port` made from `dev` (`fb24980`), no commits yet. `.venv/bin/pytest`: 489 passed. **`.venv/bin/pytest -m redis` fails**: `e333e23` ("Add --start-redis flag") made `start` launch Redis only with `-r/--start-redis`, but the spec and `tests/cli/test_start_real_redis.py` say `start` launches it. Also `start` still refuses when `redis_port` is in use, so an external Redis can't work. Waiting on the user to decide between spec + test and code before Step 0 is done. |
| 2026-12-02 | Step 0 (done) | The user chose to keep `--start-redis`. Commit `f303ffa` on branch `redis-flag-spec` (from `dev`): without the flag, `start` checks that a Redis answers PING on `redis_port` and leaves it running at shutdown; with it, `start` runs `redis-server` as before. Spec, ADR 0002, README, AGENTS and tests updated, with a second `-m redis` test. `ui-port` was fast-forwarded to `f303ffa`. Baseline: 491 passed, `-m redis` 2 passed. `redis-flag-spec` still needs a PR into `dev`. `stash@{0}` is still unpopped and now also conflicts with `README.md`. Real-Redis runs and demos need `start --start-redis` (or a running Redis). Next: Step 1. |
| 2026-12-02 | Step 1 | Verdicts reviewed and partly revised in the Step 1 table; behaviors 1 to 24 listed under it. That list is Step 2's checklist for the spec and Step 3's for tests. The user settled three new points (see *Decisions*): the `fib` tally has `groups`, the one-line text keeps `front-end`'s form, and duplicate spellings follow the options rule. `dev` has no test of `frq` `latest` yet. No code or repo changes in this step. Next: Step 2. |
| 2026-12-02 | Step 2 | Spec, `GLOSSARY.md` and `TODO.md` edited on `ui-port` (one commit, "Spec partial credit, fill in the blank, the written-answer list, builder and presenter mode"). **The team still has to agree to it before Step 3's tests are committed.** Choices made in this step, not yet confirmed by the user (change them in the spec if the team disagrees): the `fib` tally is `{blanks, right, groups, latest, mean_credit}` (`right` = one count per blank), and an unscored `fib` has only `{blanks, groups, latest}`; an unscored question of any type has **no** `mean_credit` key (not `null`); `credit` in `results.csv` and `score` in `scores.csv` are always written with exactly 2 decimals (`1.00`, `2.50`); the summary's `score`, `mean_credit` and `latest[].credit` are unrounded JSON numbers (tests should use `pytest.approx`); a `fib` `correct` given as `[]` is the wrong length (an error), so only an omitted `correct` makes it unscored; `fib` grading uses casefold, while `groups` reuse `frq`'s lowercase normalization; the empty-blank mark is `–` (U+2013). Also added: *Changes `static/` needs* item 9 (`fib` and credit in the pages), and its intro no longer says "none of them are done". The spec's `seed` row ("one question of each type") now implies `seed/` needs a `fib`, so Step 3 should test that and Step 4 should give it to unit C. `stash@{0}` is still unpopped, untouched; it now also conflicts with `TODO.md`'s builder line. Baseline unchanged: 491 passed. Next: the team reviews the spec diff, then Step 3. |
| 2026-12-02 | Step 3 (partial) | On `ui-port`, pushed, clean tree; 4 commits ahead of `origin/dev`: `f303ffa` (Step 0), `c51be36` (Step 2 spec), `831c91e` (existing tests moved to partial credit, in its own commit: `msq`/`order` credit, `mean_credit` on scored tallies only, `results.csv` `credit` with 2 decimals, `scores.csv` with 2 decimals, `seed` includes a `fib`), `27fc794` ("test defs": `fib` definition tests in `test_question_definitions.py`). **Covered:** behaviors 1–8, 19–22 for the existing types, and the `seed` `fib`. **Still to write:** 9 (`POST`/`PUT /polls` with `fib`, and an every-type poll run to the end, in `test_polls.py`); 10–13 (`public_view` hides `correct`, submissions, in `test_live_participant.py`); 14–16 (`fib` grading, one-line text, tally); 17–18 (`latest` newest first, cap 500, `credit` on scored `fib` entries; still no test of `latest` at all); 23 (`fib` in results and CSVs); 24 (`simulate` answers `fib`); and the *Decisions* examples not yet pinned (`msq` A,C,D → 0.5 and all ticked → 0; `order` 2 3 4 1 → 0). **Test run:** 44 failed, 480 passed (`-m redis` not run). All 44 fail for the right reason: `fib` is an unknown type, or `mean_credit`/credit values are missing. None fail from a typo or an import error. **Loose ends:** (a) the team's agreement on the Step 2 spec and its unconfirmed choices isn't recorded under *Decisions* yet, though tests built on them are now committed; (b) `stash@{0}` no longer exists (`git stash list` is empty), so either it was dropped or its `README.md`/`TODO.md`/`docs/spec.md` edits are lost; check with the user; (c) branch `redis-flag-spec` is gone, locally and on the remote, so `f303ffa` reaches `dev` only through `ui-port`'s PR, unless it gets its own; (d) there is no local `dev` branch, only `origin/dev`, so use `origin/dev` in the commands above or create a local `dev` that tracks it; (e) `tests/__pycache__/` holds stale `.pyc` files from `front-end`'s old tests, harmless but worth deleting; (f) this file now lives in the repo at `docs/merging-frontend.md` (it was outside the repo, in `Downloads/`), and the start-a-conversation prompts point there. Older commit messages still say `../merging-frontend.md`. Next: finish Step 3 (the remaining tests), then commit them so the tests are fixed. |
| 2026-12-02 | Step 3 (done) | Remaining tests written on `ui-port` in one commit ("Test fib, partial credit and the written-answer list from the spec"), local only, **not pushed** (the user asked). Behaviors by file: `test_polls.py` 3, 6 and 9 (an omitted `correct` comes back `[]`, spellings stored trimmed, `PUT` replaces an `mcq` with a `fib` and its two errors leave the poll unchanged, a poll with every type runs to the end); `test_live_participant.py` 10 to 13 (`blanks` and no spellings, live and on reconnect; valid and invalid submissions; the last submission wins; `question_closed`); `test_live_host.py` 14 to 17 (credit per blank, casefold and spacing, empty blank `–`, `groups` merged like `frq`, unscored shape, empty-tally shape, `latest` newest first with `credit`, cap 500); `test_results.py` 18, 20, 23 and the *Decisions* credit examples (`msq` A,C / A / A,C,D / A,B / all; `order` 1243 and 2341; three credits of 1/3 make `1.00`; `fib` in the summary, scores and both CSVs; the summary's `latest` cap); `test_seed_and_simulate.py` 24. **The two cap tests write straight to SQLite (`accounts`, `responses`) and to Redis (`pollan:live:responses:<qid>`)** rather than signing up 501 people through argon2; both use only the layouts the spec and `schema.sql` define. **Run:** 61 failed, 31 errors, 480 passed (`-m redis` not run, as nothing it covers changed). All 92 are red for the right reason: `fib` is an unknown type (the 31 errors are the `fib_live`/`fib_ended` fixtures failing at `start_session`), `mean_credit`/`credit` are missing, or `latest` is capped at 50. The tests are now fixed: implementing agents must not edit them and must report a test that looks wrong. Still open from the row above: the team's agreement to the Step 2 spec and its choices is not recorded under *Decisions*; the lost stash; `f303ffa`'s route into `dev`. Next: Step 4. |
| 2026-12-02 | Step 4 | Unit plans A to G written under *Unit plans*, local commit on `ui-port`, not pushed. **Run order changed from the table:** A, B, G, D, C, E, F, one at a time, each on `unit-<letter>` from `ui-port`. D moved after G because both edit `base.py`, `frq.py` and `host.js`, and C reuses D's `written_answers` helper. A and B moved first so presenter mode exists before D, E and F add names to the page. The 92 red tests split exactly: G 12, D 2, C 78. **Open design point for C:** an unscored `fib` has nothing in `data` that gives its number of blanks. The plan recommends passing the prompt to `validate`, storing `blanks` in `data`, and hiding it from `GET /polls/{id}` with a base hook. The Step 5 conversation for C decides. Still open: the team's agreement to the Step 2 spec, and the lost stash. Next: Step 5, unit A. |
| 2026-12-04 | Step 5, unit A | One commit on branch `unit-A` (from `ui-port` at `f09c696`), **not yet reviewed or merged into `ui-port`**. New `static/theme.js`, ported from `front-end`: an Auto / Light / Dark switch prepended to `.top-right` on both pages, stored as `pollan.theme` in `localStorage`, kept in step across tabs through the `storage` event. It loads in `<head>` right after the stylesheet link, so the theme is set before the first paint. One fix to the reference: the pressed button follows the last choice rather than re-reading `localStorage`, so the switch stays right when storage is blocked. `style.css` already had the light and dark colours (`data-theme` plus `prefers-color-scheme`); the unit only adds `front-end`'s generic `.seg` segmented control and `.theme-switch`. D can reuse `.seg` for its Word cloud / List / Both switch. `README.md` gained one line about the switch. The device fingerprint's canvas uses default colours, so the theme can't change a fingerprint. **Checks:** `node --check` passes on every `static/*.js` (one file per call: `node --check a.js b.js` checks only `a.js`); the default run is unchanged at 61 failed, 31 errors, 480 passed (17 min on Windows). **Not done:** `-m redis` (no `redis-server` on this machine's PATH; the unit touches no server code), the by-hand walkthrough (both pages in each setting, reload, Auto following the OS) and the review pass. Do both, then merge `unit-A` into `ui-port` before unit B starts. |
| 2026-12-04 | Step 5, unit A (merged) | `ui-port` fast-forwarded to `unit-A` (`f56f497`) at the user's request. The user did the by-hand page check after the merge. Not done: a review of unit A's own diff, and `-m redis`. Two `/code-review` runs were made, but both reviewed `ui-port` against `dev`, not unit A, and neither found anything in unit A's files. **Their findings, for later conversations:** (1) **bugs already on `dev`**, in files this port doesn't touch, to fix on a branch from `dev`, test-first, outside this port: `resume_on_startup` keeps a Redis whose `question_id` differs from SQLite's, or whose `closed` is 1; a failed `_advance`/`_mark_ended` leaves the question closed; a Redis error after `EXEC` was applied makes Next undo SQLite while participants already see the next question; the device claim (`HSETNX`) survives an answer that ends as `question_closed`; the lifespan makes blocking SQLite calls. (2) **Problems in `f303ffa` (`--start-redis`), on `ui-port`,** to fix on a branch from `ui-port` before Step 6: a second `start` reaches the app's startup against the live instance (refuse when `server_is_running` or `port` is taken); `redis_answers` treats a Redis still loading its AOF as absent (retry until `START_TIMEOUT_SECONDS`); `_port_is_free` uses `SO_REUSEADDR`, which may not detect a taken port on Windows (the test passed on this Windows machine); `test_start_real_redis.start_pollan` can hang on `readline()` (a test edit, so it needs the user's OK); the spec's `reset` row still says it wipes Redis. (3) **Two open questions**, below *Decisions*. Next: unit B. |
| 2026-12-04 | Step 5, unit B | One commit on branch `unit-B` (from `ui-port` at `3100ae3`), **not yet reviewed or merged into `ui-port`**. Presenter mode in `static/host.js`, `style.css` and `host.html`. **The helper for D, E and F:** `presenting()` says whether it is on, and `person(p)` gives `"First Last (email)"`, or `null` in presenter mode; `responseList` already uses it, so a view that names someone calls `person` and draws nothing on `null`. Views that can redraw from data they hold set `redraw` (the live view and the summary, now split into `summaryView` (fetch) and `renderSummary` (draw)). Toggling calls `redraw`, or `route()` for the other tabs. **Deviations from `front-end`, chosen to fit the spec's "the host page ... keeps off the screen":** (1) the mode is page-wide, not only on the live view and summary. The toggle is one `#presenter` button in the header, so it shows on every tab, including the live view and the results page. In presenter mode the Groups tab leaves out the member editor (it lists every participant), and the Results and Export tables leave out the *Present* column. (2) It is stored in `localStorage` (`pollan.presenter`, kept in step across tabs like the theme), not `sessionStorage`, because the spec says "per browser". (3) The header shows "Host" without the host's name. (4) The tabs stay visible, so the host can move around while presenting (`front-end` hid them). (5) In the summary, presenter mode shows the title, the group and the questions, with no "N took part", export buttons, chips, device report or participant table. Live, it drops the device-warning banners and the *Who answered* card, and keeps "N of M answered" and "N connected" (response counts, not attendance). Bars and the histogram (up to 20 columns) show percentages of those who responded, and the order table stays as it is. `README.md` has a line about it. **Checks:** `node --check` passes on every `static/*.js`; the default run is unchanged at 61 failed, 31 errors, 480 passed (4 min). **Not done:** `-m redis` (no `redis-server` here; no server code changed), the by-hand walkthrough (a session with a group, a shared-device alert, the summary and the Export tab, each with presenter mode on and off), and the review pass. Next: those, then merge `unit-B` into `ui-port`, then unit G. |
| 2026-12-04 | Step 5, unit B (merged) | `ui-port` fast-forwarded to `unit-B` (`7a94bf5`) at the user's request, after the user checked the pages by hand, run from WSL. Not done: a review of unit B's own diff (`ui-port` at `3100ae3` to `7a94bf5`, not `dev...ui-port`) and `-m redis`. **For whoever checks pages by hand:** the server sends no `Cache-Control` on `/host`, `/` or `static/`, so a browser may keep an old `host.js` after a change. The first check of unit B showed no button until a hard reload (Ctrl+Shift+R). Sending `Cache-Control: no-cache` would fix it, but that is a server change outside this port's units, so it needs the user's OK. **Running from WSL:** the Windows `.venv` doesn't work there. Use a Linux venv outside the repo (`~/pollan-venv`) and `POLLAN_DATA_DIR=~/pollan-data` (SQLite on `/mnt/c` is slow and its locking is unreliable). `apt install redis-server`, then `start --start-redis`. The page is at `http://localhost:8000/host` from Windows. Next: unit G. |
| 2026-12-04 | Step 5, unit G | One commit on branch `unit-G` (from `ui-port` at `6115d05`), **not yet reviewed or merged into `ui-port`**. `grade` returns a credit from 0 to 1: `mcq`/`slider` 1 or 0, `msq` `max(0, (right − wrong) / len(correct))`, `order` the share of options in place. **How `mean_credit` is added, for C:** `QuestionType.tally` in `base.py` is now the only `tally`. It calls the type's own `count(data, responses)` and, when `is_scored`, adds `mean_credit` (unrounded mean of `grade`, `None` with no responses). So every type's `tally` was renamed `count`, including `frq.py`'s, which goes slightly beyond the plan's "`frq.py` (its `grade` only)": the rename is needed for the single base `tally`. `frq.grade` returns 0. C's `fib` should define `count`, not `tally`, and its `count` must not add `mean_credit` itself. D moves `groups`/`latest` out of `Frq.count`. `results.py`: `_grade` became `_credit`; `_scores` sums unrounded credits (a score can be an int, e.g. `2`, when every credit is whole); `results.csv` has `credit` (`f"{c:.2f}"`, empty when unscored); `scores.csv` writes `score` with 2 decimals. `static/host.js`: `tallyView` is now a wrapper that adds "Average credit: N%" under the type's chart (`typeTally`) when `mean_credit` is present and not null. **Deviation:** on the live view it waits for *Show answer* (`reveal`), because the share right hints at the answer on a shared screen; the summary always shows it. The summary's score column uses `toFixed(2)`. No `README.md` change (it doesn't describe scores). **Checks:** `node --check` passes on every `static/*.js`; the default run went from 61 failed, 31 errors, 480 passed to 49 failed, 31 errors, 492 passed (4 min): G's 12 are green, nothing turned red, and every red test left is D's 2 or C's. **Not done:** `-m redis` (no `redis-server` on this machine's PATH; the unit touches no Redis code), the by-hand check (live view with *Show answer*, summary scores, both CSVs) and the review pass. Remember for the final PR: past sessions are re-graded. Next: those, then merge `unit-G`, then unit D. **Later the same day:** the user saw "Average credit" on the live view after *Show answer* (20 simulated participants), but only in a private window: the normal window kept the old `host.js` even after Ctrl+Shift+R. That's the missing `Cache-Control` again (see unit B's merge row), and it has now cost two by-hand checks. Still to check by hand: the summary and both CSVs. |
| 2026-12-04 | Step 5, unit G (merged) | `ui-port` fast-forwarded to `unit-G` (`044f94b`) at the user's request. The live view's average credit was checked by hand. Not done: the by-hand check of the summary and both CSVs, a review of unit G's own diff (`6115d05..d0fabd9`), and `-m redis`. For whoever checks pages by hand: use a private window, or clear the site's cache, since the browser keeps an old `host.js` even after Ctrl+Shift+R. Next: unit D. |
| 2026-12-06 | Step 5, unit D | One commit on branch `unit-D` (from `ui-port` at `d622c0e`), **not yet reviewed or merged into `ui-port`**. **Q1 settled first** by the user (see *Decisions*): ties in `latest` go in reverse email order; one sentence added to the spec's *Tallies* `frq` bullet. **Backend:** `base.py` has `LATEST_SHOWN = 500` and `written_answers(responses, text_of, credit_of=None) -> {groups, latest}`, sorted by `(timestamp, email)` descending; with `credit_of`, each `latest` entry gets `credit`. `Frq.count` is now `written_answers(responses, lambda text: text)`. **For C:** `Fib.count` calls `written_answers(responses, one_line_text, credit_of)` with `credit_of = lambda s: self.grade(data, s)` only when scored, and adds `blanks`/`right` itself. **Page:** `host.js` has a `segmented()` helper (local to `host.js`, since `common.js` isn't in D's files; `theme.js` builds its own) and `writtenAnswers(tally)`, `front-end`'s Word cloud / List / Both switch, stored as `pollan.answersView`, default Both. It's used for every tally that isn't `mcq`/`msq`/`slider`/`order`, so E's `fib` gets it by calling `writtenAnswers` and can add each entry's `credit` in `responseList`. The *List* view is taller (`.ans.tall`, 520px) and scrolls. Presenter mode keeps `.ans` at full height with no names, through `person()`. `README.md` has a line about it. **Checks:** `node --check` passes on every `static/*.js`; the default run went from 49 failed, 31 errors, 492 passed to 47 failed, 31 errors, 494 passed (5 min): D's 2 are green, nothing turned red, and the rest are C's. `-m redis` passed in WSL (`wsl -d Ubuntu`, `~/pollan-venv/bin/pytest -m redis`: 2 passed). On this machine plain `wsl` opens `docker-desktop`, so name the distro. **Not done:** the by-hand check (`simulate --participants 30` on a poll with an `frq`, each view live and in the summary, with presenter mode on; use a private window because of the `host.js` cache) and the review pass. Next: those, then merge `unit-D`, then unit C. **Review (`/code-review unit-D against ui-port`), same day:** three important findings fixed in a second commit, all in `host.js`. (1) The view switch is page-wide: `pickAnswersView` calls `showView()` on every `.written` card, so a summary with several `frq` cards changes them all. (2) The switch is no longer rebuilt on a pick: `segmented` buttons carry `data-value`, and only `aria-pressed` and the cloud/list body change, so keyboard focus stays. (3) `renderLive` wraps the new `drawLive` in `keepingPlace`, which keeps the live list's `scrollTop`, and focus on the list or the switch, across each `results` redraw, limited to `.live-card` so the tab being replaced doesn't leak in. Three nits left open: an unknown stored `pollan.answersView` isn't reset to `both`; up to 500 entries are redrawn on every answer (check with a few hundred simulated participants on a Pi); `written_answers`'s `credit_of` has no caller until unit C. |
| 2026-12-06 | Step 5, unit D (merged) | At the user's request, `unit-D`'s two commits (`4cf99fd` and the review fixes `481f8d6`) were squashed into one, `140e2c7`, and `ui-port` was fast-forwarded to it. Not done: the by-hand check (`simulate --participants 30` on a poll with an `frq`, each view live and in the summary, with presenter mode on and off, in a private window). The three review nits listed in the row above are still open. Next: unit C. |
| 2026-12-06 | Step 5, unit C | One commit on branch `unit-C` (from `ui-port` at `ddd4ec4`), **not yet reviewed or merged into `ui-port`**. New `src/logic/questions/fib.py`, registered as `fib`. **The blank count, as the plan recommended:** `QuestionType.validate(data, prompt)` now takes the checked prompt (`polls._check_question` passes it). A new base hook `from_prompt(prompt)` (default `{}`) runs **first**, so a prompt error comes before an unknown-field error, as *Invalid definitions* orders them; what it returns is merged into `data` after the unknown-field check, so a client sending `blanks` is still refused. `Fib.from_prompt` gives `{"blanks": n}` (1 to 10, else the error is on `prompt`), and `data` is stored as `{correct, blanks}`. A second base hook `host_view(data)` (default: unchanged) is used by `polls.definition()`; `Fib.host_view` drops `blanks`, so `GET /polls/{id}` and the host's live `question` give back exactly the definition sent. No `public_view` override was needed: the base's "everything but `correct`" is exactly `{"blanks": n}`. Grading casefolds and collapses spaces; `groups`/`latest` come from D's `written_answers`, with `credit_of` only when scored (so D's third nit, "`credit_of` has no caller", is resolved). One-line text is `fib.one_line`, also used by `readable`. `seed/poll.json` gained a scored two-blank `fib` (6 questions now). `src/cli.py` unchanged: `simulate` gets `blanks` from the public view. No `README.md` change (nothing visible changes until unit E; until then the host and participant pages don't know how to draw a `fib`, including the seeded one). **Checks:** default run 572 passed (was 47 failed, 31 errors, 494 passed), so the whole default run is green; `-m redis` 2 passed in WSL (`wsl -d Ubuntu`, `~/pollan-venv/bin/pytest -m redis`); `node --check` passes on every `static/*.js`. **Not done:** the review pass. Next: review, merge `unit-C`, then unit E. **Review (`/code-review unit-C against ui-port`), same day:** one important finding, fixed in a second commit: the seeded `fib` crashed the participant page (`inputs['fib']` was undefined), so any demo that reached question 6 got stuck. **This takes part of unit E's participant work early**, in `static/participant.js` (outside C's files, at the user's request): `fillBlanks`, one box per blank (`maxlength` 128), restored from `saved`, *Submit* enabled once one box is filled, and `answerText` gives the one-line text. The boxes sit **under** the prompt, labelled "Blank N" when there are several, not inline in it. **For E:** moving the boxes into the prompt where each blank is (`front-end`'s look, splitting on `/_{3,}/`, including blanks inside code blocks) is still yours, along with `common.js` and the whole host side. The host page didn't crash on a `fib` (its tally falls through to D's written-answer view). Two nits left open: a scored `fib` tally grades each response up to three times and renormalizes the spellings each time (`count`, `credit_of`, `mean_credit`); `base.py`'s module docstring doesn't name *Invalid definitions*. `node --check` passes; no server code changed, so the test runs above still stand. Not checked by hand. |
| 2026-12-06 | Step 5, unit C (merged) | At the user's request, `unit-C`'s two commits (`3861900` and the review fix `226140e`) were squashed into one, `4975d8c`, and `ui-port` was fast-forwarded to it. Not done: a by-hand check of the participant page's `fib` boxes (`seed`, then a session on the sample poll up to question 6). The two review nits in the row above are still open. Next: unit E. |
| 2026-12-06 | Step 5, unit E | One commit on branch `unit-E` (from `ui-port` at `e618a57`), **not yet reviewed or merged into `ui-port`**. **`common.js`:** `fib` in `TYPE_TAGS` (`#fill-in-the-blank`) and `TYPE_NAMES`; `BLANKS` (`/_{3,}/g`) and `blankCount`; `rich(text, blank)` takes an optional `blank(i)` that supplies the node for blank `i`, counted through prose and code blocks alike (math is parsed around it). Without it `rich` is unchanged. **Participant page:** the boxes now sit **inline in the prompt where each blank is**, as the spec's item 9 says ("in the prompt's place for it"). Note that `front-end` didn't do this: it drew numbered markers in the prompt and put the boxes under it. Unit C's log row describes the inline look as `front-end`'s, which is wrong. `fillBlanks` draws the prompt itself and returns it as `prompt` (the input contract gained this optional field, and `render()` uses it). Enter moves to the next box and sends from the last one. If a box finds no blank in the rendered prompt (underscores on a ```` ``` ```` fence line, which `rich` drops), it goes under the prompt instead. **Host page:** `promptNodes(q)` draws a `fib`'s blanks as markers (numbered when there are several) in the live view, the summary and `questionList`. A scored `fib` shows `right` as one bar per blank, scaled to `responded`, plus the accepted spellings (live only, since the summary's questions carry no `correct`) and each `latest` entry's `credit` (`Credit 0.50`). Every `fib` shows D's cloud/list. **Deviation, following unit G's precedent for `mean_credit`:** on the live view, the bars, credits and accepted spellings wait for *Show answer*. The summary always shows them. An unscored `fib` shows only the cloud/list and, in the summary, "No accepted answers given: not scored." `questionList` gives the blank count and `accepts: stack; queue / line` or "not scored". The Polls tab's sample JSON has a `fib`. Presenter mode needed nothing new: names go through `person()`, and credits aren't names. `README.md` has a line about it. **Checks:** `node --check` passes on every `static/*.js`; `rich`'s blank placement was checked in node with a DOM stub (prose, code block, next to `$…$`, `my_var`/`__` left alone); default run 572 passed; `-m redis` 2 passed in WSL. **Not done:** the by-hand walkthrough (`seed`, `start --start-redis`, `simulate`; a scored and an unscored `fib`, live and in the summary; light, dark and presenter mode; a phone-width window; use a private window because of the `host.js` cache) and the review pass. Next: those, then merge `unit-E`, then unit F. **Same day, a by-hand try stuck on question 5:** the server had opened the `fib`, but the browser ran the new `host.js` with a cached pre-E `common.js` (`blankCount is not defined`), so the page never drew question 6 and *Next* got "this is the last question". Reproduced in node; a private window fixes it. Adding `Cache-Control: no-cache` was offered to the user and not yet answered. **Review (`/code-review unit-E against ui-port`), same day:** four important findings fixed in a second commit. (1) `rich` now counts the blanks on ```` ``` ```` fence lines (which it doesn't draw), so blank `i` on screen is always the server's blank `i`. A box whose blank is on a fence line goes under the prompt labelled "Blank N", and the inline boxes get their numbers as placeholders. Before this, the boxes shifted and answers were graded against the wrong blank. (2) A blank inside `$…$` or `$$…$$` no longer breaks the math: `withMath(text, next)` draws a math span with blanks as its pieces of math with the blanks between them, and the helper `withBlanks` does the splitting for prose, math and code. (3) `chart` takes a `bars` flag; a `fib`'s per-blank bars use it, so 7 to 10 blanks stay horizontal bars scaled to `responded` instead of the histogram. (4) The Enter that confirms an input-method word (`isComposing` / `keyCode` 229) no longer moves to the next box or sends. All four were checked in node with a DOM stub, using the review's own examples; the default run is still 572 passed. **Nit left open:** the live view's wait for *Show answer* (bars, credits, spellings) isn't in the spec's item 9; the user should agree and update the spec, or have them show at once. |
| 2026-12-06 | Step 5, unit E (merged) | `ui-port` fast-forwarded to `unit-E` (`3d93c41`, two commits: `6d20731` and the review fixes) at the user's request, not squashed. Not done: the by-hand walkthrough (a scored and an unscored `fib`, live and in the summary; light, dark and presenter mode; a phone-width window; in a private window). Still open: the review nit (the live view's wait for *Show answer* isn't in the spec) and whether the server should send `Cache-Control: no-cache`. Next: unit F. |
| 2026-12-06 | Step 5, unit F | One commit on branch `unit-F` (from `ui-port` at `d0427f8`), **not yet reviewed or merged into `ui-port`**. New `static/builder.js` (loaded before `host.js`), ported from `front-end`'s `pollBuilder()` but building the spec's JSON. **The design point:** the builder sends exactly what was typed, empty boxes and all (it doesn't drop empty rows as `front-end` did), so every `field` the server returns names a box on screen. Each input carries its field path in `data-f` (`title`, `questions[2].options[1]`, `questions[3].min`, `questions[5].correct[1][0]`), which is also how the cursor comes back after a redraw. An error goes beside its box, with a red border, and is cleared by typing in that box. A path with no box of its own falls back to the nearest enclosing part: an `mcq`'s `correct` goes to its hint line, and `questions` goes to the add-question row. The only browser-side limits are on adding rows (100 questions, 10 options, 20 spellings) and `maxlength` on text boxes; the server checks everything else. A `fib` sends `correct` only when some spelling box is filled, and sends one list per blank in the prompt; spelling lists past the last blank are kept in the draft so deleting a blank and typing it again keeps them. **Polls tab:** a Builder / JSON switch (`pollsMode`, page-only, default Builder). The JSON box is unchanged. Picking a saved poll shows its preview with *Edit in the builder* (unused) or *Edit a copy in the builder* (used: `POST /polls/{id}/duplicate`, then the builder's *Save changes* `PUT`s the copy), plus Rename, Duplicate and Delete in both modes. After any save the builder edits the saved poll, so *Save changes* `PUT`s it and *Save as new poll* `POST`s again. Renaming the poll being edited updates the builder's title; deleting it turns the draft into a new poll. The draft is kept in `localStorage` (`pollan.builder`) with an `unsaved` flag, and loading another poll or *New poll* asks first only when something is unsaved (asked before duplicating, so a no makes no copy). `README.md` has a line about the builder. The spec's *Changes `static/` needs* status line now says all nine items are done (it still said the builder and item 9 were not). **Checks:** `node --check` passes on every `static/*.js`. The default run is 572 passed and `-m redis` is 2 passed in WSL; no server code changed. There's no jsdom in the repo, so the page was driven in jsdom installed in a scratch folder, against a real app on fakeredis (31 checks). Built and saved a poll with every type, including a scored and an unscored `fib`, and compared what the server stored. Also set off ten field errors (empty and repeated option, slider `min`/`max`/`correct`, repeated and empty spelling, empty prompt, empty title, a `fib` with no blank, title taken) and checked each sits beside its box. Then edited an unused poll (`PUT`), ran a session, and edited a copy of the now-used poll. **Not done:** the by-hand walkthrough in a real browser, in light and dark mode (use a private window because of the cache), and the review pass. Next: those, then merge `unit-F`, then Step 6. **Review (`/code-review unit-F against ui-port`), same day:** the default run was 572 passed when the review came in. Of the 6 important findings, 5 were fixed in a second commit, and so were all 3 nits. (1) A save no longer loses what is typed while it is out: the builder is `inert` during the request, and if the draft changed anyway (another visit to the tab, another browser tab), the reply only sets which poll the draft edits and says the changes are not saved yet. (2) Deleting the poll being edited marks the draft unsaved, since it is then the only copy. (3) The slider boxes are text boxes with `inputmode=numeric`, and anything not made of digits is sent as typed, so the server refuses `4a` instead of the builder dropping `correct` and saving the slider unscored. (5) Enter with `keyCode` 229 (Safari's IME) adds no row, as on the participant page. (6) Renaming the poll being edited changes the builder's title only if it still has the old title. Nits: `mark` stops on a top-level field it can't shorten (it used to loop forever); an error beside a part (an `mcq`'s `correct`, the add-question row) clears on any input or change in its card; and a `storage` listener takes another tab's draft and redraws. **Finding (4) was wrong:** `style.css` already had `input.invalid, textarea.invalid` after the base input rule, so the title, prompt and slider boxes already got red borders. The redundant `.opt input.invalid` was dropped. The jsdom script gained 8 checks for these fixes (39 in all, all passing); `node --check` passes. No server code changed, so the test runs above still stand. Not checked by hand. |
| 2026-12-06 | Step 5, unit F (merged) | At the user's request, `unit-F`'s two commits (`5a18318` and the review fixes `233a637`) were squashed into one, `7551046`, and `ui-port` was fast-forwarded to it. Every unit of Step 5 is now merged. Not done: the by-hand walkthrough of the builder in a real browser, in light and dark mode, in a private window. Still open from earlier rows: the live view waiting for *Show answer* (unit E's nit, not in the spec), `Cache-Control: no-cache`, Q2, and the `f303ffa` fixes before Step 6. Next: Step 6. |
| 2026-12-06 | Step 6 (partial) | **Review of `origin/dev...ui-port` as one change** (30 files, about 2000 lines added). **Layering:** `logic/questions/` imports only `base`, `src.errors` and the standard library; `api/` is untouched. **Words:** no "student", "user" or "marks" in the added code. **Dead code:** no top-level JS or Python name is defined without being used. **Duplication:** `segmented` (`host.js`) and `theme.js`'s switch both build a `.seg` row; that's accepted, because `theme.js` loads in `<head>` before `common.js`. `answerText`'s `fib` line repeats `fib.one_line` in JS; the page can't call the server's. **Hidden answers:** the base `public_view` drops only `correct`, so a `fib`'s participant view is `{blanks}`. The `fib` tests cover live and reconnect. **Presenter mode, read in the code:** every place `host.js` draws a name, email, roster, device warning or attendance figure (the live flags and *Who answered*, the group member editor, the *Present* column, the summary's table, chips and device report) is skipped when it is on, and `responseList` names people only through `person()`. **New nits, not fixed:** (1) `msq.grade` dropped its `is_scored` guard, so it would divide by zero on an unscored `msq`; every caller checks `is_scored` first, so it can't happen today. (2) In `common.js`, if `renderTex` throws on a math span that contains blanks, the fallback draws the span again as text and asks `next()` for its blanks a second time, so later boxes would be numbered wrong. `renderTex` doesn't throw by design. **Checks:** default run 572 passed (Windows); `-m redis` 2 passed in WSL; `node --check` passes on every `static/*.js`. **Found:** `f303ffa` is already on `origin/dev` (pushed directly, author Jorge), so the 2026-12-02 decision that it reaches `dev` only through this PR no longer applies, and the PR doesn't need to call it out. A draft PR description was written but not posted; nothing was pushed (local `ui-port` is ahead of `origin/ui-port`). **Not done, for the user:** the by-hand walkthrough (every page in light, dark and presenter mode, a scored and an unscored `fib`, the builder, `simulate` with a few dozen participants, while actually sharing the screen); the decision on the live view's wait for *Show answer* (the spec's item 9 doesn't say it, while `README.md` does), so the docs box stays unticked; the `f303ffa` review findings, Q2 and `Cache-Control`; pushing and opening the PR. |
| 2026-12-07 | Step 6 (continued) | The user did the by-hand walkthrough and reports it looked good. The user decided to keep the live view's wait for *Show answer* (added to the spec's item 9) and not to send `Cache-Control: no-cache` (both under *Decisions*). Still open: the `f303ffa` review findings and Q2 (explained to the user, waiting on a choice), and pushing and opening the PR. |
| 2026-12-07 | Step 6, `start` fixes | The user chose Q2 (a), with the `f303ffa` review fixes in this PR. One commit on branch `start-fixes` (from `ui-port`), spec → tests → code. **Spec:** the `start` row checks `port` last (no Pollan answering, port free) and waits up to 30 s for a Redis still loading; *Storage* says one Redis serves one data folder; the `reset` row no longer says it wipes Redis. `README.md` and an `AGENTS.md` gotcha match. **Tests** (`test_server_cli.py`, all four were red first for the right reason): a second `start` while Pollan runs is refused and sends Redis nothing but PING; the same with `--start-redis`, before it launches `redis-server`; a `port` held by something else is refused; a Redis answering `-LOADING` three times is waited for. They use `PingOnlyRedis`, a socket stand-in that speaks just enough RESP3 for redis-py 8's handshake (`HELLO 3`, `CLIENT …`). **Finding 4 (test edit, user OK'd with "these fixes"):** `test_start_real_redis.start_pollan` reads `stdout` in a thread, so its 20 s deadline always holds. **Code:** `cli._start` checks `server_is_running` and `_port_is_free(port, "0.0.0.0")` after Redis; `_port_is_free` uses `SO_EXCLUSIVEADDRUSE` on Windows instead of `SO_REUSEADDR`; `storage.redis.redis_answers` retries on `BusyLoadingError` until `START_TIMEOUT_SECONDS`. **Checks:** default run 576 passed on Windows (was 572, plus the 4 new); `test_server_cli.py` 18 passed in WSL too; `-m redis` 2 passed in WSL (one run failed while the Windows suite ran at the same time and passed three times alone; probably the two runs competing for ports or CPU, since WSL shares localhost with Windows). Not reviewed with `/code-review`. |
| 2026-12-07 | Step 6, review of `fa40f8e` | `/code-review fa40f8e`: 3 important findings, 3 nits. **Fixed:** the "already running" check now comes right after the database version, ahead of the Redis checks, so `start --start-redis` beside a running Pollan says so instead of suggesting dropping the flag (spec row reordered); `redis_answers`' docstring and the spec promise only to wait for a Redis that is listening but loading, not one that isn't listening yet; `start_pollan` stops waiting as soon as `start` exits. **Not reproduced:** "`SO_EXCLUSIVEADDRUSE` refuses a port with lingering connections on Windows". After a server-side close with connections in TIME_WAIT and FIN_WAIT_2, both an exclusive and a plain bind succeeded on this machine. **Open, for the user:** the port check doesn't stop a second `start` while the first is still in its startup (before it binds `port`), or after `config.toml`'s `port` was changed while Pollan runs. A lock held on the data folder would cover both. That's a new behavior, so it needs a spec change. CLI tests 45 passed, `-m redis` 2 passed in WSL. |
| 2026-12-07 | Step 6 (pushed) | The user confirmed the walkthrough covered presenter mode while sharing the screen; that box is ticked. `ui-port` pushed to `origin` at the user's request. **The PR is not opened yet** (the user asked to wait). Its draft description is in the conversation's scratchpad, not the repo. When it's opened, it must credit `5d92f57` and Riley Parson, say that past sessions are re-graded, and cover the `start` fixes. Still open: the data-folder lock question from the row above. |
| 2026-12-07 | Step 6 (the gap) | The user chose not to add a data-folder lock (see *Decisions*). The spec's `start` row now names the gap: the check is on `port` only, so it misses a first instance still in its startup and one moved to another `port`. The PR draft says the same. Only the PR is left. |
| 2026-12-07 | Step 6 (done) | PR #16 opened, `ui-port` → `dev`: https://github.com/Pollan-App/prototype-v2/pull/16. Its description credits `5d92f57` and Riley Parson, warns that past sessions are re-graded, and covers the `start` fixes and their known gap. `f303ffa` was already on `dev`, so the PR doesn't carry it. **For later conversations on Windows:** `gh` is at `C:\Program Files\GitHub CLI\gh.exe`, and Claude Code's sandbox hides its keyring sign-in, so `gh` calls need the sandbox turned off. Every step of this plan is done. Left for later, outside this port: the bugs on `dev` from the 2026-12-04 review, the data-folder lock, and the review nits listed in earlier rows. |

## Open questions (raised 2026-12-04, for the user)

None open. Q2 was answered on 2026-12-07 (see *Decisions*).

## Decisions (made 2026-12-02)

These are settled. Don't reopen them without the user.

- **Partial credit, the same way across types.** A question's credit is the fraction of its parts answered correctly, from 0 to 1. A participant's score is the sum of their credits.

  | Type | Credit |
  |---|---|
  | `fib` | blanks right ÷ blanks |
  | `msq` | (correct options ticked − wrong options ticked) ÷ correct options, never below 0. Ticking every option earns nothing |
  | `order` | items in their correct position ÷ items |
  | `mcq`, `slider` | 1 or 0, as now |

  `fib` was all-or-nothing on `front-end`, so the old `fib` tests are translated with this rule. `msq` and `order` are exact match on `dev` today, so this also changes behavior already on `dev` (see Step 2).

  Examples: `msq` with correct {A, C} among A–E: ticking A, C → 1; A → 0.5; A, C, D → 0.5; A, B → 0; A–E → 0. `order` with correct 1 2 3 4: answering 1 2 4 3 → 0.5; 2 3 4 1 → 0. That last case is a known trade-off of counting items in place, chosen because it is simple to explain.
- **Rounding:** credits and scores are rounded to 2 decimals only when shown and in the CSVs. Sums are always taken from the unrounded values.
- **`results.csv`:** the `correct` column (`yes`/`no`) is renamed `credit`. It holds a number from `0` to `1` with 2 decimals, and is empty when the question is not scored.
- **Presenter mode only hides things on screen.** It exists so the host can share their screen with participants. The host page still receives names; presenter mode only keeps them off the screen. No server change.
- **The written-answer list keeps `front-end`'s behavior:** up to 500 answers, newest first, with a fixed cap (not a config key). On `dev` this means raising the `frq` tally's `latest` cap from 50 to 500 and giving `fib` the same `latest`. Each scored entry carries its `credit`, which replaces `front-end`'s `marks`. The summary reuses the tally, so the list also shows after the session.
- **The shape of a `fib` question** follows `front-end`, in JSON:
  - Blanks are marked in the prompt with three or more underscores (`___`).
  - `correct` holds one list of accepted spellings per blank, e.g. `[["stack"], ["queue", "line"]]`. If omitted it is returned as `[]`, and the question is not scored.
  - Limits: 1 to 10 blanks, 1 to 20 accepted spellings per blank, 128 characters per blank.
  - Matching ignores capitals and extra spaces.
- **A `fib` submission** is a list of texts, one per blank, with at least one filled in. A plain string is refused (`front-end` accepted one when there was a single blank).
- **The `fib` tally** has one bar per blank, counting how many got that blank right, plus the written-answer list. An unscored `fib` shows only the list.
- **Showing credit live:** every scored question's tally gets `mean_credit`, the average credit of its responses (`null` with none). The host page shows it as a percentage.
- **Old sessions are re-graded.** Results are computed on demand, so once partial credit ships, past sessions' scores and CSVs change. This is accepted; mention it in the PR.
- **Simulated participants** answer `fib` with random words and almost always earn 0, as on `front-end`.
- **Added 2026-12-02 (Step 1):**
  - The `fib` tally also has `groups`, merged as in `frq`, so the host page can draw the word cloud as on `front-end`.
  - A `fib` response reads as one line the way it did on `front-end`: a single blank is its text; several are joined with `" | "`, and an empty blank shows as `–`. This is used in `groups`, `latest` and `results.csv`.
  - Spellings within a blank may differ in case or spacing (`["stack", "Stack"]`, `["a b", "a  b"]`). Only exact duplicates after trimming are refused, as with options.
- **Added 2026-12-06 (unit D, was Q1):** answers in `latest` with the same timestamp are in reverse email order. Arrival order, the old recommendation, isn't stored anywhere (Redis hash order isn't guaranteed, a resubmission overwrites its field, and an arrival number would need a schema change), and the email order makes the fixed tests pass however the timestamps fall. The spec's *Tallies* says so; no test was edited.
- **Added 2026-12-07 (Step 6):**
  - On the live view, what hints at the answer waits for *Show answer*: `mean_credit`, a `fib`'s per-blank bars, each entry's `credit` and the accepted spellings. The summary always shows them. This was unit G's and unit E's choice; the spec's item 9 now says so.
  - The server does **not** send `Cache-Control: no-cache`. Whoever checks pages by hand after a change uses a private window or clears the site's cache.
  - `f303ffa` is already on `origin/dev`, so the decision below about it no longer applies.
  - **Q2, two data folders on one Redis: option (a).** The spec and `README.md` say one Redis serves one data folder, and `start` refuses when Pollan already answers on `port`. A crash of one instance followed by a `start` of another data folder on the same Redis can still lose the crashed session's unflushed answers; this is accepted.
  - The `f303ffa` review fixes go in this port's PR, not a separate one.
  - No data-folder lock for now. `start`'s check on `port` misses a first instance still in its startup and one moved to another `port`; the spec and the PR name this gap instead.
- **Added 2026-12-02 (after Step 3):** `f303ffa` (the Step 0 `--start-redis` fix) gets no PR of its own. It stays first in `ui-port`'s history and reaches `dev` with the `ui-port` PR, whose description must call it out as a separate change. Don't recreate `redis-flag-spec`.
