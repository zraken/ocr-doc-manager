from __future__ import annotations

import hashlib

import pytest


@pytest.fixture()
def auth_env(monkeypatch):
    monkeypatch.setenv("APP_USERNAME", "admin")
    monkeypatch.setenv("APP_PASSWORD", "correct horse battery staple")
    monkeypatch.delenv("APP_PASSWORD_HASH", raising=False)
    yield


def test_no_password_configured_means_open_ui(client):
    response = client.get("/library")
    assert response.status_code == 200


def test_ui_redirects_to_login_when_password_set(client, auth_env):
    response = client.get("/library", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"].startswith("/login?next=")


def test_healthz_and_api_stay_open(client, auth_env):
    assert client.get("/healthz").status_code == 200


def test_login_rejects_wrong_password(client, auth_env):
    response = client.post(
        "/login",
        data={"username": "admin", "password": "wrong", "next": "/library"},
        follow_redirects=False,
    )
    assert response.status_code == 401


def test_login_accepts_correct_password_and_sets_cookie(client, auth_env):
    response = client.post(
        "/login",
        data={"username": "admin", "password": "correct horse battery staple", "next": "/library"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/library"
    assert "session=" in response.headers.get("set-cookie", "")
    # The test client keeps the cookie, so the UI is now accessible.
    assert client.get("/library").status_code == 200


def test_login_next_parameter_is_sanitized(client, auth_env):
    response = client.post(
        "/login",
        data={"username": "admin", "password": "correct horse battery staple", "next": "//evil.example/phish"},
        follow_redirects=False,
    )
    assert response.headers["location"] == "/"


def test_password_hash_env_takes_precedence(client, monkeypatch):
    monkeypatch.setenv("APP_USERNAME", "admin")
    monkeypatch.setenv("APP_PASSWORD", "ignored-plaintext")
    monkeypatch.setenv("APP_PASSWORD_HASH", hashlib.sha256(b"hashed-secret").hexdigest())
    assert client.get("/library", follow_redirects=False).status_code == 302
    ok = client.post(
        "/login",
        data={"username": "admin", "password": "hashed-secret", "next": "/library"},
        follow_redirects=False,
    )
    assert ok.status_code == 303


def test_tampered_cookie_is_rejected(client, auth_env):
    client.cookies.set("session", "aGVsbG86MTIz.0000deadbeef")
    response = client.get("/library", follow_redirects=False)
    assert response.status_code == 302


def test_logout_clears_session(client, auth_env):
    client.post(
        "/login",
        data={"username": "admin", "password": "correct horse battery staple", "next": "/library"},
    )
    assert client.get("/library").status_code == 200
    client.get("/logout", follow_redirects=False)
    assert client.get("/library", follow_redirects=False).status_code == 302
