"""Errors raised below the API layer. None of them know about HTTP frameworks."""


class ConfigError(Exception):
    """The configuration file is unreadable, or has a bad value or an unknown key."""


class SchemaVersionError(Exception):
    """The database was made by a different version of the schema."""


class PollanError(Exception):
    """A refused request. `message` is shown to people; `field` names the one input at fault, if there is one."""

    status = 500

    def __init__(self, message, field=None):
        super().__init__(message)
        self.message = message
        self.field = field


class BadRequest(PollanError):
    status = 400


class Unauthorized(PollanError):
    status = 401


class Forbidden(PollanError):
    status = 403


class NotFound(PollanError):
    status = 404


class Conflict(PollanError):
    status = 409


class Unavailable(PollanError):
    status = 503
