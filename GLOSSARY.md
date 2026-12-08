# Pollan glossary

The shared vocabulary for Pollan, a polling system that runs on a LAN so that people connected to the network can answer polls made by the host. Use these words in code, docs, the API and the UI.

**Account**
A registered identity, keyed by email, with a password, a first and last name, and one role: host or participant.
_Avoid_: user, profile

**Host**
The person who creates polls, runs sessions and reads the results. A host is an account with the host role. A host never answers polls. A deployment has one host.
_Avoid_: admin, teacher, instructor

**Participant**
Anyone who answers a poll. A participant is an account with the participant role, and may belong to several groups.
_Avoid_: user, student, attendee

**Poll**
A reusable, ordered set of questions written by the host. A poll does nothing until a session runs it.
_Avoid_: quiz, survey, test

**Question**
One prompt in a poll, with a type that decides how participants answer it and how responses are tallied. It may mark a correct answer, which makes it a scored question.

**Session**
One live run of a poll. It is paced by the host, who moves through the questions one at a time, and it ends when the host ends it.
_Avoid_: run, game, event

**Group**
A named set of participants, kept and edited by the host. A session can be restricted to one group, or be open to every signed-in participant.
_Avoid_: class, team

**Roster**
The members of a session's group, copied when the session starts. It decides who may join that session and who counts as absent; later edits to the group never change it. A session with no group has no roster.
_Avoid_: member list, attendees

**Submission**
The value a participant sends for a question, in the shape its question type defines (an option index, a list of indexes, a number, a text, or one text per blank).

**Response**
One participant's submission to one question in one session, with when it arrived and the device it came from. Answering again replaces the earlier response. "Answer" is fine as a verb ("the participant answers"); the stored thing is a response.
_Avoid_: vote, submission (for the whole record)

**Credit**
What one response to a scored question earns, from 0 to 1: the fraction of its parts answered correctly (blanks right, options ticked correctly, items in place). A one-part question earns 1 or 0.
_Avoid_: marks, points

**Score**
The sum of a participant's credits, out of how many scored questions the poll has. Optional: a poll with no correct answers has no score. A score has nothing to do with attendance.
_Avoid_: grade, marks

**Blank**
A gap in a fill-in-the-blank (`fib`) question's prompt, written as three or more underscores. The participant writes one text per blank.
_Avoid_: gap, slot

**Presenter mode**
A setting of the host page, for sharing the host's screen with participants, that keeps names, emails, the roster, device warnings and attendance off the screen. It only hides; the page still receives them.
_Avoid_: projector mode, privacy mode

**Attendance**
Who was present at a session. A participant is present when their responses meet the host's participation rule (at least one question, or at least a set fraction of the poll's questions); connecting alone does not count. A roster member who is not present is absent. A session with no group has no absentees.
_Avoid_: participation score
