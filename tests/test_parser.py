import pytest

from pollan.parser import ParseError, parse_markdown
from tests.conftest import TEMPLATE


def test_template():
    title, qs = parse_markdown(TEMPLATE.read_text())
    assert title == "Test question"
    assert [q.type for q in qs] == ["mcq", "mcq", "msq", "mcq", "frq", "mcq", "slider", "order"]
    assert [q.position for q in qs] == list(range(1, 9))
    assert qs[5].options == ["ok", "ok2"] and qs[5].correct == []  # nothing marked: ungraded
    assert qs[0].options == ["A", "B", "C", "D"] and qs[0].correct == [0]
    assert not qs[0].prompt.endswith("#mcq_1")  # the tag is not part of the prompt
    assert qs[1].options[0] == "$x^{2}$" and qs[1].correct == [1, 3]  # #mcq_1: several right answers allowed
    assert qs[2].correct == [1, 3]
    assert qs[3].options == ["yes"] and qs[3].correct == [0]  # single option
    assert qs[4].prompt == "Example FRQ. What's your name?" and qs[4].options == [] and qs[4].correct is None
    assert qs[6].options == [0, 30] and qs[6].correct == [21]
    assert qs[7].options[0] == "$\\mathbb{O}(1)$" and qs[7].correct == [0, 1, 2, 3]


def test_mcq_with_nothing_marked_is_ungraded():
    _, qs = parse_markdown("# T\n1. Q\n\t- [ ] a\n\t- [ ] b\n")
    assert qs[0].type == "mcq" and qs[0].correct == []


def test_multiple_correct():
    _, qs = parse_markdown("# T\n1. Q\n- [x] a\n- [ ] b\n- [X] c\n")
    assert qs[0].correct == [0, 2]


@pytest.mark.parametrize("text, message", [
    ("1. Q\n- [x] a\n", "no heading"),
    ("# T\n", "no questions"),
    ("# T\n- [x] a\n", "before any question"),
    ("# T\n1. Q\n- [x] a\nsome stray text\n", "line 4: question text after its options"),
    ("# T\nstray text\n", "line 2: unrecognised"),
    ("# T\n1. Q\n```\ncode\n", "line 3: a code block is never closed"),
    ("# T\n```\ncode\n```\n", "before any question"),
    ("# T\n1. Q\n- [x] a\n```\nx\n```\n", "after its options"),
])
def test_errors(text, message):
    with pytest.raises(ParseError, match=message):
        parse_markdown(text)


def test_untagged_questions_are_inferred():
    _, qs = parse_markdown("# T\n1. A\n- [x] a\n- [ ] b\n2. B\n- [x] a\n- [x] b\n3. C\n")
    assert [q.type for q in qs] == ["mcq", "msq", "frq"]


def test_tag_is_only_read_at_the_end():
    _, qs = parse_markdown("# T\n1. Is C# or #frq better?\n- [x] a\n")
    assert qs[0].type == "mcq" and qs[0].prompt == "Is C# or #frq better?"


@pytest.mark.parametrize("text, message", [
    ("# T\n1. Q #nope\n", "unknown tag #nope"),
    ("# T\n1. Q #frq\n- [x] a\n", "cannot have options"),
    ("# T\n1. Q #mcq_1\n", "needs checkbox options"),
    ("# T\n1. Q #range\n- 0\n- 10\n", "three numbers"),
    ("# T\n1. Q #range\n- 0\n- 10\n- 11\n", "min <= correct <= max"),
    ("# T\n1. Q #range\n- 10\n- 0\n- 5\n", "min < max"),
    ("# T\n1. Q #range\n- 0\n- 1000\n- 5\n", "too wide"),
    ("# T\n1. Q\n- 5\n", "need a #range or #order"),
    ("# T\n1. Q #order\n\t1. only one\n", "at least two"),
    ("# T\n1. Q #order\n\t- [x] a\n\t- [ ] b\n", "cannot have options"),
])
def test_tag_errors(text, message):
    with pytest.raises(ParseError, match=message):
        parse_markdown(text)


def test_order_items_stay_with_their_question():
    _, qs = parse_markdown("# T\n1. First #order\n\t1. x\n\t2. y\n2. Second\n")
    assert qs[0].type == "order" and qs[0].options == ["x", "y"] and qs[1].type == "frq"


def test_prompt_can_go_on_over_several_lines():
    _, qs = parse_markdown("# T\n1. What does this print? #mcq_1\n   It is Python.\n\t- [x] 1\n\t- [ ] 2\n2. Next\n")
    assert qs[0].prompt == "What does this print?\nIt is Python." and qs[0].type == "mcq"
    assert qs[1].prompt == "Next"


def test_code_blocks_are_kept_as_written():
    text = ("# T\n1. Trace it #frq\n\t```python\n\tfor i in range(3):\n\t    print(i)  # 1. not a question\n\n"
            "\t```\n2. B\n")
    _, qs = parse_markdown(text)
    assert qs[0].prompt == "Trace it\n```python\nfor i in range(3):\n    print(i)  # 1. not a question\n\n```"
    assert qs[0].type == "frq" and len(qs) == 2


# --- fill in the blank ---------------------------------------------------------------------

FIB = "# T\n1. A ____ is LIFO and a ___ is FIFO. #fib\n\t- stack\n\t- queue | line\n"


def test_fill_in_the_blank():
    _, qs = parse_markdown(FIB)
    q = qs[0]
    assert q.type == "fib" and q.options == []
    assert q.correct == [["stack"], ["queue", "line"]]  # one list of accepted spellings per blank
    assert q.prompt == "A ____ is LIFO and a ___ is FIFO."  # the tag is gone, the blanks stay


def test_fill_in_the_blank_without_answers_is_not_scored():
    _, qs = parse_markdown("# T\n1. Name a data structure: ____ #fib\n2. Next\n")
    assert qs[0].type == "fib" and qs[0].correct == [] and qs[1].type == "frq"


def test_fill_in_the_blank_answers_can_be_numbers_and_stay_with_their_question():
    _, qs = parse_markdown("# T\n1. 6 x 7 = ___ #fib\n\t- 42\n2. Next #range\n\t- 0\n\t- 5\n\t- 2\n")
    assert qs[0].correct == [["42"]] and qs[1].type == "slider" and qs[1].options == [0, 5]


def test_fill_in_the_blank_blanks_may_sit_in_a_code_block():
    text = "# T\n1. Complete it #fib\n\t```python\n\tfor i in ___(3):\n\t    print(i)\n\t```\n\t- range\n"
    _, qs = parse_markdown(text)
    assert qs[0].prompt.count("___") == 1 and qs[0].correct == [["range"]]


@pytest.mark.parametrize("text, message", [
    ("# T\n1. No blank here #fib\n", "line 2: a #fib question needs at least one blank"),
    ("# T\n1. Only __ two underscores #fib\n", "needs at least one blank"),
    ("# T\n1. One ___ blank #fib\n\t- a\n\t- b\n", "1 blank but 2 answer lines"),
    ("# T\n1. Two ___ and ___ #fib\n\t- a\n", "2 blanks but 1 answer line"),
    ("# T\n1. One ___ #fib\n\t- [x] a\n", "cannot have options"),
    ("# T\n1. One ___ #fib\n\t- |\n", "needs some text"),
    ("# T\n1. One ___ #fib\n\t- a\n\tstray text\n", "after its options"),
])
def test_fill_in_the_blank_errors(text, message):
    with pytest.raises(ParseError, match=message):
        parse_markdown(text)
