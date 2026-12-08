"""Fill in the blank: the participant writes one text per blank in the prompt (spec: *Fill in the blank*,
*One-line text*, *Tallies*, *Limits*, *Stored submissions*).

`data` is `{correct, blanks}`. `blanks` is derived from the prompt when the definition is checked, because an
unscored `fib` (`correct` is `[]`) has nothing else that says how many blanks it has. It is never an input
field, and the host never sees it in the definition.
"""

import random
import re

from src.logic.questions.base import (
    DefinitionError, QuestionType, SubmissionError, check_text, is_text, written_answers)

BLANK = re.compile(r"_{3,}")
MAX_BLANKS = 10
MAX_SPELLINGS = 20
MAX_BLANK_LENGTH = 128
EMPTY_BLANK = "–"  # U+2013, how an empty blank shows in the one-line text
DEMO_WORDS = ("stack", "queue", "heap", "tree", "loop", "array", "pointer", "list", "graph", "node", "hash", "byte")


def _blanks(n):
    return f"{n} blank" if n == 1 else f"{n} blanks"


def _normalized(text):
    """What grading compares: trimmed, inner runs of whitespace as one space, casefolded."""
    return " ".join(text.split()).casefold()


def one_line(submission):
    """A stored submission as one line: a single blank is its text, several are joined with " | "."""
    if len(submission) == 1:
        return submission[0]
    return " | ".join(text or EMPTY_BLANK for text in submission)


class Fib(QuestionType):
    fields = ("correct",)

    def from_prompt(self, prompt):
        blanks = len(BLANK.findall(prompt))
        if not 1 <= blanks <= MAX_BLANKS:
            raise DefinitionError(
                "prompt", f"the prompt must have 1 to {MAX_BLANKS} blanks (three or more underscores: ___), "
                          f"not {blanks}")
        return {"blanks": blanks}

    def validate_fields(self, data):
        blanks = data["blanks"]
        if "correct" not in data:
            return {"correct": [], "blanks": blanks}
        correct = data["correct"]
        if type(correct) is not list:
            raise DefinitionError(
                "correct", f"the prompt has {_blanks(blanks)} but correct is not a list of spellings per blank")
        if len(correct) != blanks:
            raise DefinitionError("correct", f"the prompt has {_blanks(blanks)} but correct has {len(correct)}")
        checked = []
        for j, spellings in enumerate(correct):
            if type(spellings) is not list or not 1 <= len(spellings) <= MAX_SPELLINGS:
                raise DefinitionError(
                    f"correct[{j}]", f"blank {j + 1} needs a list of 1 to {MAX_SPELLINGS} accepted spellings")
            kept = []
            for k, item in enumerate(spellings):
                field = f"correct[{j}][{k}]"
                spelling = check_text(item, field, f"spelling {k + 1} of blank {j + 1}", MAX_BLANK_LENGTH)
                if spelling in kept:
                    raise DefinitionError(
                        field, f"spelling {k + 1} of blank {j + 1} repeats spelling {kept.index(spelling) + 1}")
                kept.append(spelling)
            checked.append(kept)
        return {"correct": checked, "blanks": blanks}

    def host_view(self, data):
        return {key: value for key, value in data.items() if key != "blanks"}

    def validate_submission(self, data, submission):
        if not (type(submission) is list and len(submission) == data["blanks"]
                and all(is_text(text) for text in submission)):
            raise SubmissionError(self._reason(data))
        texts = [text.strip() for text in submission]
        if not any(texts) or any(len(text) > MAX_BLANK_LENGTH for text in texts):
            raise SubmissionError(self._reason(data))
        return texts

    def _reason(self, data):
        return (f"write a list of {data['blanks']} texts, one per blank, each at most {MAX_BLANK_LENGTH} "
                f"characters, with at least one filled in")

    def is_scored(self, data):
        return bool(data["correct"])

    def _right(self, data, submission):
        """Whether each blank of a stored submission is right. An empty blank never is."""
        return [bool(text) and _normalized(text) in {_normalized(s) for s in spellings}
                for text, spellings in zip(submission, data["correct"])]

    def grade(self, data, submission):
        """Blanks right ÷ blanks."""
        return sum(self._right(data, submission)) / data["blanks"]

    def count(self, data, responses):
        if not self.is_scored(data):
            return {"blanks": data["blanks"], **written_answers(responses, one_line)}
        right = [0] * data["blanks"]
        for response in responses:
            for j, ok in enumerate(self._right(data, response["submission"])):
                right[j] += ok
        return {"blanks": data["blanks"], "right": right,
                **written_answers(responses, one_line, lambda submission: self.grade(data, submission))}

    def readable(self, data, submission):
        return one_line(submission)

    def random_submission(self, public):
        return [" ".join(random.sample(DEMO_WORDS, random.randint(1, 2))) for _ in range(public["blanks"])]
