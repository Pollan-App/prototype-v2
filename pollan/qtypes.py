"""The question types, each defined once: how an answer is checked, graded, shown and tallied.

A question is a dict with `type`, `options` and `correct` (see `ParsedQuestion` in `parser`). An answer is
stored as text: free response is the text itself, every other type is a JSON list (mcq [i], msq [i, j, ...],
slider [value], order [item index, ...] in the student's order). To add a type: write a class here, register
it in TYPES, give it a #tag in `parser.TAGS` and an input in static/student.js and a view in static/host.js.
"""
import json
import random

from . import config
from .errors import Invalid

WORDS = [
    "apple", "river", "blue", "quantum", "garden", "pizza", "silver", "thunder", "pencil", "mountain",
    "coffee", "violet", "rocket", "puzzle", "ocean", "lantern", "maple", "cactus", "whisper", "orbit",
]


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


class QuestionType:
    name = None

    def graded(self, question):
        """Whether answers to this question are scored (a correct answer was marked)."""
        return bool(question["correct"])

    def check(self, options, correct):
        """Raise Invalid unless options/correct make a valid question of this type (used when editing one)."""
        raise NotImplementedError

    def for_students(self, payload):
        """Adjust the question payload sent to students (it never contains the correct answers)."""
        return payload

    def normalise(self, question, submission):
        """The stored form of a submission, or None if it is invalid for the question (student payload)."""
        raise NotImplementedError

    def is_correct(self, question, stored):
        raise NotImplementedError

    def text(self, question, stored):
        """A stored answer as readable text, for the exports."""
        raise NotImplementedError

    def tally(self, question, correct, stored_answers):
        """The bars of the results: {"labels", "counts", "good"} (good = indexes of the right bars), or
        None for a type shown as a list of answers instead."""
        raise NotImplementedError

    def random_answer(self, rng, question):
        """A plausible submission, for the simulated students."""
        raise NotImplementedError


class ListType(QuestionType):
    """Types whose answer is a list of integers."""

    def picks(self, submission):
        """The submission as a non-empty list of ints, or None."""
        picks = [submission] if _is_int(submission) else submission
        if not isinstance(picks, (list, tuple)) or not picks or not all(_is_int(p) for p in picks):
            return None
        return list(picks)

    def normalise(self, question, submission):
        picks = self.picks(submission)
        valid = picks is not None and self.valid(question, picks)
        return json.dumps(self.stored(picks)) if valid else None

    def valid(self, question, picks):
        raise NotImplementedError

    def stored(self, picks):
        return picks


def _texts(options, least):
    return (isinstance(options, list) and len(options) >= least
            and all(isinstance(o, str) and o.strip() for o in options))


class Choice(ListType):
    def check(self, options, correct):
        if not _texts(options, 1):
            raise Invalid("a choice question needs at least one option, each a non-empty text")
        if not isinstance(correct, list) or not all(_is_int(i) and 0 <= i < len(options) for i in correct):
            raise Invalid("correct must list option indexes (an empty list means not scored)")

    def valid(self, question, picks):
        return all(0 <= p < len(question["options"]) for p in picks)

    def stored(self, picks):
        return sorted(set(picks))

    def text(self, question, stored):
        return "; ".join(question["options"][i] for i in json.loads(stored))

    def tally(self, question, correct, stored_answers):
        counts = [0] * len(question["options"])
        for stored in stored_answers:
            for i in json.loads(stored):
                counts[i] += 1
        return {"labels": list(question["options"]), "counts": counts, "good": list(correct)}


class SingleChoice(Choice):
    name = "mcq"

    def valid(self, question, picks):
        return super().valid(question, picks) and len(set(picks)) == 1

    def is_correct(self, question, stored):
        return json.loads(stored)[0] in question["correct"]  # any of the marked options earns full credit

    def random_answer(self, rng, question):
        return [rng.randrange(len(question["options"]))]


class MultipleChoice(Choice):
    name = "msq"

    def is_correct(self, question, stored):
        return set(json.loads(stored)) == set(question["correct"])

    def random_answer(self, rng, question):
        return rng.sample(range(len(question["options"])), rng.randint(1, len(question["options"])))


class FreeResponse(QuestionType):
    name = "frq"

    def graded(self, question):
        return False

    def check(self, options, correct):
        if options not in (None, []) or correct is not None:
            raise Invalid("a free-response question has no options and no correct answer")

    def normalise(self, question, submission):
        if not isinstance(submission, str):
            return None
        text = submission.strip()
        return text if text and len(text) <= config.FRQ_MAX_CHARS else None

    def is_correct(self, question, stored):
        return None

    def text(self, question, stored):
        return stored

    def tally(self, question, correct, stored_answers):
        return None

    def random_answer(self, rng, question):
        return " ".join(rng.sample(WORDS, rng.randint(1, 4)))


class Slider(ListType):
    name = "slider"

    def check(self, options, correct):
        ok = (isinstance(options, list) and len(options) == 2 and all(map(_is_int, options))
              and options[0] < options[1] <= options[0] + 100)
        if not ok:
            raise Invalid("a slider needs options [min, max] with min < max, at most 100 apart")
        if not (isinstance(correct, list) and len(correct) == 1 and _is_int(correct[0])
                and options[0] <= correct[0] <= options[1]):
            raise Invalid("a slider's correct answer is [value], from min to max")

    def valid(self, question, picks):
        lo, hi = question["options"]
        return len(picks) == 1 and lo <= picks[0] <= hi

    def is_correct(self, question, stored):
        return json.loads(stored) == question["correct"]  # the exact value

    def text(self, question, stored):
        return str(json.loads(stored)[0])

    def tally(self, question, correct, stored_answers):
        lo, hi = question["options"]
        counts = [0] * (hi - lo + 1)
        for stored in stored_answers:
            counts[json.loads(stored)[0] - lo] += 1
        return {"labels": [str(v) for v in range(lo, hi + 1)], "counts": counts, "good": [correct[0] - lo]}

    def random_answer(self, rng, question):
        lo, hi = question["options"]
        return [rng.randint(lo, hi)]


class Order(ListType):
    name = "order"

    def check(self, options, correct):
        if not _texts(options, 2):
            raise Invalid("an order question needs at least two items, listed in the correct order")
        if correct != list(range(len(options))):
            raise Invalid("an order question's correct answer is [0, 1, ...]: the items are stored in order")

    def for_students(self, payload):
        # the items are stored in the correct order; students get them shuffled, each with its stored index
        ids = list(range(len(payload["options"])))
        while ids == sorted(ids):
            random.shuffle(ids)
        return {**payload, "ids": ids, "options": [payload["options"][i] for i in ids]}

    def valid(self, question, picks):
        return sorted(picks) == sorted(question["ids"])

    def is_correct(self, question, stored):
        return json.loads(stored) == question["correct"]  # the exact order

    def text(self, question, stored):
        return " > ".join(question["options"][i] for i in json.loads(stored))

    def tally(self, question, correct, stored_answers):
        right = sum(1 for stored in stored_answers if json.loads(stored) == list(correct))
        return {"labels": ["Correct order", "Other order"], "counts": [right, len(stored_answers) - right],
                "good": [0]}

    def random_answer(self, rng, question):
        ids = list(question["ids"])
        if rng.random() < 0.4:
            return sorted(ids)  # sometimes right
        rng.shuffle(ids)
        return ids


TYPES = {t.name: t for t in (SingleChoice(), MultipleChoice(), FreeResponse(), Slider(), Order())}


def get(name):
    return TYPES[name]
