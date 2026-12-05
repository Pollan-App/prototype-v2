"""Ordering: the participant puts the options in order. The correct order is the one they are listed in."""

import random

from src.logic.questions.base import QuestionType, SubmissionError, are_indexes, check_options


class Order(QuestionType):
    fields = ("options",)

    def validate_fields(self, data):
        return {"options": check_options(data.get("options"))}

    def validate_submission(self, data, submission):
        if not (are_indexes(submission, data["options"]) and len(submission) == len(data["options"])):
            raise SubmissionError("put every option in order, each exactly once")
        return submission

    def is_scored(self, data):
        return True

    def grade(self, data, submission):
        """The share of options in their correct position."""
        return sum(index == position for position, index in enumerate(submission)) / len(submission)

    def count(self, data, responses):
        options = data["options"]
        totals = [0] * len(options)
        for response in responses:
            for position, index in enumerate(response["submission"], start=1):
                totals[index] += position
        mean = [total / len(responses) if responses else None for total in totals]
        return {"labels": options, "mean_position": mean}

    def public_view(self, data):
        """The options shuffled, never into the correct order. Call once per opening and keep the result."""
        options = data["options"]
        original = list(range(len(options)))
        shuffled = original.copy()
        random.shuffle(shuffled)
        if shuffled == original and len(shuffled) > 1:
            shuffled = shuffled[1:] + shuffled[:1]
        return {"options": [{"index": i, "text": options[i]} for i in shuffled]}

    def readable(self, data, submission):
        return " > ".join(data["options"][i] for i in submission)

    def random_submission(self, public):
        indexes = [option["index"] for option in public["options"]]
        return random.sample(indexes, len(indexes))
