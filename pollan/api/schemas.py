"""Request bodies. Field rules that the domain layer already enforces (email domain, password length, question
definitions) are left to it, so its messages reach the user; these models only fix the shape of each body.
"""
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

MAX_POLL_CHARS = 200_000


class LoginBody(BaseModel):
    # optional so a missing field is a wrong login (401), as before, not a validation error
    email: str | None = None
    password: str | None = None


class RegisterBody(BaseModel):
    email: str | None = None
    password: str | None = None
    first_name: str | None = None
    last_name: str | None = None


class UploadBody(BaseModel):
    markdown: str = Field(max_length=MAX_POLL_CHARS, description="The poll file: a heading, then numbered questions.")


class QuestionUpdate(BaseModel):
    """The fields to change; fields left out keep their value. Each change is checked against the question type."""
    model_config = ConfigDict(extra="forbid")

    prompt: str | None = None
    type: str | None = None
    options: list[Any] | None = None
    correct: list[Any] | None = None


class StartSessionBody(BaseModel):
    poll_id: int
    group_name: str | None = Field(None, description="null: open to every signed-in user")
