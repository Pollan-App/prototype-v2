"""Multiple choice: the participant picks one option. Several options may be correct."""

import random

from src.logic.questions.base import (
    DefinitionError, QuestionType, SubmissionError, are_indexes, check_options, is_index)


class Choice(QuestionType):
    """What the two multiple-choice types share."""

    fields = ("options", "correct")

    def validate_fields(self, data):
        options = check_options(data.get("options"))
        correct = data.get("correct", [])
        if not are_indexes(correct, options):
            raise DefinitionError("correct", "correct must be a list of option indexes, each listed once")
        return {"options": options, "correct": correct}

    def is_scored(self, data):
        return bool(data["correct"])

    def chosen(self, submission):
        """The option indexes a stored submission picks."""
        raise NotImplementedError

    def count(self, data, responses):
        counts = [0] * len(data["options"])
        for response in responses:
            for index in self.chosen(response["submission"]):
                counts[index] += 1
        return {"labels": data["options"], "counts": counts, "correct": data["correct"]}

    def readable(self, data, submission):
        return "; ".join(data["options"][i] for i in self.chosen(submission))


class Mcq(Choice):
    def validate_submission(self, data, submission):
        if not is_index(submission, data["options"]):
            raise SubmissionError("choose one of the options")
        return submission

    def grade(self, data, submission):
        return 1 if submission in data["correct"] else 0

    def chosen(self, submission):
        return [submission]

    def random_submission(self, public):
        return random.randrange(len(public["options"]))
