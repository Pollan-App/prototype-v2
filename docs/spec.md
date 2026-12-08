# Pollan spec (draft)

What the backend must do. Terms are defined in [GLOSSARY.md](../GLOSSARY.md); the reasons behind the big decisions are in [docs/adr/](adr/). This is a spec, not an implementation guide. Tests will be written from it, and the code from the tests.

The existing `static/` pages are the starting point for the API. Where they disagree with this spec (for example the `user` role and `first_name`/`last_name`), the spec wins and `static/` is updated to match.

## Product

Pollan runs on a Raspberry Pi behind a travel router with no internet. Participants join the network, sign in, and answer a host's polls on their own devices. The host sees responses arrive live, and afterwards gets attendance, the responses and exports.

## Deployment assumptions

- **One host.** A deployment has a single host account, who runs the whole system. Nothing is designed for several hosts sharing polls, groups or sessions.
- **Behind a reverse proxy.** nginx on the same machine forwards to the app, and it must set `X-Forwarded-For $remote_addr` on every location. The app trusts only 127.0.0.1 to forward: from it, the client address is the one in `X-Forwarded-For`; from anyone else the header is ignored. Two endpoints trust the loopback address (see *API: Loopback*), and loopback means the client address after that step. A proxy that does not send the header makes every request look local.
- **A closed room.** There is no login rate limiting or lockout. Argon2's cost is the only brake on password guessing.

## Rules

1. **One session at a time.** Starting a session while one is running is refused (409).
2. **Host-paced, forward only.** Exactly one question is open at a time. "Next" closes it and opens the following one. There is no going back and no timers. Starting a session opens its first question immediately, so a running session always has exactly one open question. "Next" on the last question is refused (409, "this is the last question; end the session"), and the last question is closed by ending the session. Closing a question runs in this order: mark it closed in Redis (from then on, answers to it get an `error` with code `question_closed`), run the final flush, then write `closed_at` to SQLite. If the flush fails, the question is reopened in Redis and nothing else changes.
3. **One response per participant per question.** Responding again replaces the earlier response (the last one wins). Responses are accepted only for the open question, and only from a participant allowed in the session.
4. **Who may join.** A session is either for one group (only the members of its roster may join) or has no group (any signed-in participant may join). Hosts can never join or answer: the participant socket and the answer path refuse the host role, and a host cannot be put in a group.
5. **Correct answers are optional and stay with the host.** A question may mark its correct answer. Participants never receive it during a session.
6. **Used polls are frozen.** A poll that has been run in a session cannot have its questions changed and cannot be deleted; it can be renamed and duplicated. Unused polls can be edited and deleted.
7. **Late joiners** see the current question when they connect.
8. **Scoring is optional and separate from attendance.** A question is scored when it has a correct answer (see *Question types*); `frq` is never scored. Each response to a scored question earns a **credit** from 0 to 1, the fraction of its parts answered correctly (the *Credit* column under *Question types*). A participant's score is the sum of their credits, out of the number of scored questions in the poll; a scored question they did not respond to adds 0. Credits and scores are kept unrounded, so sums are always taken from unrounded values, and they are rounded to 2 decimals only when shown and in the CSVs. A poll with no scored questions has no score. Scores never affect attendance, and attendance never affects scores.
9. **Attendance.** The host's configuration defines "present": `any` (responded to at least one question) or `fraction` (responded to at least `min_fraction` of the questions in the poll). The rule in force is copied into the session when it starts, and its attendance always uses that copy, so changing the configuration later never changes old attendance. Only responses count: connecting to the session is not recorded. Absent means a roster member who is not present. A session with no group has no roster, so everyone who responded is present and nobody is absent.
10. **Shared devices.** The browser reports a device fingerprint, an opaque string; the rules below do not care how it was produced, so the simple scheme used at first can be replaced by a dedicated library later. The check is per session: the first participant to answer from a device owns it for that session. When another participant answers from that device, the host gets an alert (`alert` policy), or that participant is refused and their socket is closed with 4403 (`block` policy). One participant answering from several devices is allowed and raises no alert.

## Data

| Entity | Fields |
|---|---|
| Account | `email` (primary key, lowercase), `password_hash`, `first_name`, `last_name`, `role` (`host` or `participant`) |
| Token | `token_hash` (SHA-256), `email`, `expires_at`. Only the hash is stored |
| Group | `id`, `name` (unique, renamable), and a set of participant emails. A group used by any session cannot be deleted |
| Poll | `id`, `title` (unique ignoring case), `created_at`, `creator` |
| Question | `id`, `poll`, `position`, `type`, `prompt`, plus the fields of its type |
| Session | `id`, `poll`, `group` (null means no group), `status` (`running` or `ended`), `current_question`, `start_time`, `end_time`, `participation_mode`, `participation_min_fraction` (the rule copied at start) |
| Session question | which questions a session opened, with `opened_at` and `closed_at` |
| Response | `session`, `question`, `participant`, `submission`, `timestamp`, `fingerprint`. One per participant per question |

SQLite holds all of it, and [src/storage/schema.sql](../src/storage/schema.sql) is the authoritative definition. Question-type fields live in one JSON `data` column, so a new type needs no schema change. A session copies its group's members into its roster when it starts, so later edits to a group never change who may join it or old attendance. Redis holds only the live state, response buffer and events of the running session (see ADR 0001).

## Storage

**SQLite** is opened on every connection with `foreign_keys = ON`, `journal_mode = WAL`, `synchronous = NORMAL` and `busy_timeout = 5000`. Requests use a short-lived connection each. One background thread runs the flush and writes each batch in a single transaction. `schema.sql` sets `PRAGMA user_version = 1`. There are no migrations while this is a prototype: if the file's version differs from the code's, `start` refuses and says to run `reset`.

