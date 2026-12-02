"""Free response: the participant writes text. It is never scored."""

import random
from collections import Counter

from src.logic.questions.base import QuestionType, SubmissionError, is_text

MAX_RESPONSE_LENGTH = 512
LATEST_SHOWN = 50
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
        return False

    def tally(self, data, responses):
        spellings = {}  # normalized text -> how often each spelling of it was sent
        for response in responses:
            text = response["submission"]
            spellings.setdefault(" ".join(text.lower().split()), Counter())[text] += 1
        groups = [{"text": c.most_common(1)[0][0], "count": c.total()} for c in spellings.values()]
        groups.sort(key=lambda g: -g["count"])
        newest = sorted(responses, key=lambda r: r["timestamp"], reverse=True)[:LATEST_SHOWN]
        latest = [{"email": r["email"], "first_name": r["first_name"], "last_name": r["last_name"],
                   "text": r["submission"], "timestamp": r["timestamp"]} for r in newest]
        return {"groups": groups, "latest": latest}

    def readable(self, data, submission):
        return submission

    def random_submission(self, public):
        return random.choice(DEMO_ANSWERS)
