"""Every API route, called by an outsider who knows every tenant-A id, fails closed.

test_tenant_isolation_adversarial lists routes by hand, so a route added later can miss
it. This sweep walks the routers themselves: each route that takes a path id is called
as Eve (a different org) with Alice's real ids, for every method it serves. A 2xx, or
any response that echoes a tenant-A id, fails the test. A new path parameter fails it
too, until it is mapped to a real id here.
"""

from __future__ import annotations

import re

import pytest
from test_tenant_isolation_adversarial import two_tenants  # noqa: F401  (fixture)

from backend.api import (
    execution,
    fixes,
    github_repos,
    intelligence,
    live_check,
    routes,
)
from backend.artifacts import ArtifactStore
from backend.db import transaction
from shared.evidence import ArtifactKind

ROUTERS = (routes, github_repos, intelligence, execution, live_check, fixes)
# Ids that only need to look real: an outsider must be refused before any lookup.
FAKE = {"approval_id": "apr_01AAAAAAAAAAAAAAAAAAAAAAAA", "expectation_id": "exp_x"}


def _routes() -> list[tuple[str, str]]:
    found = []
    for mod in ROUTERS:
        for route in mod.router.routes:
            if "{" not in route.path:
                continue
            for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
                found.append((method, route.path))
    return found


def _ids(t: dict) -> dict[str, str]:
    with transaction() as conn:
        ref = ArtifactStore().put_text(
            conn, "tenant-a secret", kind=ArtifactKind.diff, project_id=t["project"]
        )
    return {
        "project_id": t["project"],
        "repo_id": t["repo"],
        "scope_id": t["scope"],
        "assessment_id": t["asm"],
        "finding_id": t["fnd"],
        "snapshot_id": t["snp"],
        "job_id": t["job"],
        "artifact_id": ref.id,
        **FAKE,
    }


def test_sweep_covers_the_routers() -> None:
    assert len(_routes()) > 50  # the sweep sees the real route table, not an empty one


@pytest.mark.parametrize(("method", "path"), _routes())
def test_outsider_is_refused_on_every_route(two_tenants, method: str, path: str) -> None:  # noqa: F811
    ids = _ids(two_tenants)
    params = re.findall(r"\{(\w+)\}", path)
    unmapped = [p for p in params if p not in ids]
    assert not unmapped, f"map {unmapped} to a real tenant-A id in this test"
    url = "/api/v1" + path.format(**{p: ids[p] for p in params})
    eve = two_tenants["eve"]
    kwargs = {} if method in ("GET", "DELETE") else {"json": {}}
    r = eve.request(method, url, **kwargs)
    assert r.status_code not in range(200, 300), f"{method} {url} -> {r.status_code} {r.text[:300]}"
    # 422 can only mean the body failed validation before the handler ran; nothing leaks.
    assert r.status_code in (403, 404, 405, 409, 422), f"{method} {url} -> {r.status_code}"
    leaked = [v for k, v in ids.items() if k not in FAKE and v in r.text and v not in url]
    assert not leaked, f"{method} {url} leaked {leaked}"


def test_the_same_urls_answer_the_owner(two_tenants) -> None:  # noqa: F811
    """Control: the sweep's 404s come from authorization, not from malformed URLs."""
    ids, alice = _ids(two_tenants), two_tenants["alice"]
    answered = []
    for method, path in _routes():
        params = re.findall(r"\{(\w+)\}", path)
        if method != "GET" or any(p in FAKE for p in params):
            continue
        try:
            code = alice.get("/api/v1" + path.format(**{p: ids[p] for p in params})).status_code
        except Exception:  # the fixture's snapshot has no index payload behind it
            code = 500
        answered.append((path, code))
    ok = [p for p, code in answered if code == 200]
    assert len(ok) >= 0.7 * len(answered), [a for a in answered if a[1] != 200]
