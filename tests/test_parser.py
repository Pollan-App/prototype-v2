import pytest

from pollan.parser import ParseError, parse_markdown
from tests.conftest import TEMPLATE


def test_template():
    title, qs = parse_markdown(TEMPLATE.read_text())
    assert title == "Test question"
    assert [q.type for q in qs] == ["mcq", "mcq", "mcq", "frq", "mcq"]
    assert [q.position for q in qs] == [1, 2, 3, 4, 5]
    assert qs[4].options == ["ok", "ok2"] and qs[4].correct == []  # nothing marked: ungraded
    assert qs[0].options == ["A", "B", "C", "D"] and qs[0].correct == [0]
    assert qs[1].options[0] == "$x^{2}$" and qs[1].correct == [1]  # LaTeX kept raw
    assert qs[2].options == ["yes"] and qs[2].correct == [0]  # single option
    assert qs[3].prompt == "What's your name?" and qs[3].options == [] and qs[3].correct is None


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
    ("# T\n1. Q\nsome stray text\n", "line 3"),
])
def test_errors(text, message):
    with pytest.raises(ParseError, match=message):
        parse_markdown(text)
