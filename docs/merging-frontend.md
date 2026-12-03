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

- [ ] A and B can start right away and in parallel; they touch different code than C and D.
- [ ] G goes first among the backend units, because `fib` is built on credits. D can run alongside G. C follows G, and E and F follow C.
- [ ] Several units edit `static/host.js` (B, D, E, F, G). Run them one after another, or give each agent its own worktree and merge in order.
- [ ] Each plan ends with the same checklist: both pytest runs green, `node --check static/*.js`, docs updated (`README.md` and the `config.py` rules if a config key changes), and one commit per unit.

## Unit plans

*(Filled in by Step 4: one subsection per unit, A to G, naming its spec sections, the tests it must turn green, the files it may touch, the `front-end` files to use as a reference, and its checklist.)*

## Step 5: Implement and review each unit

One conversation per unit, in the order Step 4 sets. Start it with *"Read `docs/merging-frontend.md` and do unit X of Step 5"*.

- [ ] An agent implements one unit on its own branch or worktree, made from `ui-port`.
- [ ] A second pass reviews it against the spec and `AGENTS.md` (for example, with `/code-review`) before it merges into `ui-port`.
- [ ] Walk through the affected pages by hand (`README.md` has the demo setup).

## Step 6: Final pass over the whole thing

- [ ] Read the full diff `dev...ui-port` as one change. Check for duplicated helpers, glossary words, the layering rules and leftover dead code.
- [ ] Both pytest runs green, `node --check static/*.js` passes.
- [ ] Walk through every page in light, dark and presenter mode, as host and as participant, with every question type, including `simulate` with a few dozen participants.
- [ ] Check that no correct answers reach participants (the `fib` `public_view`) and that presenter mode hides every name, email, roster and attendance figure on screen. Check this while actually sharing the screen.
- [ ] The spec, `README.md` and `TODO.md` match what was built.
- [ ] Open the PR `ui-port` → `dev`, crediting `5d92f57` and its author. Its description also covers `f303ffa` (`start --start-redis`: without the flag, `start` uses a Redis already on `redis_port`), which reaches `dev` only through this PR (*Decisions*).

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
- **Added 2026-12-02 (after Step 3):** `f303ffa` (the Step 0 `--start-redis` fix) gets no PR of its own. It stays first in `ui-port`'s history and reaches `dev` with the `ui-port` PR, whose description must call it out as a separate change. Don't recreate `redis-flag-spec`.
