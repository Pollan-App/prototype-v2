"""The skeleton: pages, static files, /info and the error format (spec: *Pages*, *API*)."""

import re

from tests.helpers import assert_error


def test_root_serves_the_participant_page(client):
    r = client.get("/")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert "/static/common.js" in r.text
    assert "/static/host.js" not in r.text  # the file may be renamed with the "participant" wording


def test_host_serves_the_host_page(client):
    r = client.get("/host")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert "/static/host.js" in r.text


def test_static_files_are_served(client):
    for path, kind in [("/static/common.js", "javascript"), ("/static/style.css", "text/css")]:
        r = client.get(path)
        assert r.status_code == 200, path
        assert kind in r.headers["content-type"]


def test_unknown_paths_get_404_in_the_error_format(client):
    assert_error(client.get("/no-such-page"), 404)
    assert_error(client.get("/static/no-such-file.js"), 404)


def test_info_needs_no_sign_in_and_gives_the_participant_url(make_client):
    c = make_client(public_url="http://pollan.local:8000/")
    r = c.get("/info")
    assert r.status_code == 200
    assert r.json() == {"participant_url": "http://pollan.local:8000/"}


def test_info_without_public_url_uses_the_lan_address_or_null(make_client):
    c = make_client(port=8123)
    url = c.get("/info").json()["participant_url"]
    assert url is None or re.fullmatch(r"http://\d{1,3}(\.\d{1,3}){3}:8123/", url), url


def test_malformed_json_is_400_in_the_error_format_never_422(client):
    r = client.post("/auth/login", content="{not json", headers={"Content-Type": "application/json"})
    assert_error(r, 400)
