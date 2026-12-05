"""Configuration (spec: *Configuration*). Read once, at startup."""

import ipaddress
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from src.errors import ConfigError


@dataclass(frozen=True)
class Participation:
    mode: str = "any"
    min_fraction: float = 0.5


@dataclass(frozen=True)
class Config:
    host: str = "0.0.0.0"
    port: int = 8000
    redis_port: int = 6391
    public_url: str = ""
    registration_email_domain: str = ""
    min_password_length: int = 8
    token_ttl_hours: int = 12
    fingerprint_policy: str = "alert"
    flush_interval_seconds: float = 1
    host_view_max_updates_per_second: int = 0
    participation: Participation = field(default_factory=Participation)


def _int_from(low, high):
    # type() rather than isinstance(): true is not a whole number
    return (lambda v: type(v) is int and low <= v <= high), f"a whole number from {low} to {high}"


def _number(check):
    return lambda v: type(v) in (int, float) and check(v)


def _text(check):
    return lambda v: type(v) is str and check(v)


def _is_ip(v):
    try:
        ipaddress.ip_address(v)
    except ValueError:
        return False
    return True


def _one_of(*choices):
    return _text(lambda v: v in choices), " or ".join(f'"{c}"' for c in choices)


# key -> (is it valid?, what a valid value is)
_TOP_RULES = {
    "host": (_text(_is_ip), "an IP address, such as 0.0.0.0 or 127.0.0.1"),
    "port": _int_from(1, 65535),
    "redis_port": _int_from(1, 65535),
    "public_url": (_text(lambda v: v == "" or v.startswith(("http://", "https://"))),
                   "empty, or an http:// or https:// URL"),
    "registration_email_domain": (_text(lambda v: "@" not in v), "empty, or a domain without @"),
    "min_password_length": _int_from(6, 128),
    "token_ttl_hours": _int_from(1, 168),
    "fingerprint_policy": _one_of("alert", "block"),
    "flush_interval_seconds": (_number(lambda v: 0.2 <= v <= 10), "a number from 0.2 to 10"),
    "host_view_max_updates_per_second": _int_from(0, 20),
}

_PARTICIPATION_RULES = {
    "mode": _one_of("any", "fraction"),
    "min_fraction": (_number(lambda v: 0 < v <= 1), "a number above 0 and at most 1"),
}


def _check(table, rules, prefix=""):
    for key, value in table.items():
        if key not in rules:
            raise ConfigError(f"unknown configuration key: {prefix}{key}")
        is_valid, expected = rules[key]
        if not is_valid(value):
            raise ConfigError(f"invalid {prefix}{key}: it must be {expected}")


def load_config(path):
    """The configuration in `path`. A missing or empty file gives the defaults."""
    path = Path(path)
    try:
        with path.open("rb") as f:
            table = tomllib.load(f)
    except FileNotFoundError:
        return Config()
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"cannot read {path}: {e}") from e

    participation = table.pop("participation", {})
    if not isinstance(participation, dict):
        raise ConfigError("invalid participation: it must be a [participation] table")
    _check(table, _TOP_RULES)
    _check(participation, _PARTICIPATION_RULES, "participation.")

    config = Config(**table, participation=Participation(**participation))
    if config.redis_port == config.port:
        raise ConfigError("invalid redis_port: it must differ from port")
    return config
