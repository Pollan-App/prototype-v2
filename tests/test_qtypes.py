import random

import pytest

from pollan.core import parser, qtypes

QUESTIONS = {
    "mcq": {"type": "mcq", "options": ["a", "b", "c"], "correct": [1]},
    "msq": {"type": "msq", "options": ["a", "b", "c"], "correct": [0, 2]},
    "frq": {"type": "frq", "options": [], "correct": None},
    "slider": {"type": "slider", "options": [0, 10], "correct": [7]},
    "order": {"type": "order", "options": ["x", "y", "z"], "correct": [0, 1, 2]},
}


def test_every_parsed_type_is_registered():
    assert set(parser.TAGS.values()) == set(qtypes.TYPES) == set(QUESTIONS)


@pytest.mark.parametrize("name", QUESTIONS)
def test_a_random_answer_is_always_valid_and_has_text(name):
    kind, question = qtypes.get(name), QUESTIONS[name]
    student_view = kind.for_students({**question, "question_id": 1, "position": 1, "prompt": "?"})
    rng = random.Random(1)
    for _ in range(30):
        stored = kind.normalise(student_view, kind.random_answer(rng, student_view))
        assert stored is not None
        assert kind.text(question, stored)
        assert kind.is_correct(question, stored) in (True, False, None)


def test_order_is_shuffled_but_never_solved():
    for _ in range(30):
        view = qtypes.get("order").for_students({"options": ["x", "y", "z"]})
        assert view["ids"] != [0, 1, 2] and sorted(view["ids"]) == [0, 1, 2]
        assert view["options"] == [["x", "y", "z"][i] for i in view["ids"]]
