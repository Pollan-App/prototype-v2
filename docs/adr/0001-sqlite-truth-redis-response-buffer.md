# SQLite is the source of truth; Redis only buffers live responses

Everything durable lives in SQLite: accounts, groups, polls, questions, sessions, which question is open, and responses. Redis holds only what is hot while a question is open: the incoming responses, the live tallies and the event channel that wakes websockets. A background flush copies new responses from Redis into SQLite every couple of seconds, and a final flush runs when a session ends.

**Why:** the worst case is 100 to 200 participants answering within the same second. Redis absorbs that burst cheaply, and SQLite takes the writes in batches. State that changes once per question (opening, closing, ending) is cheap enough to write straight to SQLite, which keeps the number of things Redis has to be trusted with small.

**Considered:** SQLite only, with an in-process hub. It is simpler and probably enough for one Raspberry Pi, but it was not proven for the burst case. We may revisit it in a separate test branch.

**Consequence:** with Redis running in append-only mode, a crash loses at most about a second of responses. After a crash, the running session resumes from SQLite plus whatever Redis still holds.
