"""Question definitions: the six types, their limits and how bad ones are reported
(spec: *Question types*, *Limits*, *Invalid definitions*)."""

import pytest

from tests.helpers import assert_error

OK = {
    "mcq": {"type": "mcq", "prompt": "Pick", "options": ["A", "B"], "correct": [0]},
    "msq": {"type": "msq", "prompt": "Pick", "options": ["A", "B"], "correct": [0, 1]},
    "frq": {"type": "frq", "prompt": "Say"},
    "slider": {"type": "slider", "prompt": "Rate", "min": 0, "max": 10, "correct": 5},
    "order": {"type": "order", "prompt": "Rank", "options": ["A", "B"]},
    "fib": {"type": "fib", "prompt": "A ___ is LIFO; a ___ is FIFO.", "correct": [["stack"], ["queue", "line"]]},
}


def post(client, headers, questions, title="Poll"):
    return client.post("/polls", json={"title": title, "questions": questions}, headers=headers)


def q(base, **changes):
    """A copy of OK[base] with changes; a value of ... removes the field."""
    d = dict(OK[base])
    for k, v in changes.items():
        if v is ...:
            d.pop(k, None)
        else:
            d[k] = v
    return d


# ---- valid definitions ----

@pytest.mark.parametrize("question", [
    q("mcq"), q("msq"), q("frq"), q("slider"), q("order"),
    q("mcq", correct=[0, 1]),                           # several correct options
    q("mcq", correct=[]), q("mcq", correct=...),        # not scored
    q("msq", correct=...),
    q("slider", correct=...),
    q("slider", min=-5, max=5, correct=-5), q("slider", correct=10),
    q("slider", min=0, max=1000),                       # max - min at most 1000
    q("mcq", options=[str(i) for i in range(10)]),      # 10 options
    q("order", options=[str(i) for i in range(10)]),
    q("mcq", options=["x" * 200, "y"]),
    q("mcq", options=["a", "A"]),                       # duplicates are case-sensitive
    q("frq", prompt="x" * 2000),
    q("mcq", prompt="Is $x^2$ `code`?"),                # prompts are plain text, rendered later
    q("fib"),
    q("fib", correct=...),                              # not scored
    q("fib", prompt="for i in ___(3):", correct=[["range"]]),           # a blank inside code
    q("fib", prompt="```\nx = ___\n```\nand ___", correct=[["1"], ["2"]]),
    q("fib", prompt="Only ______ here", correct=[["one"]]),             # a long run is one blank
    q("fib", prompt="my_var, _x_y_ and __ are not blanks: ___", correct=[["one"]]),
    q("fib", prompt=" ".join(["___"] * 10), correct=[["x"]] * 10),      # 10 blanks
    q("fib", correct=[[str(i) for i in range(20)], ["queue"]]),         # 20 spellings
    q("fib", correct=[["x" * 128], ["queue"]]),
    q("fib", correct=[["  " + "x" * 128 + "  "], ["queue"]]),           # 128 after trimming
    q("fib", correct=[["stack", "Stack"], ["a b", "a  b"]]),            # case and inner spacing differ
])
def test_valid_definitions_are_accepted(client, host_headers, question):
    r = post(client, host_headers, [question])
    assert r.status_code == 201, r.text


def test_a_poll_with_100_questions_is_accepted(client, host_headers):
    assert post(client, host_headers, [q("frq")] * 100).status_code == 201


# ---- the whole poll ----

@pytest.mark.parametrize("questions", [[], None, "frq", [q("frq")] * 101])
def test_bad_question_lists_are_refused(client, host_headers, questions):
    assert_error(post(client, host_headers, questions), 400, field="questions")


def test_a_missing_question_list_is_refused(client, host_headers):
    assert_error(client.post("/polls", json={"title": "Poll"}, headers=host_headers), 400, field="questions")


def test_a_question_that_is_not_an_object_is_refused(client, host_headers):
    assert_error(post(client, host_headers, [q("frq"), "frq"]), 400, field="questions[1]")


# ---- invalid definitions: (question, field path within it) ----

