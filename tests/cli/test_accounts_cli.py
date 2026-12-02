"""The account commands: create-host and reset (spec: *Command line*, *Accounts and login*)."""

import sqlite3

from tests.helpers import HOST_EMAIL, HOST_PASSWORD, assert_error, bearer, login, register


def hosts(data_dir):
    db = sqlite3.connect(data_dir / "pollan.db")
    rows = db.execute("SELECT email, first_name, last_name FROM accounts WHERE role = 'host'").fetchall()
    db.close()
    return rows


def create_host(run_cli, email=HOST_EMAIL, first="Hana", last="Host", passwords=(HOST_PASSWORD, HOST_PASSWORD)):
    return run_cli("create-host", email, "--first", first, "--last", last, passwords=passwords)


# ---- create-host ----

def test_create_host_creates_the_host(client, run_cli, data_dir):
    code, _, _ = create_host(run_cli)
    assert code == 0
    assert hosts(data_dir) == [(HOST_EMAIL, "Hana", "Host")]
    r = login(client, HOST_EMAIL, HOST_PASSWORD)
    assert r.status_code == 200
    assert r.json()["account"]["role"] == "host"


def test_create_host_normalizes_the_email(client, run_cli, data_dir):
    assert create_host(run_cli, email="  Host@Example.TEST ")[0] == 0
    assert hosts(data_dir)[0][0] == "host@example.test"


def test_create_host_refuses_when_the_passwords_differ(client, run_cli, data_dir):
    code, _, err = create_host(run_cli, passwords=(HOST_PASSWORD, "something-else"))
    assert code == 1
    assert err.strip()
    assert hosts(data_dir) == []


def test_create_host_applies_the_password_rules(client, run_cli, data_dir):
    code, _, err = create_host(run_cli, passwords=("short", "short"))
    assert code == 1
    assert err.strip()
    assert hosts(data_dir) == []


def test_create_host_refuses_a_bad_email(client, run_cli, data_dir):
    assert create_host(run_cli, email="not-an-email")[0] == 1
    assert hosts(data_dir) == []


def test_there_is_only_ever_one_host(client, run_cli, data_dir):
    assert create_host(run_cli)[0] == 0
    code, _, err = create_host(run_cli, email="second@example.test")
    assert code == 1
    assert len(err.strip().splitlines()) == 1  # one sentence on stderr
    assert hosts(data_dir) == [(HOST_EMAIL, "Hana", "Host")]


def test_create_host_refuses_an_email_already_registered(client, run_cli, data_dir):
    register(client, email="ann@example.test")
    assert create_host(run_cli, email="ann@example.test")[0] == 1
    assert hosts(data_dir) == []


def test_create_host_with_missing_arguments_exits_2(client, run_cli):
    assert run_cli("create-host", HOST_EMAIL, "--first", "Hana")[0] == 2
    assert run_cli("create-host")[0] == 2


def test_an_unknown_command_exits_2(run_cli):
    assert run_cli("no-such-command")[0] == 2


# ---- reset ----

def test_reset_asks_first_and_does_nothing_on_no(client, run_cli):
    token = register(client).json()["token"]
    code, out, _ = run_cli("reset", inputs=["n"])
    assert code == 0
    assert "[y/N]" in out
    assert client.get("/auth/me", headers=bearer(token)).status_code == 200


def test_reset_on_an_empty_answer_does_nothing(client, run_cli):
    token = register(client).json()["token"]
    run_cli("reset", inputs=[""])
    assert client.get("/auth/me", headers=bearer(token)).status_code == 200


def test_reset_with_yes_wipes_accounts_and_tokens(client, run_cli, data_dir):
    token = register(client).json()["token"]
    assert create_host(run_cli)[0] == 0
    code, _, _ = run_cli("reset", inputs=["y"])
    assert code == 0
    assert_error(client.get("/auth/me", headers=bearer(token)), 401)
    db = sqlite3.connect(data_dir / "pollan.db")
    assert db.execute("SELECT count(*) FROM accounts").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM tokens").fetchone()[0] == 0
    db.close()


def test_reset_yes_flag_skips_the_question(client, run_cli, data_dir):
    register(client)
    code, _, _ = run_cli("reset", "--yes")  # no inputs: asking would fail the test
    assert code == 0
    db = sqlite3.connect(data_dir / "pollan.db")
    assert db.execute("SELECT count(*) FROM accounts").fetchone()[0] == 0
    db.close()


def test_after_reset_a_host_can_be_created_again(client, run_cli):
    assert create_host(run_cli)[0] == 0
    run_cli("reset", "--yes")
    assert create_host(run_cli, email="new-host@example.test")[0] == 0
