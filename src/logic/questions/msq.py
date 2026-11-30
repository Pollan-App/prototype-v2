"""Multiple select: the participant ticks one or more options."""

import random

from src.logic.questions.base import SubmissionError, are_indexes
from src.logic.questions.mcq import Choice


class Msq(Choice):
    def validate_submission(self, data, submission):
        if not (are_indexes(submission, data["options"]) and submission):
            raise SubmissionError("choose at least one option, each only once")
        return sorted(submission)

    def grade(self, data, submission):
        return self.is_scored(data) and set(submission) == set(data["correct"])

    def chosen(self, submission):
        return submission

    def random_submission(self, public):
        count = len(public["options"])
        return sorted(random.sample(range(count), random.randint(1, count)))
