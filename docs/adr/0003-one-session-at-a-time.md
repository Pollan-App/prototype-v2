# Exactly one session can be running at a time

The whole server has a single running session. Starting a second one is refused until the first has ended. A session may still be restricted to a group or be open to every participant.

**Why:** the deployment is one host with one room. A single live session removes the cases where two sessions compete for the same participants, shrinks the Redis layout, and makes "what is happening now" a question with one answer.

**Consequence:** the participant page has one thing to look for, and `end-session` needs no argument.
