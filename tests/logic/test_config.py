"""Configuration (spec: *Configuration*)."""

from pathlib import Path

import pytest

from src.config import load_config
from src.errors import ConfigError
from tests.helpers import write_config

EXAMPLE = Path(__file__).resolve().parents[2] / "data" / "config.example.toml"

DEFAULTS = {
    "host": "0.0.0.0",
    "port": 8000,
    "redis_port": 6391,
    "public_url": "",
    "registration_email_domain": "",
    "min_password_length": 8,
    "token_ttl_hours": 12,
    "fingerprint_policy": "alert",
    "flush_interval_seconds": 1,
    "host_view_max_updates_per_second": 0,
}


def assert_defaults(config):
    for key, value in DEFAULTS.items():
        assert getattr(config, key) == value, key
    assert config.participation.mode == "any"
    assert config.participation.min_fraction == 0.5


def test_missing_file_gives_the_defaults(tmp_path):
    assert_defaults(load_config(tmp_path / "config.toml"))


def test_the_template_holds_the_defaults():
    assert_defaults(load_config(EXAMPLE))


def test_an_empty_file_gives_the_defaults(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text("", encoding="utf-8")
    assert_defaults(load_config(p))


def test_values_are_read(tmp_path):
    config = load_config(write_config(
        tmp_path / "config.toml", host="127.0.0.1", port=9000, redis_port=9001, fingerprint_policy="block",
        participation__mode="fraction", participation__min_fraction=0.75))
    assert config.host == "127.0.0.1"
    assert config.port == 9000
    assert config.redis_port == 9001
    assert config.fingerprint_policy == "block"
    assert config.participation.mode == "fraction"
    assert config.participation.min_fraction == 0.75


@pytest.mark.parametrize("key, value", [
    ("host", "0.0.0.0"), ("host", "127.0.0.1"), ("host", "192.168.1.57"), ("host", "::1"),
    ("port", 1), ("port", 65535),
    ("min_password_length", 6), ("min_password_length", 128),
    ("token_ttl_hours", 1), ("token_ttl_hours", 168),
    ("flush_interval_seconds", 0.2), ("flush_interval_seconds", 10),
    ("host_view_max_updates_per_second", 0), ("host_view_max_updates_per_second", 20),
    ("fingerprint_policy", "alert"), ("fingerprint_policy", "block"),
    ("registration_email_domain", ""), ("registration_email_domain", "school.edu"),
    ("public_url", ""), ("public_url", "http://pollan.local:8000/"), ("public_url", "https://10.0.0.2/"),
    ("participation__mode", "any"), ("participation__mode", "fraction"),
    ("participation__min_fraction", 1), ("participation__min_fraction", 0.01),
])
def test_boundary_values_are_accepted(tmp_path, key, value):
    load_config(write_config(tmp_path / "config.toml", **{key: value}))


@pytest.mark.parametrize("key, value", [
    ("host", "localhost"), ("host", ""), ("host", "256.0.0.1"), ("host", 127),
    ("port", 0), ("port", 65536), ("port", "8000"),
    ("redis_port", 0), ("redis_port", 65536),
    ("min_password_length", 5), ("min_password_length", 129),
    ("token_ttl_hours", 0), ("token_ttl_hours", 169),
    ("flush_interval_seconds", 0.1), ("flush_interval_seconds", 11),
    ("host_view_max_updates_per_second", -1), ("host_view_max_updates_per_second", 21),
    ("fingerprint_policy", "warn"),
    ("registration_email_domain", "a@school.edu"),
    ("public_url", "ftp://pollan.local/"), ("public_url", "pollan.local"),
    ("participation__mode", "some"),
    ("participation__min_fraction", 0), ("participation__min_fraction", 1.5),
])
def test_invalid_values_are_refused_naming_the_key(tmp_path, key, value):
    with pytest.raises(ConfigError) as e:
        load_config(write_config(tmp_path / "config.toml", **{key: value}))
    assert key.split("__")[-1] in str(e.value)


def test_redis_port_must_differ_from_port(tmp_path):
    with pytest.raises(ConfigError) as e:
        load_config(write_config(tmp_path / "config.toml", port=9000, redis_port=9000))
    assert "redis_port" in str(e.value)


def test_unknown_key_is_refused_naming_it(tmp_path):
    with pytest.raises(ConfigError) as e:
        load_config(write_config(tmp_path / "config.toml", flush_interval=1))
    assert "flush_interval" in str(e.value)


def test_unknown_key_in_participation_is_refused(tmp_path):
    with pytest.raises(ConfigError) as e:
        load_config(write_config(tmp_path / "config.toml", participation__minimum=0.5))
    assert "minimum" in str(e.value)


def test_a_file_that_is_not_toml_is_refused(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text("port = = 8000\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(p)
