"""What the question types share: the checks on a definition and on a submission.

A type's `data` is the question's definition without `type` and `prompt`, which every type has.
"""

from src.errors import BadRequest

MIN_OPTIONS = 2
MAX_OPTIONS = 10
MAX_OPTION_LENGTH = 200  # an option's label in a definition; a response's limit belongs to its type


class DefinitionError(BadRequest):
    """A bad definition. `field` is the input at fault, relative to what was being checked."""

    def __init__(self, field, message):
        super().__init__(message, field)


class SubmissionError(Exception):
    """A submission the open question cannot take. `reason` is the fixed sentence for its type."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def is_int(x):
    """A JSON whole number: not 1.5, "1" or true."""
    return type(x) is int


def is_text(x):
    """A string that can be stored. JSON can carry half of a surrogate pair, which cannot."""
    if type(x) is not str:
        return False
    try:
        x.encode()
    except UnicodeEncodeError:
        return False
    return True


def check_text(value, field, name, max_length):
    """The trimmed text, 1 to `max_length` characters. `name` is what the message calls it."""
    if value is None:
        raise DefinitionError(field, f"{name} is required")
    if not is_text(value):
        raise DefinitionError(field, f"{name} must be text")
    text = value.strip()
    if not text:
        raise DefinitionError(field, f"{name} is empty")
    if len(text) > max_length:
        raise DefinitionError(field, f"{name} must be at most {max_length} characters")
    return text


def check_options(value):
    """The trimmed options."""
    if type(value) is not list or not MIN_OPTIONS <= len(value) <= MAX_OPTIONS:
        raise DefinitionError("options", f"options must be a list of {MIN_OPTIONS} to {MAX_OPTIONS} items")
    options = []
    for i, item in enumerate(value):
        field = f"options[{i}]"
        option = check_text(item, field, f"option {i + 1}", MAX_OPTION_LENGTH)
        if option in options:
            raise DefinitionError(field, f"option {i + 1} repeats option {options.index(option) + 1}")
        options.append(option)
    return options


def is_index(x, options):
    return is_int(x) and 0 <= x < len(options)


def are_indexes(value, options):
    """A list of valid option indexes, none of them twice."""
    return (type(value) is list and all(is_index(x, options) for x in value)
            and len(set(value)) == len(value))


class QuestionType:
    """One kind of question. A subclass provides:

    validate_fields(data)             the normalized data, or DefinitionError
    validate_submission(data, value)  the form that is stored, or SubmissionError
    is_scored(data)                   whether the question has a correct answer
    grade(data, submission)           a scored question's credit for a stored submission, from 0 to 1
    count(data, responses)            the type's own tally; responses are
                                      {email, first_name, last_name, submission, timestamp}
    readable(data, submission)        a stored submission as text, for the CSV
    random_submission(public)         a valid submission made from the public view, for `simulate`
    """

    fields = ()  # the keys a definition may have besides type and prompt

    def validate(self, data):
        """The checked definition, with defaults filled in. Unknown fields come first, so a typo is named."""
        for key in data:
            if key not in self.fields:
                name = key if is_text(key) else ascii(key)
                raise DefinitionError(name, f"unknown field {name}")
        return self.validate_fields(data)

    def tally(self, data, responses):
        """What the host's live view and the summary show (spec: *Tallies*): the type's own counts and,
        when the question is scored, `mean_credit`, the unrounded average credit, or None with no responses."""
        result = self.count(data, responses)
        if self.is_scored(data):
            credits = [self.grade(data, r["submission"]) for r in responses]
            result["mean_credit"] = sum(credits) / len(credits) if credits else None
        return result

    def public_view(self, data):
        """What participants get of the definition: everything but the correct answer."""
        return {key: value for key, value in data.items() if key != "correct"}