INVALID = [
    # shared fields
    (q("frq", type=...), "type"),
    (q("frq", type="essay"), "type"),
    (q("frq", type=1), "type"),
    (q("frq", prompt=...), "prompt"),
    (q("frq", prompt=""), "prompt"),
    (q("frq", prompt="   "), "prompt"),
    (q("frq", prompt="x" * 2001), "prompt"),
    (q("frq", prompt=5), "prompt"),
    # unknown fields
    (q("mcq", corect=[0]), "corect"),
    (q("frq", options=["A", "B"]), "options"),
    (q("frq", correct="yes"), "correct"),
    (q("order", correct=[0, 1]), "correct"),
    (q("slider", options=["A", "B"]), "options"),
    # options (mcq, msq, order)
    (q("mcq", options=...), "options"),
    (q("mcq", options="A,B"), "options"),
    (q("mcq", options=["A"]), "options"),
    (q("msq", options=[str(i) for i in range(11)]), "options"),
    (q("order", options=["A"]), "options"),
    (q("mcq", options=["A", ""]), "options[1]"),
    (q("mcq", options=["A", "   "]), "options[1]"),
    (q("mcq", options=["A", "x" * 201]), "options[1]"),
    (q("mcq", options=["A", 2]), "options[1]"),
    (q("mcq", options=["A", "B", " A "]), "options[2]"),   # a duplicate after trimming
    (q("order", options=["A", "A"]), "options[1]"),
    # correct (mcq, msq)
    (q("mcq", correct=[2]), "correct"),
    (q("mcq", correct=[-1]), "correct"),
    (q("mcq", correct=[0, 0]), "correct"),
    (q("mcq", correct=0), "correct"),
    (q("mcq", correct=[1.0]), "correct"),
    (q("mcq", correct=["0"]), "correct"),
    (q("mcq", correct=[True]), "correct"),
    (q("msq", correct=[0, 5]), "correct"),
    # slider
    (q("slider", min=...), "min"),
    (q("slider", max=...), "max"),
    (q("slider", min=1.5), "min"),
    (q("slider", max="10"), "max"),
    (q("slider", min=True), "min"),
    (q("slider", min=10, max=10, correct=...), "max"),
    (q("slider", min=10, max=0, correct=...), "max"),
    (q("slider", min=0, max=1001, correct=...), "max"),
    (q("slider", correct=11), "correct"),
    (q("slider", correct=-1), "correct"),
    (q("slider", correct=5.5), "correct"),
    # fib: blanks in the prompt
    (q("fib", prompt="No blank here", correct=...), "prompt"),
    (q("fib", prompt="Only __ two underscores", correct=...), "prompt"),
    (q("fib", prompt="my_var and _x_y_", correct=...), "prompt"),
    (q("fib", prompt=" ".join(["___"] * 11), correct=...), "prompt"),
    (q("fib", prompt="", correct=...), "prompt"),
    # fib: correct, one list of spellings per blank
    (q("fib", correct="stack"), "correct"),
    (q("fib", correct={"0": ["stack"]}), "correct"),
    (q("fib", correct=[]), "correct"),                           # only an omitted correct means unscored
    (q("fib", correct=[["stack"]]), "correct"),                   # 2 blanks, 1 list
    (q("fib", correct=[["stack"], ["queue"], ["heap"]]), "correct"),
    (q("fib", correct=[["stack"], "queue"]), "correct[1]"),
    (q("fib", correct=[["stack"], []]), "correct[1]"),
    (q("fib", correct=[[str(i) for i in range(21)], ["queue"]]), "correct[0]"),
    (q("fib", correct=[["stack"], [""]]), "correct[1][0]"),
    (q("fib", correct=[["stack"], ["   "]]), "correct[1][0]"),
    (q("fib", correct=[["stack"], ["queue", 5]]), "correct[1][1]"),
    (q("fib", correct=[["stack"], ["queue", None]]), "correct[1][1]"),
    (q("fib", correct=[["x" * 129], ["queue"]]), "correct[0][0]"),
    (q("fib", correct=[["stack", " stack "], ["queue"]]), "correct[0][1]"),  # a duplicate after trimming
    (q("fib", options=["A", "B"]), "options"),
]


@pytest.mark.parametrize("question, field", INVALID)
def test_invalid_definitions_name_the_field(client, host_headers, question, field):
    assert_error(post(client, host_headers, [q("frq"), question]), 400, field=f"questions[1].{field}")
    assert client.get("/polls", headers=host_headers).json() == []


def test_the_message_counts_from_one(client, host_headers):
    body = assert_error(post(client, host_headers, [q("frq"), q("frq"), q("mcq", options=["A", ""])]), 400,
                        field="questions[2].options[1]")
    assert "question 3" in body["error"]
    assert "option 2" in body["error"]


def test_only_the_first_error_is_reported(client, host_headers):
    r = post(client, host_headers, [q("frq"), q("frq", prompt=""), q("frq", type="essay")])
    assert_error(r, 400, field="questions[1].prompt")


def test_the_title_is_checked_before_the_questions(client, host_headers):
    assert_error(post(client, host_headers, [q("frq", prompt="")], title=""), 400, field="title")


def test_within_a_question_the_type_comes_first(client, host_headers):
    assert_error(post(client, host_headers, [{"type": "essay", "prompt": ""}]), 400, field="questions[0].type")


def test_within_a_question_the_prompt_comes_before_the_types_fields(client, host_headers):
    assert_error(post(client, host_headers, [q("mcq", prompt="", options=["A"])]), 400, field="questions[0].prompt")


def test_a_fib_with_the_wrong_number_of_spelling_lists_says_both_counts(client, host_headers):
    body = assert_error(post(client, host_headers, [q("fib", correct=[["stack"], ["queue"], ["heap"]])]), 400,
                        field="questions[0].correct")
    assert "2 blanks" in body["error"]
    assert "3" in body["error"]


def test_fib_blanks_need_no_spaces_around_them(client, host_headers):
    """`a____b` and `x___` are blanks too: three or more underscores anywhere, not only between spaces."""
    assert post(client, host_headers, [q("fib", prompt="x___ and a____b", correct=[["1"], ["2"]])]).status_code == 201
