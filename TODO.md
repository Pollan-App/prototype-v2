# Future plans:

The following are plans for the fully fleshed out version of this project, not in the scope of this demo
- [x] Real password hashing and tokens that don't travel in URLs.
- [ ] HTTPS, if it ever leaves the private network, and rate-limited logins.
- [ ] FingerprintJS vendored locally, replacing the stand-in fingerprint.
- [ ] Snapshot the group roster when a session starts, so old absentee lists don't change.
- [x] Resume a session after a crash instead of force-ending it.
- [x] Upload polls from the web app instead of the terminal.
- [ ] Edit questions and manage groups from the web app (the question API exists; the poll builder only creates polls, or copies one into a new poll).
- [ ] Media on questions and LaTeX rendering.
- [ ] Grading of free-response answers.
- [ ] Fill in the blank: partial credit per blank, and numeric answers with a tolerance.
- [ ] Presenter mode that withholds names from the host page itself, not only from what is drawn.
- [x] Polls that don't need a group.
- [ ] Even more question types (matching, image answers)
- [ ] An Obsidian plugin to quickly make the polls and options for them