"""The question types, each defined once: how an answer is checked, graded, shown and tallied.

A question is a dict with `type`, `options` and `correct` (see `ParsedQuestion` in `parser`). An answer is
stored as text: free response is the text itself, every other type is a JSON list (mcq [i], msq [i, j, ...],
slider [value], order [item index, ...] in the student's order, fib [text per blank]). To add a type: write a
class here, register it in TYPES, give it a #tag in `parser.TAGS` and an input in static/student.js and a view in
static/host.js.
"""
import json
import random
import re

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
    lists_answers = False  # the host also sees every answer as text (a word cloud and a list), not only bars

    def graded(self, question):
        """Whether answers to this question are scored (a correct answer was marked)."""
        return bool(question["correct"])

    def check(self, options, correct, prompt=None):
        """Raise Invalid unless options/correct make a valid question of this type (used when editing or
        creating one). `prompt` is given when it is known, for types whose prompt is part of the question."""
        raise NotImplementedError

    def tidy(self, options, correct):
        """(options, correct) with the spaces around their texts trimmed, for a client that sends them as typed."""
        if isinstance(options, list):
            options = [o.strip() if isinstance(o, str) else o for o in options]
        return options, correct

    def default_correct(self, options):
        """The `correct` of a question whose client left it out, or None if it cannot be guessed."""
        return []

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
    def check(self, options, correct, prompt=None):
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
    lists_answers = True

    def graded(self, question):
        return False

    def default_correct(self, options):
        return None

    def check(self, options, correct, prompt=None):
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

    def default_correct(self, options):
        return None  # a slider needs a value: there is nothing to guess

    def check(self, options, correct, prompt=None):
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

    def default_correct(self, options):
        return list(range(len(options))) if isinstance(options, list) else None

    def check(self, options, correct, prompt=None):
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


# A blank in a prompt is three or more underscores in a row ("A ___ is LIFO"). Two underscores or names like
# my_var are not blanks. static/common.js uses the same rule to draw the blanks.
BLANK = re.compile(r"_{3,}")
MAX_BLANK_CHARS = 128  # what a student can type into one blank
MAX_ACCEPTED = 20  # accepted spellings per blank


def blank_count(prompt):
    """How many blanks a prompt has (static/common.js counts them the same way)."""
    return len(BLANK.findall(prompt or ""))


def _same(a, b):
    """Whether two texts are the same answer: ignoring capitals and how the spaces fall."""
    return " ".join(str(a).split()).casefold() == " ".join(str(b).split()).casefold()


class FillBlank(QuestionType):
    """A prompt with blanks (`___`) that each take a short text. `correct` lists the accepted spellings of every
    blank, in order, e.g. [["stack"], ["queue", "line"]]; an empty `correct` means not scored. A student's
    answer is stored as the list of their texts, one per blank (an empty string for a blank left empty). It is
    correct when every blank matches one of its accepted spellings (capitals and extra spaces don't matter)."""
    name = "fib"
    lists_answers = True

    def check(self, options, correct, prompt=None):
        # 1. a fib question keeps nothing in `options`: the accepted answers live in `correct`
        if options not in (None, []):
            raise Invalid("a fill-in-the-blank question has no options (its accepted answers are `correct`)")
        # 2. the prompt (when we are given it) must contain at least one blank
        blanks = None if prompt is None else blank_count(prompt)
        if blanks == 0:
            raise Invalid("a fill-in-the-blank prompt needs at least one blank (three or more underscores: ___)")
        if not isinstance(correct, list):
            raise Invalid("correct must list the accepted answers of every blank (an empty list means not scored)")
        if not correct:
            return  # [] is allowed: the question is simply not scored
        # 3. one list of accepted answers per blank, no more and no fewer
        if blanks is not None and len(correct) != blanks:
            raise Invalid(f"the prompt has {blanks} blank{'s' * (blanks != 1)} but {len(correct)} "
                          f"{'has' if len(correct) == 1 else 'have'} accepted answers")
        # 4. every list holds 1..MAX_ACCEPTED non-empty texts of a sane length
        for accepted in correct:
            if not (isinstance(accepted, list) and 1 <= len(accepted) <= MAX_ACCEPTED
                    and all(isinstance(a, str) and a.strip() and len(a) <= MAX_BLANK_CHARS for a in accepted)):
                raise Invalid(f"every blank needs 1 to {MAX_ACCEPTED} accepted answers, each a non-empty text "
                              f"of at most {MAX_BLANK_CHARS} characters")

    def tidy(self, options, correct):
        if isinstance(correct, list):
            correct = [[a.strip() if isinstance(a, str) else a for a in accepted] if isinstance(accepted, list)
                       else accepted for accepted in correct]
        return options, correct

    def for_students(self, payload):
        # Students are told how many blanks there are (so the page can draw one box each) but never the answers.
        # max(1, ...) means a prompt with no marker still gets a single box instead of none.
        return {**payload, "blanks": max(1, blank_count(payload.get("prompt")))}

    def normalise(self, question, submission):
        """Turn what a student sent into what is stored (a JSON list of texts), or None if it is not acceptable."""
        blanks = question.get("blanks") or max(1, blank_count(question.get("prompt")))
        if isinstance(submission, str) and blanks == 1:
            submission = [submission]  # be forgiving: a bare string is fine when there is only one blank
        if not (isinstance(submission, list) and len(submission) == blanks
                and all(isinstance(t, str) for t in submission)):
            return None
        texts = [t.strip() for t in submission]
        # at least one blank must be filled in (the others may stay empty), and none may be too long
        if not any(texts) or any(len(t) > MAX_BLANK_CHARS for t in texts):
            return None
        return json.dumps(texts, ensure_ascii=False)

    @staticmethod
    def _right(correct, stored):
        """Whether a stored answer is right: every blank equals one of the spellings accepted for that blank."""
        texts = json.loads(stored)
        return len(texts) == len(correct) and all(
            any(_same(text, a) for a in accepted) for text, accepted in zip(texts, correct))

    def is_correct(self, question, stored):
        return self._right(question["correct"], stored) if question["correct"] else None

    def text(self, question, stored):
        """The answer as one line of text, for the word cloud, the answer list and the exports."""
        texts = json.loads(stored)
        return texts[0] if len(texts) == 1 else " | ".join(t or "–" for t in texts)

    def tally(self, question, correct, stored_answers):
        if not correct:
            return None  # not scored: only the answers are shown
        # two bars: how many answers were fully right and how many were not (the host also sees every answer's text)
        right = sum(1 for stored in stored_answers if self._right(correct, stored))
        return {"labels": ["Correct", "Not correct"], "counts": [right, len(stored_answers) - right], "good": [0]}

    def random_answer(self, rng, question):
        # simulated students never see the accepted answers, so they just type random words
        blanks = question.get("blanks") or max(1, blank_count(question.get("prompt")))
        return [" ".join(rng.sample(WORDS, rng.randint(1, 2))) for _ in range(blanks)]


TYPES = {t.name: t for t in (SingleChoice(), MultipleChoice(), FreeResponse(), Slider(), Order(), FillBlank())}


def get(name):
    return TYPES[name]
