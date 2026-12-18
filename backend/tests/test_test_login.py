"""Test-only sign-in: off by default, token-gated, one fixed identity, listed repos only."""

from __future__ import annotations

import hashlib

import pytest
import sqlalchemy as sa

from backend import test_login
from backend.api import github_repos
from backend.api.deps import ApiError
from backend.db import audit_events, github_repo_access, transaction, users
from backend.settings import Settings, get_settings

TOKEN = "t" * 40
DIGEST = hashlib.sha256(TOKEN.encode()).hexdigest()
REPO = "adamissac/ari-test-vibe-notes"


class FakeApp:
    def repo_installation_id(self, full_name):
        return 77 if full_name == REPO else None

    def installation_repositories(self, installation_id):
        assert installation_id == 77
        return [
            {"full_name": REPO, "installation_id": 77, "default_branch": "main", "private": True},
            {
                "full_name": "adamissac/ari",
                "installation_id": 77,
                "default_branch": "main",
                "private": True,
            },
        ]


@pytest.fixture
def on(settings_override, monkeypatch):
    settings_override(test_login_token_sha256=DIGEST, test_login_repos=REPO)
    monkeypatch.setattr("backend.test_login.GitHubApp", FakeApp)
    from backend.api.deps import limiter

    limiter._hits.clear()


def _login(client, token=TOKEN):
    return client.post("/api/v1/auth/test/login", headers={"X-Ari-Test-Token": token})


def test_off_by_default_answers_404(client_factory) -> None:
    assert not test_login.enabled()
    r = _login(client_factory())
    assert r.status_code == 404


def test_wrong_short_or_missing_token_is_refused(client_factory, on) -> None:
    c = client_factory()
    assert _login(c, "x" * 40).status_code == 403
    assert _login(c, "").status_code == 403
    assert c.post("/api/v1/auth/test/login").status_code == 403
    assert c.get("/api/v1/me").status_code == 401


def test_short_token_refused_even_when_digest_matches(settings_override) -> None:
    short = "abc"
    settings_override(test_login_token_sha256=hashlib.sha256(short.encode()).hexdigest())
    assert not test_login.token_ok(short)


def test_malformed_digest_keeps_it_off(settings_override) -> None:
    settings_override(test_login_token_sha256="not-a-digest")
    assert not test_login.enabled()


def test_signs_in_as_fixed_identity_with_only_listed_repos(client_factory, on) -> None:
    c = client_factory()
    r = _login(c)
    assert r.status_code == 200, r.text
    assert r.json()["user"]["github_login"] == "ari_test_user"
    c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    assert c.get("/api/v1/me").status_code == 200
    with transaction() as conn:
        u = conn.execute(sa.select(users).where(users.c.github_login == "ari_test_user")).one()
        assert u.github_id is None
        names = (
            conn.execute(
                sa.select(github_repo_access.c.full_name).where(
                    github_repo_access.c.user_id == u.id
                )
            )
            .scalars()
            .all()
        )
        assert names == [REPO]  # adamissac/ari is on the installation but not listed
        docs = (
            conn.execute(
                sa.select(audit_events.c.doc).where(audit_events.c.org_id == u.personal_org_id)
            )
            .scalars()
            .all()
        )
        assert any(
            d.get("action") == "auth.login" and d.get("details") == {"method": "test"} for d in docs
        ), docs
    again = client_factory()
    assert _login(again).json()["user"]["id"] == r.json()["user"]["id"]


def test_rate_limited(client_factory, on) -> None:
    c = client_factory()
    codes = [_login(c, "y" * 40).status_code for _ in range(12)]
    assert codes[:10] == [403] * 10 and 429 in codes[10:]


def _prod(monkeypatch, **extra):
    s = Settings(
        app_env="production", test_login_token_sha256=DIGEST, test_login_repos=REPO, **extra
    )
    monkeypatch.setattr("backend.test_login.get_settings", lambda: s)
    monkeypatch.setattr("backend.api.github_repos.get_settings", lambda: s)


def test_live_access_check_lets_test_user_reach_only_listed_repo(monkeypatch) -> None:
    _prod(monkeypatch)
    github_repos.verify_user_access(REPO, 77, "ari_test_user", None)
    with pytest.raises(ApiError):
        github_repos.verify_user_access("adamissac/ari", 77, "ari_test_user", None)
    # A real account can never borrow the exception: it has a GitHub id.
    monkeypatch.setattr(
        "backend.api.github_repos.GitHubApp",
        type("A", (), {"collaborator_permission": lambda *a, **k: "none"}),
    )
    with pytest.raises(ApiError):
        github_repos.verify_user_access(REPO, 77, "ari_test_user", 5)
    with pytest.raises(ApiError):
        github_repos.verify_user_access(REPO, 77, "someone", None)


def test_live_access_exception_disappears_when_turned_off(monkeypatch) -> None:
    s = Settings(app_env="production", test_login_repos=REPO)
    monkeypatch.setattr("backend.test_login.get_settings", lambda: s)
    monkeypatch.setattr("backend.api.github_repos.get_settings", lambda: s)
    with pytest.raises(ApiError):
        github_repos.verify_user_access(REPO, 77, "ari_test_user", None)


def test_github_never_issues_the_test_login() -> None:
    # GitHub usernames are alphanumerics and single hyphens only.
    assert "_" in test_login.TEST_LOGIN


def teardown_module() -> None:
    get_settings.cache_clear()
