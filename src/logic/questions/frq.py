"""Free response: the participant writes text. It is never scored."""

import random

from src.logic.questions.base import QuestionType, SubmissionError, is_text, written_answers

MAX_RESPONSE_LENGTH = 512
DEMO_ANSWERS = ("recursion", "pointers", "Big O notation", "debugging", "SQL joins", "not sure yet")


class Frq(QuestionType):
    def validate_fields(self, data):
        return {}

    def validate_submission(self, data, submission):
        text = submission.strip() if is_text(submission) else ""
        if not 1 <= len(text) <= MAX_RESPONSE_LENGTH:
            raise SubmissionError(f"write an answer of 1 to {MAX_RESPONSE_LENGTH} characters")
        return text

    def is_scored(self, data):
        return False

    def grade(self, data, submission):
        return 0

    def count(self, data, responses):
        return written_answers(responses, lambda text: text)

    def readable(self, data, submission):
        return submission

    def random_submission(self, public):
        return random.choice(DEMO_ANSWERS)