**Redis** listens on `127.0.0.1:redis_port` (default 6391). By default `start` uses a Redis that is already running there, managed outside Pollan (for example by a system service), and leaves it running when Pollan stops; that Redis should run append-only with `everysec`, or the durability below does not hold. With `--start-redis`, Redis is instead a child process of `start`, with its data in `data/redis/`, append-only mode on and `everysec`, and it stops when Pollan stops. Keys have fixed names under the `pollan:live:` prefix, with no session id or data folder in them, so **one Redis serves one data folder**: two Pollan setups with different data folders must not share a `redis_port`, or each deletes the other's live session at startup. The state hash stores the `session_id`, and startup checks it against SQLite, discarding keys that don't match. Ending a session deletes every `pollan:live:*` key. `reset` empties `data/redis/`; keys left in a Redis that Pollan did not start are deleted at the next `start`, because no session is running then. While a session runs, Redis holds:

- the open question's public view (so participants and late joiners need no SQLite read), whether it is closed, and its correct answer if it has one, host-only
- the roster, as a set of emails (absent when the session has no group)
- every participant's raw response to every question of the session, as `{submission, timestamp, fingerprint}`, so the host's live view can show who answered what and not only counts
- the set of responses not yet flushed
- the fingerprint map and the alerts
- who has connected or responded (for the host's `people` list in a session with no group)
- the event channel

The keys, all under `pollan:live:`:

| Key | Type | Holds |
|---|---|---|
| `state` | hash | `session_id`, `question_id`, `position`, `total`, `closed` |
| `question:public` | string | JSON sent to participants |
| `question:correct` | string | the question's `correct` value as JSON, host only |
| `roster` | set | emails; absent with no group |
| `responses:<question_id>` | hash | email to JSON `{submission, timestamp, fingerprint}` |
| `unflushed` | set | `<question_id>:<email>` |
| `devices` | hash | fingerprint to the email that owns the device this session |
| `alerts` | list | JSON alerts |
| `seen` | set | emails that connected or responded |
| `events` | pub/sub channel | wakes the websockets |

Responses are stored raw and never graded when written. Grading happens when the host's view and the results are built.

**Acknowledgement and durability.** `answer_ack` is sent once the response is in Redis, not in SQLite. With append-only `everysec`, a power cut can lose up to about a second of acknowledged responses. The flush runs every `flush_interval_seconds`, and always completes before a question closes ("next") and before a session ends.

**Timestamps** are set by the server, never taken from the client: UTC ISO 8601 with milliseconds (`2026-11-23T14:05:09.123Z`). A resubmitted answer gets a new timestamp. The Pi's system clock is the source of time. No rule depends on timestamps for ordering: a resubmitted response replaces the earlier one in arrival order.

**Deletion.** Participants are never deleted through the API. A poll can be deleted only while unused, and a group only while no session has used it. Sessions and responses are never deleted, except by `reset`. This keeps old summaries and exports reproducible.

**Stored submissions** are JSON: `mcq` an integer (the option index), `msq` a sorted list of integers, `order` a list of integers in the participant's order, `slider` an integer, `frq` a string, `fib` a list of strings, one per blank. Each type's class validates its own submission before it is written. A bad one gets an `error` with code `invalid_submission` and one of these fixed reasons:

- `mcq`: a whole number that is a valid option index.
- `msq`: a list of valid indexes with no duplicates and at least one item (an empty list is refused).
- `order`: an exact permutation of all the option indexes.
- `slider`: a whole number from `min` to `max`.
- `frq`: a string, non-empty after trimming and at most 512 characters; it is stored trimmed.
- `fib`: a list with exactly one string per blank, each at most 128 characters after trimming, with at least one non-empty after trimming (others may be left empty, as in `["a", ""]`). A plain string is refused, even when the prompt has one blank, as are `null`, an object, a list of the wrong length and a list with an item that is not a string. Each item is stored trimmed.

An answer whose `question_id` is not the open question gets `question_closed`.

**Starting up.** `start` checks SQLite for a `running` session. If there is none, it starts normally. If there is one, it brings it back with everything it can: if Redis holds the same `session_id`, it resumes as is; otherwise it rebuilds the open question, the roster, the flushed responses and the fingerprint map from SQLite. Responses that were never flushed are lost, and alerts already raised are not raised again. Participants' pages reconnect by themselves, and the host sees the session as running.

**When Redis fails.** Redis runs on the same machine, so this should be rare. There is no fallback to SQLite, because two write paths mean two sets of bugs. A participant's answer gets an `error` with code `unavailable` and the page keeps the answer for a retry. "Next" and "End" are refused with a 503 if the flush cannot complete. The host sees a "storage unavailable" banner.

**Ending a session** runs in this order: close the open question in Redis, final flush, write its `closed_at`, set `status = 'ended'` and `end_time`, delete the `pollan:live:*` keys. If the flush fails, nothing changes and the session stays running. Because the keys are deleted last, repeating `end-session` after an interruption is always safe.

**The host's live view** is recomputed from the raw Redis responses on every event. There are no incremental counters, so there is one source of truth. By default an update is sent after every response. `host_view_max_updates_per_second` can cap that if bursts turn out to be too much for the Pi (to be measured). With a cap, an event after a quiet spell is still sent at once, and events arriving within the interval are combined into one update at its end, so nothing waits longer than one interval.

**Device check.** The fingerprint is checked on every answer. It records `(email, fingerprint)` in Redis, and the stored `responses.fingerprint` feeds the post-session report. With `alert`, the host is notified; with `block`, the answer is refused with the error code `device_blocked`.

## Question types

Every type is one class with the same four capabilities: `validate` (check a definition and a submission), `grade`, `tally`, and `public_view` (the definition without the correct answer). `correct` is optional on every type that has it, and a question without one is not scored. Adding a type means adding one class. A question is JSON, and only `type` and `prompt` are shared:

```json
{"type": "mcq",    "prompt": "What is 2+2?", "options": ["3","4"], "correct": [1]}
{"type": "msq",    "prompt": "...",          "options": ["2","3","4"], "correct": [0,2]}
{"type": "frq",    "prompt": "..."}
{"type": "slider", "prompt": "...",          "min": 0, "max": 30, "correct": 21}
{"type": "order",  "prompt": "...",          "options": ["O(1)","O(log n)","O(n)"]}
{"type": "fib",    "prompt": "A ___ is LIFO; a ___ is FIFO.", "correct": [["stack"], ["queue", "line"]]}
```

| Type | Participant submits | Scored when | Credit |
|---|---|---|---|
| `mcq` | the index of one option | `correct` is non-empty | 1 if it is one of the options in `correct` (several may be), else 0 |
| `msq` | a list of option indexes | `correct` is non-empty | (correct options ticked − wrong options ticked) ÷ options in `correct`, never below 0 |
| `frq` | text, at most 512 characters | never | |
| `slider` | a whole number from `min` to `max` | `correct` is set | 1 if it equals `correct`, else 0 |
| `order` | the options' indexes, in the original numbering, in the participant's order | always | options in their correct position ÷ options |
| `fib` | one text per blank, at most 128 characters each | `correct` is non-empty | blanks right ÷ blanks |

Credit examples. `msq` with `correct` A and C among A to E: ticking A and C earns 1; A alone, 0.5; A, C and D, 0.5; A and B, 0; all five, 0. `order` whose correct order is 1 2 3 4: answering 1 2 4 3 earns 0.5, and 2 3 4 1 earns 0 (no item is in its place, although three keep their relative order; counting items in place is chosen because it is simple to explain).

**Fill in the blank (`fib`).** A blank is a run of three or more underscores anywhere in the prompt, code included (`for i in ___(3):` has one). `__` is not a blank, and neither are the underscores in `my_var` or `_x_y_`. `correct` holds one list of accepted spellings per blank, in the order the blanks appear. A blank is right when the participant's text for it equals one of that blank's spellings, ignoring case (Unicode casefolding) and spacing (trimmed, every inner run of whitespace taken as one space). Position matters: texts swapped between blanks are wrong, and an empty blank is never right. With `correct` `[["Stack"], ["queue", "line"]]`, the submission `["  stack ", "LINE"]` earns 1, `["stack", "pile"]` earns 0.5 and `["queue", "stack"]` earns 0; with `[["a b"], ["x"]]`, `["A    B", "x"]` earns 1. A `fib` without `correct` is not scored and only collects texts. Participants get the prompt and the number of blanks (`blanks`), never `correct` or any spelling.

**One-line text.** Wherever a `fib` response is shown as a single line (`groups`, `latest`, and the `response` column of `results.csv`), a single blank is its text, and several are joined with `" | "`, an empty blank showing as `–` (U+2013): `Paris`, `stack | line`, `x | –`.

**Shuffling `order`.** When an `order` question opens, the server shuffles its options once for that session, and the shuffle is part of the question's public view, so every participant, late joiner and reconnecting page sees the same order. The shuffle never equals the correct order (unless there is only one option). Submissions always use the original indexes.

**Tallies.** Each type's `tally` produces what the host's live view and the summary show, so both always agree:

- `mcq`, `msq`: `{labels, counts, correct}`: the options, the number of responses choosing each (an `msq` response counts once for every option it ticks), and the correct indexes (empty when none).
- `slider`: `{values: [[value, count], ...], correct}`, sorted by value, listing only values someone chose; `correct` is `null` when not set.
- `order`: `{labels, mean_position}`: for each option, in original order, its average position (1 = first) across responses. The correct order is the question's own option order.
- `frq`: `{groups: [{text, count}], latest: [{email, first_name, last_name, text, timestamp}]}`. Groups merge responses equal after trimming, lowercasing and collapsing spaces, and show the most common spelling. `latest` is the written-answer list: newest first, at most 500 (a fixed cap, not a setting). Answers with the same timestamp are in reverse email order.
- `fib`: `{blanks, right, groups, latest, mean_credit}`. `blanks` is the number of blanks, and `right` has one count per blank, in order, of the responses that got that blank right. `groups` and `latest` are as for `frq`, using each response's one-line text, and groups merge with the same normalization (so `" Queue "` and `"queue"` count as one). Each `latest` entry of a scored `fib` also carries the response's `credit`. An unscored `fib` has only `{blanks, groups, latest}`: no `right`, no `mean_credit`, and no `credit` in `latest`.
- **Every scored question** (all the types above except `frq`, whenever the question is scored) also has `mean_credit`: the average credit of its responses, unrounded, or `null` with no responses. The host page shows it as a percentage. An unscored question's tally has no `mean_credit` key.

A tally with no responses (a question just opened, or never opened) keeps its usual shape with nothing counted: `mcq` and `msq` counts are all 0, a `slider`'s `values` is `[]`, `frq` and `fib` `groups` and `latest` are `[]`, a `fib`'s `right` is all 0, each `order` `mean_position` is `null`, and `mean_credit` is `null`.

Prompts are plain text. LaTeX and code are rendered by the frontend.

**Limits.**

- Poll: title trimmed, 1 to 120 characters, unique ignoring case; 1 to 100 questions (an empty poll cannot be saved, so a session never starts on one).
- Prompt: 1 to 2000 characters after trimming. Prompts and options are stored trimmed.
- `mcq`, `msq`, `order`: 2 to 10 options, each 1 to 200 characters after trimming, no duplicates (compared after trimming, case-sensitive).
- `correct` for `mcq` and `msq`: unique, valid option indexes. An `mcq` may have several.
- `slider`: whole numbers, `min < max`, `max - min` at most 1000, and `correct` (optional) within the range. When `min < max` fails, or the range is too wide, the error is on `max`.
- Whole numbers and indexes are JSON integers: `1.5`, `"1"` and `true` are refused.
- An omitted `correct` is returned as `[]` for `mcq`, `msq` and `fib` and as `null` for `slider`. `order` and `frq` have no `correct` field.
- `frq`: responses of at most 512 characters.
- `fib`: the prompt has 1 to 10 blanks; with none, or more than 10, the error is on `questions[i].prompt`. When `correct` is given, it is a list with exactly one list of spellings per blank; when it is not a list, or has the wrong length, the error is on `questions[i].correct`, and the message names both counts ("the prompt has 2 blanks but correct has 1"). Each list holds 1 to 20 spellings, or the error is on `questions[i].correct[j]`. Each spelling is text of 1 to 128 characters after trimming, with no exact duplicates in its list (compared after trimming, case-sensitive, as options are: `["stack", " stack "]` is refused, `["stack", "Stack"]` and `["a b", "a  b"]` are not); the error is on `questions[i].correct[j][k]`. Spellings are stored trimmed. A `fib` has no `options` field. Responses are at most 128 characters per blank.

**Invalid definitions** are refused with 400 and the **first** error found, in request order: the title, then each question in turn (its type, its prompt, then its type's fields). `field` is a path into the request, such as `questions[2].options[1]`, and the message says it in words ("option 2 of question 3 is empty"). Unknown fields (`"corect"`, or `options` on an `frq` or a `fib`) and unknown types are refused the same way, so a typo never silently drops a correct answer.

## Accounts and login

- Registration creates a `participant` and signs them in. Hosts are created locally with the CLI `create-host`, never through the API.
- **Email.** Trimmed and lowercased as a whole, at registration and at login, so `Ann@X.edu ` signs in as `ann@x.edu`. It must contain one `@` with something on both sides. When `registration_email_domain` is set, the part after `@` must equal it exactly (subdomains do not match); an empty domain allows any email.
- **Password.** At least `min_password_length` and at most 128 characters, with no other rules. The cap keeps argon2 from being fed huge inputs.
- **Names.** `first_name` and `last_name`, each trimmed and 1 to 64 characters, not unique. People are listed by last name, then first name, ignoring case. Wherever the host sees a name (live view, summary, CSVs), the email is shown next to it.
- **Who exists.** Login never reveals whether an account exists: an unknown email and a wrong password get the same 401, "wrong email or password". Registration does reveal it (409, "this email is already registered"), which is accepted on a closed LAN.
- **Tokens.** Sign-in returns a token. Tokens expire after `token_ttl_hours` and are never renewed. Several devices may be signed in at once, and signing out deletes just that token. An expired token is deleted when it is next presented, and `start` deletes every expired token. `reset` deletes all tokens with everything else, so open pages get 401 or 4401 and return to sign-in.
- Login works for both roles and returns the role. Each page accepts one role and tells the other to use the other page.
- A websocket checks the token when it connects and again on every `answer`. An expired token gets an `error` with code `unauthorized` and the socket is closed with 4401; the page sends the participant to sign in again.
- Passwords and hashes are never returned by any endpoint.

## Configuration

`data/config.toml`, read at startup. `data/config.example.toml` is committed as the template, and its values are the defaults. If `config.toml` is missing, `start` runs on the defaults and says so. If a value is invalid or a key is unknown, `start` refuses and names the key.

| Key | Default | Valid |
|---|---|---|
| `host` | `0.0.0.0` | an IP address to bind. A deployment behind nginx sets `127.0.0.1`, so the app cannot be reached around the proxy, and sets `public_url` too |
| `port` | 8000 | 1 to 65535 |
| `redis_port` | 6391 | 1 to 65535, not equal to `port` |
| `public_url` | empty | empty, or an `http://` or `https://` URL (see `/info`) |
| `registration_email_domain` | empty | empty (any email), or a domain without `@` |
| `min_password_length` | 8 | 6 to 128 |
| `token_ttl_hours` | 12 | 1 to 168 |
| `fingerprint_policy` | `alert` | `alert` or `block` |
| `flush_interval_seconds` | 1 | 0.2 to 10 |
| `host_view_max_updates_per_second` | 0 (no cap: an update after every event) | 0 to 20 |
| `participation.mode` | `any` | `any` or `fraction` |
| `participation.min_fraction` | 0.5 | above 0, at most 1 |
 The host page shows the effective participation rule and does not edit it yet.

`data/` is tracked, but only for `config.example.toml`. The runtime files in it (`pollan.db`, `redis/`, `config.toml`) are gitignored.

## API (from `static/`, to be confirmed endpoint by endpoint)

Authenticated calls send `Authorization: Bearer <token>`. Request and response bodies are JSON.

| Area | Endpoints |
|---|---|
| Info | `GET /info` (the address participants open; no sign-in) |
| Auth | `POST /auth/register`, `/auth/login`, `/auth/logout`, `GET /auth/me` |
| Groups (host) | `GET /groups`, `POST /groups`, `GET`/`PATCH`/`DELETE /groups/{id}`, `PUT /groups/{id}/members`; `GET /participants` |
| Polls (host) | `GET /polls`, `POST /polls`, `GET`/`PUT`/`PATCH`/`DELETE /polls/{id}`, `POST /polls/{id}/duplicate` |
| Sessions | `GET /sessions` (host), `GET /sessions/current` (anyone signed in), `POST /sessions` (host), `POST /sessions/current/next` (host), `POST /sessions/current/end` (host, or loopback) |
| Results (host) | `GET /sessions/{id}/summary`, `/export/results.csv`, `/export/attendance.csv`, `/export/scores.csv` |
| Server (host, or localhost) | `POST /server/stop` |

**Errors** always have one shape, `{"error": "<message for people>", "field": "<input name>"}`, where `field` is present only when one input is at fault. FastAPI's own 422 validation response is replaced by this. Status codes:

| Status | Meaning |
|---|---|
| 400 | invalid input |
| 401 | not signed in, or the token is unknown or expired |
| 403 | signed in, but the wrong role |
| 404 | not found |
| 409 | conflicts with the current state (already registered, a session running, a used poll, ...) |
| 503 | storage unavailable |

**Auth endpoints**

| Endpoint | Request | Success | Errors |
|---|---|---|---|
| `POST /auth/register` | `{email, password, first_name, last_name}` | 201, the same body as login | 400 (with `field`), 409 already registered |
| `POST /auth/login` | `{email, password}` | 200 `{token, expires_at, account: {email, first_name, last_name, role}}` | 400 missing field, 401 wrong email or password |
| `POST /auth/logout` | none | 204, even if the token was already invalid | none |
| `GET /auth/me` | none | 200 `{email, first_name, last_name, role}` | 401 |

**Info**

`GET /info` needs no sign-in and returns 200 `{participant_url}`. The address is `public_url` from the configuration when set; otherwise `http://<ip>:<port>/`, where `<ip>` is the server's LAN address on its default route; `null` if neither can be found.

**Groups and participants** (host only: 401 without a token, 403 for a participant)

| Endpoint | Request | Success | Errors |
|---|---|---|---|
| `GET /groups` | none | 200 `[{group_id, name, size, used}]` | |
| `POST /groups` | `{name, members: [email, ...]}` (`members` optional) | 201, the group as `GET /groups/{id}` returns it | 400, 409 name taken |
| `GET /groups/{id}` | none | 200 `{group_id, name, used, members: [{email, first_name, last_name}]}` | 404 |
| `PATCH /groups/{id}` | `{name}` | 200, the group | 400, 404, 409 name taken |
| `PUT /groups/{id}/members` | `{members: [email, ...]}`, replacing the whole set | 200, the group | 400, 404 |
| `DELETE /groups/{id}` | none | 204 | 404, 409 used by a session |
| `GET /participants` | none | 200 `[{email, first_name, last_name, group_ids}]`, participant accounts only, sorted by last name then first name, unpaged | |

- `used` is true once any session has used the group, which is when it can no longer be deleted.
- **Names** are trimmed, 1 to 64 characters, and unique ignoring case. A used group can still be renamed; summaries refer to it by id and show its current name.
- **Members.** "Assigning" means replacing the whole member list: the page sends the full set it shows. Emails are normalized as at login, and duplicates are merged. If any email is unknown or belongs to the host, nothing changes and the answer is 400 with `field: "members"` and a message naming those emails. Editing a group never changes the roster of a session already started.

**Polls** (host only)

| Endpoint | Request | Success | Errors |
|---|---|---|---|
| `GET /polls` | none | 200 `[{poll_id, title, created_at, question_count, used}]` | |
| `POST /polls` | `{title, questions: [...]}` | 201, the poll as `GET /polls/{id}` returns it | 400, 409 title taken |
| `GET /polls/{id}` | none | 200 `{poll_id, title, created_at, used, questions: [{question_id, position, type, prompt, ...the type's fields, correct included}]}` | 404 |
| `PUT /polls/{id}` | `{title, questions: [...]}`, replacing the whole poll | 200, the poll | 400, 404, 409 used or title taken |
| `PATCH /polls/{id}` | `{title}` | 200, the poll | 400, 404, 409 title taken |
| `DELETE /polls/{id}` | none | 204 | 404, 409 used |
| `POST /polls/{id}/duplicate` | `{title}` (optional) | 201, the new, unused poll | 400, 404, 409 title taken |

- A poll is edited whole: there are no endpoints for single questions. Positions follow the order of the `questions` array, and question ids are issued anew on every `PUT`, which is safe because only unused polls can be replaced.
- `PATCH` renames, and works on used polls too: the title is a label, and summaries refer to polls by id.
- A duplicate without a title is called `<title> (copy)`, then `<title> (copy 2)`, and so on.

**Sessions**

| Endpoint | Who | Request | Success | Errors |
|---|---|---|---|---|
| `POST /sessions` | host | `{poll_id, group_id}` (`group_id` may be `null`) | 201, the session as `GET /sessions` lists it; question 1 is open | 400, 404 poll or group, 409 a session is running |
| `GET /sessions` | host | none | 200 `[{session_id, poll_id, title, group_id, group_name, status, start_time, end_time, present, roster_size}]`, newest first | |
| `GET /sessions/current` | anyone signed in | none | 200 `{session: null}`, or `{session: {session_id, title, group_name, allowed}}` | |
| `POST /sessions/current/next` | host | none | 200 `{position, total}` | 404 no session, 409 last question, 503 |
| `POST /sessions/current/end` | host, or loopback | none | 200 `{session_id}` | 404 no session, 503 |

- `allowed` tells a participant's page, before it connects, whether they are on the roster (always true with no group; false for the host).
- `roster_size` is `null` for a session with no group. `present` follows the attendance rule.


**Loopback.** The loopback address is checked against the client address: the connecting address, or, when that is 127.0.0.1, the address in `X-Forwarded-For` if one is sent (see *Deployment assumptions*). A request whose client address is loopback is local; a forwarded LAN client is not, and a forged `X-Forwarded-For` from any other address is ignored. Exactly two endpoints accept a request from the loopback address without a token: `POST /sessions/current/end` and `POST /server/stop`. They are what the CLI's `end-session` and `end-server` call (ADR 0002). Every other endpoint needs a token, from anywhere, except `GET /info`, `POST /auth/register` and `POST /auth/login`.

**Results** (host only). The Excel workbook is dropped for now.

| Endpoint | Success | Errors |
|---|---|---|
| `GET /sessions/{id}/summary` | 200, the summary below | 404 |
| `GET /sessions/{id}/export/results.csv` | 200, `text/csv`, as an attachment | 404 |
| `GET /sessions/{id}/export/attendance.csv` | 200, `text/csv`, as an attachment | 404 |
| `GET /sessions/{id}/export/scores.csv` | 200, `text/csv`, as an attachment | 404, 409 the poll has no scored questions |

```
{session: {session_id, title, group_id, group_name, status, start_time, end_time,
           rule: {mode, min_fraction}},
 questions: [{question_id, position, type, prompt, opened, responded, tally}],
 attendance: {question_total,
              present: [{email, first_name, last_name, responded}],
              absent:  [{email, first_name, last_name}]},
 scores: null | {scored_total,
                 participants: [{email, first_name, last_name, score}]},
 shared_devices: [{emails, responses}]}
```

- It works for a running session too, built from what is saved so far (`status` says which). `opened` is false for questions the session never reached. `tally` is the type's tally (see *Question types*).
- `question_total` is the number of questions in the poll. `rule` is the session's copy of the participation rule. `scores` is `null` when the poll has no scored questions; otherwise it lists every roster member and every participant who responded (absent ones at 0). `score` is the sum of the participant's credits, unrounded (see rule 8), and `scored_total` is the number of scored questions in the poll (as with attendance, every question in the poll counts, not only those opened). Lists are sorted by last name, then first name.
- `shared_devices` lists each device used by two or more participants, built from stored responses: `emails` sorted, and `responses` the number of stored responses from that device. Raw fingerprints are never shown. Answers refused under `block` were never stored, so they appear only in the live alert.

**CSV files** are UTF-8 with a BOM (so Excel reads accented names), named `pollan-<session_id>-<title-slug>-<kind>.csv`, where `<kind>` is `results`, `attendance` or `scores`. The slug is the title lowercased, with every run of characters other than `a-z` and `0-9` turned into one `-` and none at either end (`poll` if nothing is left). A cell starting with `=`, `+`, `-` or `@` gets a leading `'` against formula injection, unless the whole cell is a number (a slider's `-5` stays `-5`). Rows are sorted by last name, then first name, and in `results.csv` by question position first.

- `results.csv`, one row per response: `session_id, position, type, prompt, email, first_name, last_name, response, credit, timestamp`. `credit` is the response's credit with exactly 2 decimals (`1.00`, `0.50`, `0.00`), and empty for a question that is not scored. `response` is readable: option texts joined with "; " (`mcq`, `msq`), the number (`slider`), option texts joined with " > " (`order`), the text (`frq`), the one-line text (`fib`).
- `attendance.csv`, one row per participant: `email, first_name, last_name, status` (`present` or `absent`), `responded, question_total`. No score: attendance and scores are kept apart.
- `scores.csv`, one row per participant in `scores`: `email, first_name, last_name, score, scored_total`. `score` is the sum of credits, rounded to exactly 2 decimals (`2.50`, `3.00`).

Because results are computed on demand, sessions recorded before partial credit was introduced are re-graded by these rules.

**Server.** `POST /server/stop` (host, or loopback) answers 202 `{stopping: true}` and then shuts down: final flush, stop the app, then stop Redis if `start --start-redis` started it. It does **not** end a running session; the session stays `running` and the next `start` resumes it. Ctrl+C does the same. The host page warns before stopping while a session runs.

## Websockets

Both sockets take `{"type": "auth", "token": ...}` as the first message (a participant adds `"fingerprint"`, a non-empty string; without it the socket closes with 4400), within a timeout. A first message that is not JSON, is not of type `auth`, or has no `token` also closes with 4400; a token that is unknown or expired closes with 4401. Tokens stay out of URLs.

| Socket | Server to client | Client to server |
|---|---|---|
| `WS /ws/session/current` (participant) | `question`, `answer_ack`, `error`, `session_ended` | `answer` (`question_id`, `submission`, `fingerprint`) |
| `WS /ws/session/current/host` | `results`, `fingerprint_alert`, `session_ended` | none |

Every message is a JSON object with a `type` field.

**Participant messages**

- `question`: `{session: {session_id, title, group_name}, question: {question_id, position, total, type, prompt, options | min, max | blanks}, saved}`. Sent when the socket connects (so late joiners and reconnecting pages get the open question) and on every "next". For `order`, `options` comes in the session's shuffled order as `[{index, text}]`, `index` being the original numbering. For `fib`, `blanks` is the number of blanks. `saved` is this participant's stored submission for the question, or `null`. Correct answers are never included.
- `answer_ack`: `{question_id, submission, timestamp}`, once the response is in Redis. `submission` is the stored form (an `msq` list sorted, an `frq` text and each `fib` text trimmed), and any timestamp the client sends is ignored.
- `error`: `{code, detail}`, `detail` being a sentence fit to show. Codes: `invalid_submission`, `question_closed`, `unavailable`, `unauthorized`, `device_blocked`. After `unauthorized` the socket closes with 4401, and after `device_blocked` with 4403; after the others it stays open.
- `session_ended`: then the socket closes with 4410.

A participant not on the roster is closed with 4403 when connecting.

**Host messages**

- `results`, sent on connect and after every event (or as `host_view_max_updates_per_second` allows). Events are: a response, a participant socket connecting or closing, "next", and a device alert.

  ```
  {session: {session_id, title, group_name},
   question: {...the full definition, correct included, position, total},
   connected,           // participant sockets open right now
   people: [{email, first_name, last_name, answered}],
   responded, roster_size,
   shared_devices: [{emails}],
   tally}               // see "Tallies" under Question types
  ```

  With a group, `people` is the roster. With no group, it is everyone who has connected or responded in this session; it is live only and never stored, so attendance still counts responses alone. `roster_size` is `null` with no group.
- `fingerprint_alert`: `{email, also_seen_as: [emails], blocked}`. In `shared_devices`, each `emails` list is sorted.
- `session_ended`: then the socket closes with 4410.

Showing or hiding the correct answer is done in the host's page only; the server is not involved.

Close codes: 4400 bad first message, 4401 unauthorized, 4403 forbidden (wrong role, not in the group, device blocked), 4404 no session, 4408 auth timeout, 4410 session ended.

## Command line

| Command | Does |
|---|---|
| `start [-r/--start-redis]` | Checks, in this order and before launching anything, the configuration, the database version, that no Pollan already answers on `port` (so a second `start` doesn't reach a running instance's Redis), Redis, and that `port` is free. The check is on `port` only, so it misses a first instance still in its startup (resuming a session before it listens on `port`) and one running on another `port` after `config.toml` changed; a second `start` then rebuilds the live keys, and answers not yet flushed can be lost. Don't run `start` again until the first prints its address, and stop Pollan before changing `port`. Redis: without `--start-redis`, that a Redis answers PING on `redis_port` (one that is listening but still loading its data is waited for, up to 30 seconds); with it, that `redis_port` is free. It exits 1 naming the problem (without the flag, a Redis that doesn't answer gets a message suggesting `--start-redis`; a Pollan already running gets one that says so). Then starts Redis (with `--start-redis` only) and the app in the foreground, prints the address (and that it runs on the defaults when `config.toml` is missing), and resumes a session left running by a crash. Ctrl+C shuts down gracefully, as `POST /server/stop` does, leaving a running session to resume |
| `seed` | Loads the JSON in `seed/`: participants `p01@example.test` to `p30@example.test` (password `pollan-demo`), two groups of 20 and 10 of them, and a sample poll with one question of each type. Skips what already exists, so it can be run twice |
| `reset [--yes]` | Wipes SQLite and the data of the Redis that `start --start-redis` runs, after asking "Delete all data? [y/N]" (`--yes` skips the question; any answer but `y` or `yes` does nothing and exits 0). It leaves an empty database with the schema in place and empties `data/redis/`. A Redis that Pollan did not start keeps its `pollan:live:*` keys until the next `start` deletes them. Refuses while the server is running |
| `create-host EMAIL --first FIRST --last LAST` | Asks for the password twice, hidden, and creates the host. The email and password follow the same rules as registration, and an email already registered is refused. Refuses if a host already exists |
| `simulate [--participants N]` | Signs in as N seeded participants (default 20, at most 30: `p01` to `pN`) through the real HTTP API and websockets, answers each question with a random valid submission after 0.5 to 5 seconds (for a `fib`, a random word or two in each blank, which almost always earns 0), and exits when the session ends. Refuses if no session is running |
| `end-session` | Ends the running session and keeps the server up (calls the server). Prints "no session running" and succeeds if there is none |
| `end-server` | Stops the server, and Redis if `start --start-redis` started it (calls the server) |

Run as `python -m src <command>`. Exit codes: 0 success, 1 failure, 2 bad arguments. Errors are one sentence on stderr. `end-session`, `end-server` and `simulate` print "server is not running" and exit 1 when there is no server to call. They call `http://127.0.0.1:<port>`, with `port` from the configuration. The server is running when `GET /info` answers there.

## File structure

Three layers. `api/` is the whole HTTP surface and stays thin, `logic/` holds the rules from this spec and never imports FastAPI, and `storage/` is plumbing with no rules. The CLI and the logic tests use `logic/` directly; `simulate` goes through the HTTP API and websockets like a real participant.

```
GLOSSARY.md  README.md  requirements*.txt
docs/            spec.md, adr/
static/          the web pages (frontend)
data/            config.example.toml (tracked); pollan.db, redis/, config.toml at runtime (ignored)
seed/            demo participants and groups as JSON
src/
  __main__.py  config.py  errors.py

  api/                 the whole HTTP surface, one file per logic module
    app.py               builds the app, error format, startup and shutdown, POST /server/stop
    accounts.py          /auth/*, /groups, /participants, and the guards (signed in, host only, participant only, loopback only)
    polls.py             /polls
    sessions.py          /sessions/*, including the summary and the CSV exports
    sockets.py           the participant and host websockets

  logic/
    accounts.py          accounts, passwords, tokens, and groups
    polls.py             create, edit, duplicate, delete; frozen once used
    sessions.py          start, next, end, resume; the open question's responses, tallies, device checks
    results.py           summary, attendance, scores, CSV exports
    questions/           mcq.py msq.py frq.py slider.py order.py fib.py, and a registry (the pluggable part)

  storage/
    sqlite.py  schema.sql  redis.py  keys.py  flush.py

  cli.py               start, seed, reset, create-host, simulate, end-session, end-server
tests/
  conftest.py          app with a temporary database and fake Redis
  api/ logic/ cli/     written from the spec
```

**Dependencies run one way.** `api` calls `logic`, and `logic` calls `storage`. Inside `logic`, the order is `accounts`, then `polls`, then `sessions`, then `results`, and a module may import only from the ones before it. `questions/` is imported by `polls`, `sessions` and `results`, and imports nothing from `logic`.

**SQL lives in the `logic` modules.** `storage/` only supplies connections, the schema, and the Redis process, keys and flush. When a module outgrows one file (`sessions.py` is the likely one), it becomes a package with the same name, and its imports don't change.

## Tests

Python 3.11 or newer (Raspberry Pi OS Bookworm ships 3.11). `requirements.txt` holds what runs the server, `requirements-dev.txt` adds `pytest`, `httpx2` (which Starlette's test client needs) and `fakeredis`; both pin minimum versions only.

- **Tooling.** pytest, FastAPI's `TestClient` (it drives the websockets too), `fakeredis`, and a fresh SQLite file per test in `tmp_path`.
- **`tests/api/`.** For every row of every endpoint table: one success case, and one case per listed error.
- **`tests/cli/`.** Each command's arguments, output and exit codes.
- **`tests/logic/`.** Rules 1 to 10; each question type's limits at their boundaries; submission validation and tallies; the order of the close and end steps; resuming after a crash; Redis failures, using a fake Redis that raises.
- **Real Redis.** Opt-in tests marked `redis`, outside the default run: `start --start-redis`, and `start` with a Redis already running.

**Seams the tests use.** These are the only internal names the tests rely on; everything else is reached through HTTP, the websockets and the CLI.

- `src.config.load_config(path) -> Config`. `Config` has one attribute per key, with `participation.mode` and `participation.min_fraction` as `config.participation.mode` and `config.participation.min_fraction`. A missing file gives the defaults. A bad value or an unknown key raises `src.errors.ConfigError`, whose message names the key.
- `src.api.app.create_app(config, data_dir, redis) -> FastAPI`. `data_dir` holds `pollan.db`. `redis` is an asyncio Redis client (`fakeredis.FakeAsyncRedis` in tests). The app's startup is the part of `start` that touches the database: it creates the schema in a new file, refuses a file whose `user_version` differs by raising `src.errors.SchemaVersionError` (whose message says to run `reset`), and deletes expired tokens.
- `src.storage.sqlite.connect(path) -> sqlite3.Connection`, with the settings from *Storage*.
- `src.cli.main(argv) -> int`, the exit code. The data folder is `POLLAN_DATA_DIR`, or `data/` when that is unset. Passwords are read with `getpass.getpass`, and confirmations with `input`.
- A token's stored hash is the hex SHA-256 of the token string.
- `POST /server/stop` answers, then calls `app.state.request_stop()`, which whoever runs uvicorn sets: `start` sets it to stop uvicorn (whose shutdown runs the final flush), and then Redis if it started it; tests set their own.

## Pages

`GET /` serves the participant page, `GET /host` the host page, and `GET /static/...` the files in `static/`. Every other unknown path gets 404 in the error format.

Both pages have a light and a dark theme. The host page also has a presenter mode, for when the host shares their screen with participants: it keeps off the screen every name and email, the roster and `people` list, device warnings (`shared_devices` and `fingerprint_alert`) and attendance figures. It only hides things: the host page still receives everything listed under *Websockets* and *Results*, and the server does not know about it. The theme and presenter mode are stored per browser, not on the server.

## Changes `static/` needs

The pages are a starting point, and these changes bring them in line with the spec. All nine are done: items 1 to 8 in phase 8 of `TODO.md`, except the question builder in item 4, which came later with item 9.

1. Rename the `user` role to `participant`, and "student" to "participant" in the text.
2. Keep `first_name` and `last_name`, and list people by last name. Registration signs in by itself, so drop the login call that follows it, and read the account from `account` in the login body.
3. Switch to `/sessions/current/...` and `WS /ws/session/current[/host]`, and use `group_id` instead of `group_name` when starting a session. Read `participant_url` from `/info` instead of `student_url`, and `name` instead of `group_name` in the group list.
4. Polls tab: replace the markdown box with a JSON box, and show the field-level errors the server returns. Then add a question builder, a form for every question type, `fib` included, that sends the same JSON to the existing `POST /polls` (and `PUT /polls/{id}` for an unused poll) and shows each returned error beside the input its `field` names. There is no new endpoint.
5. Remove the Excel workbook button from the export tab.
6. Groups: a simple screen to create a group and assign participants (only the API exists to begin with).
7. Add a "stop server" button in the host header.
8. Live view: read the `results` fields as specified (`people` with `first_name` and `last_name` instead of `roster` with `name`, `responded`, `connected`, and `tally` instead of `labels`/`counts`/`good`/`answer_counts`/`responses`). Participant page: read `options` of an `order` question as `[{index, text}]`, and check `allowed` from `/sessions/current` before connecting.
9. `fib` and partial credit: the participant page shows one text box per blank, in the prompt's place for it, and sends the list. The live view and the summary show a `fib`'s `right` as one bar per blank, `groups` and the `latest` list (with each entry's `credit` when scored), every scored question's `mean_credit` as a percentage, and scores and credits rounded to 2 decimals. On the live view, what hints at the answer (`mean_credit`, a `fib`'s per-blank bars, each entry's `credit` and the accepted spellings) waits until the host presses *Show answer*, as the correct answer does, since the screen may be shared; the summary always shows them.

## Later, not now

Deferred features are tracked in [TODO.md](../TODO.md) under *Later, not now*. Until one is moved into this spec, it is out of scope.
