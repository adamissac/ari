"""Test-only sign-in, for driving a deployed copy of Ari from a real browser.

Ari's only real sign-in is GitHub OAuth. Automated end-to-end tests of the live site need
a user without a GitHub account, so this module provides one fixed test identity with
these boundaries, all enforced here and in ``verify_user_access``:

* Off unless ``TEST_LOGIN_TOKEN_SHA256`` is set. While off, the endpoint answers 404.
* The caller must present the token itself in ``X-Ari-Test-Token``. The server keeps only
  its SHA-256 digest and compares digests in constant time. Tokens shorter than 32
  characters are refused even if they match.
* It always signs in as ``ari_test_user``. GitHub logins cannot contain underscores, so no
  real GitHub account can ever own or collide with this identity. It has no GitHub id.
* The test user can reach only the repositories in ``TEST_LOGIN_REPOS``, and only where
  the Ari GitHub App is installed on them. The App installation is still checked live.
* Attempts are rate-limited per IP, and every sign-in is audited with method ``test``.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from typing import Any

from backend.github import GitHubApp
from backend.settings import Settings, get_settings

TEST_LOGIN = "ari_test_user"
TEST_DISPLAY_NAME = "Ari test user"
MIN_TOKEN_LEN = 32
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def enabled(settings: Settings | None = None) -> bool:
    s = settings or get_settings()
    return bool(s.test_login_token_sha256 and _HEX64.match(s.test_login_token_sha256.lower()))


def token_ok(token: str, settings: Settings | None = None) -> bool:
    s = settings or get_settings()
    if not enabled(s) or len(token) < MIN_TOKEN_LEN:
        return False
    digest = hashlib.sha256(token.encode()).hexdigest()
    return secrets.compare_digest(digest, (s.test_login_token_sha256 or "").lower())


def allowed_repos(settings: Settings | None = None) -> frozenset[str]:
    s = settings or get_settings()
    return frozenset(
        r.strip().lower() for r in s.test_login_repos.split(",") if r.strip().count("/") == 1
    )


def is_test_identity(login: str | None, github_id: int | None) -> bool:
    return login == TEST_LOGIN and github_id is None and enabled()


def may_access(login: str | None, github_id: int | None, full_name: str) -> bool:
    """True only for the test identity, on a listed repository, while test sign-in is on."""
    return is_test_identity(login, github_id) and full_name.lower() in allowed_repos()


def repositories(app: GitHubApp | None = None) -> list[dict[str, Any]]:
    """The listed repositories the Ari GitHub App is installed on, as repo-access rows."""
    wanted = allowed_repos()
    if not wanted:
        return []
    gh = app or GitHubApp()
    out: list[dict[str, Any]] = []
    seen: set[int] = set()
    for name in sorted(wanted):
        inst = gh.repo_installation_id(name)
        if inst is None or inst in seen:
            continue
        seen.add(inst)
        out.extend(
            r for r in gh.installation_repositories(inst) if r["full_name"].lower() in wanted
        )
    return out
