import re
from dataclasses import dataclass

HEADING = re.compile(r"^#+\s+(.+?)\s*$")
QUESTION = re.compile(r"^\s*\d+\.\s+(.+?)\s*$")
OPTION = re.compile(r"^\s*[-*]\s+\[([ xX])\]\s+(.+?)\s*$")


class ParseError(ValueError):
    pass


@dataclass
class ParsedQuestion:
    position: int
    prompt: str
    type: str  # 'mcq' or 'frq'
    options: list
    correct: list | None  # indexes of the options marked [x]; None for frq


def parse_markdown(text):
    """Parse a poll md file into (title, [ParsedQuestion]).

    The first heading is the poll title and each numbered item is a question. Checkbox lines
    under it are its options ([x] = correct). A question with no options is free response.
    """
    title = None
    drafts = []  # [prompt, options, correct]
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        if m := HEADING.match(line):
            title = title or m.group(1)
        elif m := QUESTION.match(line):
            drafts.append([m.group(1), [], []])
        elif m := OPTION.match(line):
            if not drafts:
                raise ParseError(f"line {n}: option before any question")
            draft = drafts[-1]
            if m.group(1).lower() == "x":
                draft[2].append(len(draft[1]))
            draft[1].append(m.group(2))
        else:
            raise ParseError(f"line {n}: unrecognised line {line.strip()!r}")
    if title is None:
        raise ParseError("no heading found: the first '# heading' is the poll title")
    if not drafts:
        raise ParseError("no questions found")
    return title, [
        ParsedQuestion(i, prompt, "mcq" if options else "frq", options, correct if options else None)
        for i, (prompt, options, correct) in enumerate(drafts, 1)
    ]
