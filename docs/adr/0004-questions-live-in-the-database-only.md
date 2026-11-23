# Questions exist only in the database; markdown authoring is dropped

Polls and their questions are created and edited through the API as JSON, and the host's web interface will validate them and send them. There is no markdown poll format. A poll or question that has been used in a session cannot be edited, only duplicated, so past results stay intact.

**Why:** the host builds questions in the web interface, so a text format is a second authoring path to keep in sync. A single JSON shape, validated by each question type's own class, is the one place a new type has to be added.

**Consequence:** `seed/sample_poll.md` goes away and is replaced by seed data in JSON.
