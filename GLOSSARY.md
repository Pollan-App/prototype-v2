# Pollan glossary

The shared vocabulary for Pollan, a polling system that runs on a LAN so that people connected to the network can answer polls made by the host. Use these words in code, docs, the API and the UI.

**Host**
The person who creates polls, runs sessions and reads the results. A host is an account with the host role. A host never answers polls.
_Avoid_: admin, teacher, instructor

**Participant**
Anyone who answers a poll. A participant is a registered account with the participant role, and may belong to several groups.
_Avoid_: user, student, attendee

**Poll**
A reusable, ordered set of questions written by the host. A poll does nothing until a session runs it.
_Avoid_: quiz, survey, test

**Question**
One prompt in a poll, with a type that decides how participants answer it and how the answer is graded.

**Session**
One live run of a poll. It is paced by the host, who moves through the questions one at a time, and it ends when the host ends it.
_Avoid_: run, game, event

**Group**
A named roster of participants. A session can be restricted to one group, or be open to every signed-in participant.
_Avoid_: class, roster, team

**Response**
One participant's answer to one question in one session. Answering again replaces the earlier response.
_Avoid_: answer, submission, vote
