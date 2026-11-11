import re
from dataclasses import dataclass, field

HEADING = re.compile(r"^#+\s+(.+?)\s*$")
QUESTION = re.compile(r"^\s*\d+\.\s+(.+?)\s*$")
OPTION = re.compile(r"^\s*[-*]\s+\[([ xX])\]\s+(.+?)\s*$")
NUMBER = re.compile(r"^\s*[-*]\s+(-?\d+)\s*$")
TRAILING_TAG = re.compile(r"\s+#(\w+)\s*$")
FENCE = re.compile(r"^(\s*)(```|~~~)")

# the #tag at the end of a question line -> the stored question type
TAGS = {"mcq_1": "mcq", "mcq_m": "msq", "frq": "frq", "range": "slider", "order": "order"}
MAX_SLIDER_SPAN = 100


class ParseError(ValueError):
    pass


@dataclass
class ParsedQuestion:
    position: int
    prompt: str
    type: str  # 'mcq' (pick one), 'msq' (pick several), 'frq', 'slider' or 'order'
    options: list  # mcq/msq: the options; slider: [min, max]; order: the items in their correct order
    correct: list | None  # mcq/msq: indexes marked [x]; slider: [value]; order: [0, 1, ...]; None for frq


@dataclass
class _Draft:
    line: int
    prompt: str
    tag: str | None
    options: list = field(default_factory=list)
    marked: list = field(default_factory=list)
    numbers: list = field(default_factory=list)
    items: list = field(default_factory=list)


def _split_tag(n, text):
    """('prompt', 'mcq_1' or None). Only a trailing #tag is read; an unknown one is an error."""
    m = TRAILING_TAG.search(text)
    if not m:
        return text, None
    if m.group(1) not in TAGS:
        raise ParseError(f"line {n}: unknown tag #{m.group(1)} (use {', '.join('#' + t for t in TAGS)})")
    return text[:m.start()].rstrip(), m.group(1)


def _finish(position, d):
    """Check a draft against its tag (or infer the tag from its sub-items) and build the question."""
    tag = d.tag
    if tag is None:
        if d.numbers or d.items:
            raise ParseError(f"line {d.line}: number or list items need a #range or #order tag")
        tag = ("mcq_m" if len(d.marked) > 1 else "mcq_1") if d.options else "frq"

    def only(*kinds):
        for kind, got in (("options", d.options), ("numbers", d.numbers), ("items", d.items)):
            if got and kind not in kinds:
                raise ParseError(f"line {d.line}: a #{tag} question cannot have {kind} (checkboxes = options, "
                                 "'- 5' = range numbers, nested '1.' = order items)")

    if tag in ("mcq_1", "mcq_m"):
        only("options")
        if not d.options:
            raise ParseError(f"line {d.line}: a #{tag} question needs checkbox options")
        return ParsedQuestion(position, d.prompt, TAGS[tag], d.options, d.marked)
    if tag == "frq":
        only()
        return ParsedQuestion(position, d.prompt, "frq", [], None)
    if tag == "range":
        only("numbers")
        if len(d.numbers) != 3:
            raise ParseError(f"line {d.line}: a #range question needs three numbers: min, max, correct")
        lo, hi, right = d.numbers
        if not lo < hi or not lo <= right <= hi:
            raise ParseError(f"line {d.line}: range needs min < max and min <= correct <= max, got {d.numbers}")
        if hi - lo > MAX_SLIDER_SPAN:
            raise ParseError(f"line {d.line}: range is too wide ({hi - lo}; at most {MAX_SLIDER_SPAN})")
        return ParsedQuestion(position, d.prompt, "slider", [lo, hi], [right])
    only("items")
    if len(d.items) < 2:
        raise ParseError(f"line {d.line}: an #order question needs at least two nested numbered items")
    return ParsedQuestion(position, d.prompt, "order", d.items, list(range(len(d.items))))


def parse_markdown(text):
    """Parse a poll md file into (title, [ParsedQuestion]).

    The first heading is the poll title and each numbered item is a question. A trailing #tag picks the type:
    #mcq_1 (pick one; any number of [x] all count as right), #mcq_m (pick all that apply), #frq (free
    response), #range (three bullets: min, max, correct) or #order (nested numbered items, listed in the
    correct order). Without a tag: checkbox options mean #mcq_1 (#mcq_m if several are marked) and no
    options mean #frq.

    A prompt can go on over more lines, and can hold a fenced code block (``` or ~~~), as long as all of it
    comes before the question's options. Lines inside a code block are kept as written.
    """
    title = None
    drafts = []
    fence = None  # (marker, indent, line) while inside a code block
    for n, line in enumerate(text.splitlines(), 1):
        current = drafts[-1] if drafts else None
        if m := FENCE.match(line):
            if fence is None:
                if not current:
                    raise ParseError(f"line {n}: code block before any question")
                if current.options or current.numbers or current.items:
                    raise ParseError(f"line {n}: question text (a code block) after its options")
                fence = (m.group(2), len(m.group(1)), n)
            elif m.group(2) == fence[0]:
                fence = None
            current.prompt += "\n" + line.strip()
            continue
        if fence is not None:
            indent = len(line) - len(line.lstrip())
            current.prompt += "\n" + line[min(indent, fence[1]):].rstrip()
            continue
        if not line.strip():
            continue
        if m := HEADING.match(line):
            title = title or m.group(1)
        elif (m := QUESTION.match(line)) and current and current.tag == "order" and line[0].isspace():
            current.items.append(m.group(1))  # an indented number under an #order question
        elif m:
            prompt, tag = _split_tag(n, m.group(1))
            drafts.append(_Draft(n, prompt, tag))
        elif m := OPTION.match(line):
            if not current:
                raise ParseError(f"line {n}: option before any question")
            if m.group(1).lower() == "x":
                current.marked.append(len(current.options))
            current.options.append(m.group(2))
        elif m := NUMBER.match(line):
            if not current:
                raise ParseError(f"line {n}: number before any question")
            current.numbers.append(int(m.group(1)))
        elif current and not (current.options or current.numbers or current.items):
            current.prompt += "\n" + line.strip()  # the prompt goes on
        elif current:
            raise ParseError(f"line {n}: question text after its options: {line.strip()!r}")
        else:
            raise ParseError(f"line {n}: unrecognised line {line.strip()!r}")
    if fence is not None:
        raise ParseError(f"line {fence[2]}: a code block is never closed")
    if title is None:
        raise ParseError("no heading found: the first '# heading' is the poll title")
    if not drafts:
        raise ParseError("no questions found")
    return title, [_finish(i, d) for i, d in enumerate(drafts, 1)]
