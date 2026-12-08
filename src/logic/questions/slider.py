"""Slider: the participant picks a whole number in a range."""

import random
from collections import Counter

from src.logic.questions.base import DefinitionError, QuestionType, SubmissionError, is_int

MAX_RANGE = 1000


class Slider(QuestionType):
    fields = ("min", "max", "correct")

    def validate_fields(self, data):
        for field in ("min", "max"):
            if not is_int(data.get(field)):
                raise DefinitionError(field, f"{field} must be a whole number")
        low, high = data["min"], data["max"]
        if not low < high:
            raise DefinitionError("max", "max must be greater than min")
        if high - low > MAX_RANGE:
            raise DefinitionError("max", f"max must be at most {MAX_RANGE} more than min")
        correct = data.get("correct")
        if correct is not None and not (is_int(correct) and low <= correct <= high):
            raise DefinitionError("correct", "correct must be a whole number from min to max")
        return {"min": low, "max": high, "correct": correct}

    def validate_submission(self, data, submission):
        if not (is_int(submission) and data["min"] <= submission <= data["max"]):
            raise SubmissionError(f"choose a whole number from {data['min']} to {data['max']}")
        return submission

    def is_scored(self, data):
        return data["correct"] is not None

    def grade(self, data, submission):
        return 1 if submission == data["correct"] else 0

    def count(self, data, responses):
        counts = Counter(r["submission"] for r in responses)
        return {"values": [[value, counts[value]] for value in sorted(counts)], "correct": data["correct"]}

    def readable(self, data, submission):
        return str(submission)

    def random_submission(self, public):
        return random.randint(public["min"], public["max"])
