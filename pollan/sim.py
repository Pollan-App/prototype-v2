"""Simulated students: random answers at random times, some changes, and a few outsiders."""
import collections
import json
import random
import time
from dataclasses import dataclass

from . import keys, live, sessions
from .errors import PollanError

ANSWER_WINDOW = 10  # simulated students answer within this many seconds of a question opening
ANSWER_RATE = 0.9  # fraction of simulated students that answer a question

WORDS = [
    "apple", "river", "blue", "quantum", "garden", "pizza", "silver", "thunder", "pencil", "mountain",
    "coffee", "violet", "rocket", "puzzle", "ocean", "lantern", "maple", "cactus", "whisper", "orbit",
]


@dataclass
class Event:
    t: float
    email: str
    question_id: int
    submission: object
    fingerprint: int
    kind: str  # 'answer', 'change' or 'outsider'


class Simulator:
    def __init__(self, members, outsiders, n_users, rng=None, window=None, rate=None,
                 change_rate=0.15, outsiders_per_question=2):
        self.rng = rng or random.Random()
        self.window = ANSWER_WINDOW if window is None else window
        self.rate = ANSWER_RATE if rate is None else rate
        self.change_rate = change_rate
        self.outsiders = list(outsiders)
        self.outsiders_per_question = outsiders_per_question
        self.users = self.rng.sample(list(members), min(n_users, len(members)))
        self.fingerprints = {u: self.rng.randint(1, 100) for u in self.users}  # one "device" per user
        self.pending = []

    def _fingerprint(self, email):
        # mostly the user's own device, occasionally something else
        return self.rng.randint(1, 100) if self.rng.random() < 0.05 else self.fingerprints[email]

    def _pick(self, question):
        kind = question["type"]
        if kind == "mcq":
            return [self.rng.randrange(len(question["options"]))]
        if kind == "msq":
            return self.rng.sample(range(len(question["options"])), self.rng.randint(1, len(question["options"])))
        if kind == "slider":
            lo, hi = question["options"]
            return [self.rng.randint(lo, hi)]
        if kind == "order":
            ids = list(question["ids"])
            if self.rng.random() < 0.4:
                return sorted(ids)  # sometimes right
            self.rng.shuffle(ids)
            return ids
        return " ".join(self.rng.sample(WORDS, self.rng.randint(1, 4)))

    def open_question(self, r, sid, t0):
        """Each simulated student receives the open question and schedules their answer."""
        question = None
        for email in self.users:
            received = live.get_current_question(r, sid, email)
            if received is None:
                continue
            question = received
            if self.rng.random() >= self.rate:
                continue  # this student does not answer
            t = t0 + self.rng.uniform(0.3, self.window)
            self.pending.append(Event(t, email, received["question_id"], self._pick(received),
                                      self._fingerprint(email), "answer"))
            if self.rng.random() < self.change_rate:
                t2 = self.rng.uniform(t, t0 + self.window)
                self.pending.append(Event(t2, email, received["question_id"], self._pick(received),
                                          self._fingerprint(email), "change"))
        if question is None:
            return
        for email in self.rng.sample(self.outsiders, min(self.outsiders_per_question, len(self.outsiders))):
            if live.get_current_question(r, sid, email) is not None:  # must never happen
                raise AssertionError(f"outsider {email} received a question")
            self.pending.append(Event(t0 + self.rng.uniform(0.3, self.window), email, question["question_id"],
                                      self._pick(question), self.rng.randint(1, 100), "outsider"))

    def due(self, now):
        """Pop the events whose time has come, oldest first."""
        ready = sorted((e for e in self.pending if e.t <= now), key=lambda e: e.t)
        self.pending = [e for e in self.pending if e.t > now]
        return ready


def deliver(r, sid, event):
    """Send one simulated submission; returns the verdict of live.submit_answer."""
    return live.submit_answer(r, sid, event.question_id, event.email, event.submission, event.fingerprint)


def run_simulation(db, r, sid, n_users, rng=None, window=None, log=print, tick=0.1):
    """Play simulated students in a running session until it ends, following the host's questions.

    The host drives the session (from the web dashboard); each time a new question opens, the
    simulated students receive it and answer. Returns a Counter of what submit_answer said.
    """
    sess = db.execute("SELECT group_name FROM sessions WHERE session_id = ? AND status = 'running'",
                      (sid,)).fetchone()
    if not sess:
        raise PollanError(f"session {sid} is not running")
    simu = Simulator(sessions.group_members(db, sess["group_name"]), sessions.outsiders(db, sess["group_name"]),
                     n_users, rng=rng, window=window)
    log(f"session {sid}: {len(simu.users)} simulated students, waiting for the host to move through the questions")
    verdicts, current = collections.Counter(), None
    while True:
        state = r.hgetall(keys.state(sid))
        if not state or state.get("status") != "running":
            break
        now = time.monotonic()
        if state.get("current_question_id") and state["current_question_id"] != current:
            current = state["current_question_id"]
            simu.open_question(r, sid, now)
            log(f"question {json.loads(state['question'])['position']} opened: "
                f"{len([e for e in simu.pending if e.kind == 'answer'])} students will answer")
        for event in simu.due(now):
            verdicts[deliver(r, sid, event)] += 1
        time.sleep(tick)
    log(f"session {sid} ended. verdicts: {dict(verdicts)}")
    return verdicts
