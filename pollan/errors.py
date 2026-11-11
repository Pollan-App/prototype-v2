class PollanError(Exception):
    """A problem the user can fix (bad input, wrong state); shown as a message, not a traceback.

    `status` is the HTTP status the web app answers with; the subclasses name the common ones.
    """
    status = 400


class NotFound(PollanError):
    status = 404


class Conflict(PollanError):
    """The request is fine but the state forbids it (a used question, the last question, an ended session)."""
    status = 409


class Invalid(PollanError):
    status = 422
