"""Sign-in, persistence and sign-out, against the real API and PostgreSQL."""

from __future__ import annotations

import sqlalchemy as sa

from backend.api.deps import SESSION_COOKIE
from backend.db import sessions, transaction
from backend.settings import get_settings


def _expire_all(user_id: str) -> None:
    with transaction() as conn:
        conn.execute(
            sa.update(sessions)
            .where(sessions.c.user_id == user_id)
            .values(expires_at=sa.func.now() - sa.text("interval '1 minute'"))
        )


def test_session_cookie_is_http_only_lax_and_lasts_the_configured_ttl(client_factory) -> None:
    c = client_factory()
    r = c.post("/api/v1/auth/dev/login", json={"github_login": "carol"})
    cookie = r.headers["set-cookie"].lower()
    assert f"{SESSION_COOKIE}=" in cookie and "httponly" in cookie and "samesite=lax" in cookie
    assert f"max-age={get_settings().session_ttl_s}" in cookie


def test_session_persists_across_requests_and_clients_sharing_the_cookie(client_factory) -> None:
    alice = client_factory("alice")
    assert alice.get("/api/v1/me").json()["user"]["github_login"] == "alice"
    other = client_factory()
    other.cookies.set(SESSION_COOKIE, alice.cookies[SESSION_COOKIE])
    assert other.get("/api/v1/me").json()["user"]["github_login"] == "alice"


def test_sign_out_kills_the_session_on_the_server_not_just_the_cookie(client_factory) -> None:
    alice = client_factory("alice")
    token = alice.cookies[SESSION_COOKIE]
    r = alice.post("/api/v1/auth/logout")
    assert r.status_code == 204
    assert (
        f'{SESSION_COOKIE}=""' in r.headers["set-cookie"]
        or "max-age=0" in r.headers["set-cookie"].lower()
    )
    replay = client_factory()
    replay.cookies.set(SESSION_COOKIE, token)  # a copied cookie must not outlive sign-out
    assert replay.get("/api/v1/me").status_code == 401
    assert replay.get("/api/v1/projects").status_code == 401


def test_sign_out_of_a_live_session_still_needs_the_csrf_token(client_factory) -> None:
    alice = client_factory("alice")
    del alice.headers["X-CSRF-Token"]
    assert alice.post("/api/v1/auth/logout").status_code == 403
    assert alice.get("/api/v1/me").status_code == 200  # a forged sign-out changes nothing


def test_an_expired_session_is_signed_out_everywhere(client_factory) -> None:
    alice = client_factory("alice")
    _expire_all(alice.me["user"]["id"])
    assert alice.get("/api/v1/me").status_code == 401
    assert alice.post("/api/v1/projects", json={"name": "after expiry"}).status_code == 401


def test_signing_out_after_the_session_expired_clears_the_cookie(client_factory) -> None:
    """Regression: logout answered 401 for an expired session and left the cookie behind,
    so the browser could never finish signing out."""
    alice = client_factory("alice")
    _expire_all(alice.me["user"]["id"])
    r = alice.post("/api/v1/auth/logout")
    assert r.status_code == 204
    assert SESSION_COOKIE not in alice.cookies


def test_signing_out_with_no_cookie_at_all_is_a_no_op(client_factory) -> None:
    assert client_factory().post("/api/v1/auth/logout").status_code == 204


def test_signing_in_as_someone_else_replaces_the_session(client_factory) -> None:
    c = client_factory("alice")
    first = c.cookies[SESSION_COOKIE]
    r = c.post("/api/v1/auth/dev/login", json={"github_login": "bob"})
    assert r.status_code == 200
    assert c.get("/api/v1/me").json()["user"]["github_login"] == "bob"
    assert c.cookies[SESSION_COOKIE] != first


def test_signing_out_with_an_unknown_cookie_clears_it_and_touches_no_session(
    client_factory,
) -> None:
    alice = client_factory("alice")
    stranger = client_factory()
    stranger.cookies.set(SESSION_COOKIE, "not-a-real-session-token")
    r = stranger.post("/api/v1/auth/logout")
    assert r.status_code == 204
    cookie = r.headers["set-cookie"].lower()
    assert f"{SESSION_COOKIE}=" in cookie and "max-age=0" in cookie and "httponly" in cookie
    assert alice.get("/api/v1/me").status_code == 200  # nobody else was signed out


def test_signing_out_with_an_expired_cookie_returns_the_clearing_cookie(client_factory) -> None:
    alice = client_factory("alice")
    _expire_all(alice.me["user"]["id"])
    r = alice.post("/api/v1/auth/logout")
    assert r.status_code == 204
    assert "max-age=0" in r.headers["set-cookie"].lower()


def test_signing_out_after_the_session_was_revoked_mid_way(client_factory) -> None:
    """The page still holds the CSRF token of a session the server already deleted (another
    tab signed out, or an admin revoked it): sign-out succeeds and clears the cookie."""
    alice = client_factory("alice")
    with transaction() as conn:
        conn.execute(sa.delete(sessions).where(sessions.c.user_id == alice.me["user"]["id"]))
    r = alice.post("/api/v1/auth/logout")  # stale X-CSRF-Token still attached
    assert r.status_code == 204 and SESSION_COOKIE not in alice.cookies


def test_two_tabs_signing_out_at_once_both_succeed(client_factory) -> None:
    """Regression: logout read the session twice, so a concurrent sign-out that deleted it
    between the two reads turned the second tab's sign-out into a 401."""
    import threading

    for _ in range(5):
        alice = client_factory("alice")
        token, csrf = alice.cookies[SESSION_COOKIE], alice.headers["X-CSRF-Token"]
        tabs = [client_factory() for _ in range(4)]
        for tab in tabs:
            tab.cookies.set(SESSION_COOKIE, token)
            tab.headers["X-CSRF-Token"] = csrf
        start, codes = threading.Barrier(len(tabs)), []

        def sign_out(tab, start=start, codes=codes):
            start.wait()
            codes.append(tab.post("/api/v1/auth/logout").status_code)

        threads = [threading.Thread(target=sign_out, args=(tab,)) for tab in tabs]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        assert codes == [204] * len(tabs), codes
        assert alice.get("/api/v1/me").status_code == 401
