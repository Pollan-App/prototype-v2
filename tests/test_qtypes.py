import random

import pytest

from pollan import parser, qtypes
from pollan.errors import Invalid

QUESTIONS = {
    "mcq": {"type": "mcq", "options": ["a", "b", "c"], "correct": [1]},
    "msq": {"type": "msq", "options": ["a", "b", "c"], "correct": [0, 2]},
    "frq": {"type": "frq", "options": [], "correct": None},
    "slider": {"type": "slider", "options": [0, 10], "correct": [7]},
    "order": {"type": "order", "options": ["x", "y", "z"], "correct": [0, 1, 2]},
    "fib": {"type": "fib", "options": [], "correct": [["a", "b"]]},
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


FIB_PROMPT = "A ___ is LIFO and a ____ is FIFO."
FIB = {"type": "fib", "options": [], "correct": [["Stack"], ["queue", "line"]], "prompt": FIB_PROMPT}


def student_view():
    return qtypes.get("fib").for_students({"question_id": 1, "position": 1, "type": "fib", "options": [],
                                           "prompt": FIB_PROMPT})


def test_fill_in_the_blank_counts_blanks():
    assert qtypes.blank_count(FIB_PROMPT) == 2
    assert qtypes.blank_count("two __ underscores, a code _x_y_ name, none") == 0
    assert qtypes.blank_count("```\nfor i in ____(3):\n```") == 1  # blanks in code count
    view = student_view()
    assert view["blanks"] == 2 and view["options"] == [] and "correct" not in view  # nothing to give away


def test_fill_in_the_blank_is_graded_blank_by_blank_ignoring_case_and_spacing():
    kind = qtypes.get("fib")
    right = kind.normalise(student_view(), ["  stack ", "LINE"])
    assert right == '["stack", "LINE"]' and kind.is_correct(FIB, right) is True
    assert kind.is_correct(FIB, kind.normalise(student_view(), ["stack", "queue"])) is True
    assert kind.is_correct(FIB, kind.normalise(student_view(), ["queue", "stack"])) is False  # swapped
    assert kind.is_correct(FIB, kind.normalise(student_view(), ["stack", ""])) is False  # one left empty
    assert kind.is_correct(FIB, kind.normalise(student_view(), ["stack", "a  b"])) is False
    spaced = {**FIB, "correct": [["a b"], ["x"]]}
    assert kind.is_correct(spaced, kind.normalise(student_view(), ["A    B", "x"])) is True  # inner spaces too
    assert kind.is_correct({**FIB, "correct": []}, right) is None and kind.graded({**FIB, "correct": []}) is False


def test_fill_in_the_blank_answers_need_one_text_per_blank():
    kind, view = qtypes.get("fib"), student_view()
    for bad in (["only one"], ["a", "b", "c"], ["", ""], ["  ", ""], "text", None, [1, 2], ["a", None],
                ["a", "x" * (qtypes.MAX_BLANK_CHARS + 1)], {"0": "a"}):
        assert kind.normalise(view, bad) is None, bad
    assert kind.normalise(view, ["a", ""]) == '["a", ""]'  # a blank may be left empty if another is filled
    one = kind.for_students({"prompt": "Just one ___"})
    assert kind.normalise(one, "text") == '["text"]'  # a bare string is fine for a single blank
    assert kind.normalise(kind.for_students({"prompt": "no blank marker at all"}), ["x"]) == '["x"]'  # treated as one


def test_fill_in_the_blank_text_and_tally():
    kind = qtypes.get("fib")
    stored = [kind.normalise(student_view(), a) for a in (["stack", "line"], ["Stack", "queue"], ["x", ""])]
    assert [kind.text(FIB, s) for s in stored] == ["stack | line", "Stack | queue", "x | –"]
    assert kind.text(FIB, '["Paris"]') == "Paris"
    assert kind.tally(FIB, FIB["correct"], stored) == {"labels": ["Correct", "Not correct"], "counts": [2, 1],
                                                       "good": [0]}
    assert kind.tally(FIB, [], stored) is None  # not scored: only the answers
    assert kind.lists_answers and qtypes.get("frq").lists_answers and not qtypes.get("mcq").lists_answers


def test_fill_in_the_blank_definition_checks():
    check = qtypes.get("fib").check
    check([], [["a"], ["b", "c"]], FIB_PROMPT)
    check([], [], FIB_PROMPT)  # not scored
    check([], [["a"]])  # no prompt to compare with: only the shape is checked
    for options, correct, prompt, message in [
        (["x"], [], FIB_PROMPT, "no options"),
        ([], [["a"]], FIB_PROMPT, "2 blanks but 1 has"),
        ([], [["a"], ["b"]], "no blank", "at least one blank"),
        ([], None, FIB_PROMPT, "must list"),
        ([], [["a"], []], FIB_PROMPT, "1 to 20 accepted"),
        ([], [["a"], [" "]], FIB_PROMPT, "non-empty"),
        ([], [["a"], "b"], FIB_PROMPT, "1 to 20 accepted"),
        ([], [["a"], ["x"] * 21], FIB_PROMPT, "1 to 20 accepted"),
    ]:
        with pytest.raises(Invalid, match=message):
            check(options, correct, prompt)


def test_tidy_and_defaults():
    assert qtypes.get("fib").tidy([], [[" a ", "b "], ["c"]]) == ([], [["a", "b"], ["c"]])
    assert qtypes.get("mcq").tidy([" x ", "y"], [0]) == (["x", "y"], [0])
    assert qtypes.get("order").default_correct(["a", "b", "c"]) == [0, 1, 2]
    assert qtypes.get("frq").default_correct([]) is None and qtypes.get("slider").default_correct([0, 5]) is None
    assert qtypes.get("mcq").default_correct(["a"]) == [] and qtypes.get("fib").default_correct([]) == []
