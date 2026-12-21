"""Cross-tenant mutations, each proven three ways.

For every representative write (project and repository edits, setup, starting and
cancelling a check, accepting risk, approving and revoking a scope, disconnecting, and
Fix it) the outsider sends a payload that is *valid* for that route, with her own CSRF
token and tenant A's real ids. The test then requires:

1. the refusal is the authorization one (404 NOT_FOUND, never 422/405, which only show
   the body or method was rejected before any authorization ran);
2. nothing in tenant A changed: its rows, audit chain, fix requests and queued jobs are
   byte-identical before and after;
3. the owner (or a co-owner, where the route requires a second person) sends the same
   request and it succeeds, so the payload and URL really reach the handler.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from helpers import HEAD
from test_fixes import scanned  # noqa: F401  (fixture)
from test_tenant_isolation_adversarial import two_tenants  # noqa: F401  (fixture)

from backend.db import (
    assessments,
    audit_events,
    authorized_scopes,
    findings,
    fix_requests,
    jobs,
    projects,
    repositories,
    transaction,
)


def _world(project_id: str) -> str:
    """Everything tenant A owns that a write could touch, as one comparable string."""
    with transaction() as conn:

        def rows(table: sa.Table, column: Any) -> list[dict[str, Any]]:
            return [
                dict(r)
                for r in conn.execute(
                    sa.select(table).where(column == project_id).order_by(table.c.id)
                ).mappings()
            ]

        state = {
            "project": rows(projects, projects.c.id),
            "repositories": rows(repositories, repositories.c.project_id),
            "scopes": rows(authorized_scopes, authorized_scopes.c.project_id),
            "assessments": rows(assessments, assessments.c.project_id),
            "findings": rows(findings, findings.c.project_id),
            "fix_requests": rows(fix_requests, fix_requests.c.project_id),
            "audit": rows(audit_events, audit_events.c.project_id),
            "jobs": [
                dict(r)
                for r in conn.execute(
                    sa.select(jobs.c.id, jobs.c.kind, jobs.c.status, jobs.c.payload).order_by(
                        jobs.c.id
                    )
                ).mappings()
                if project_id in json.dumps(r["payload"], default=str)
                or any(
                    v in json.dumps(r["payload"], default=str) for v in _ids_of(conn, project_id)
                )
            ],
        }
    return json.dumps(state, default=str, sort_keys=True)


def _ids_of(conn: Any, project_id: str) -> list[str]:
    ids = [project_id]
    for table in (repositories, assessments, findings, authorized_scopes):
        ids += list(
            conn.execute(sa.select(table.c.id).where(table.c.project_id == project_id)).scalars()
        )
    return ids


def _refused_without_side_effects(t: dict, method: str, url: str, body: Any = None) -> None:
    before = _world(t["project"])
    r = t["eve"].request(method, url, **({} if body is None else {"json": body}))
    assert r.status_code == 404, f"{method} {url} -> {r.status_code} {r.text[:200]}"
    assert r.json()["error"]["code"] == "NOT_FOUND", r.text
    assert _world(t["project"]) == before, f"{method} {url} changed tenant A"


def _scope_body(repo_id: str) -> dict[str, Any]:
    return {
        "name": "second sandbox",
        "expires_at": (datetime.now(UTC) + timedelta(days=2)).isoformat(),
        "targets": [
            {
                "kind": "sandbox_build",
                "repo_id": repo_id,
                "build_recipe_ref": "examples/payments-lite/sandbox.yaml",
                "exposed_ports": [8080],
            }
        ],
        "allowed_check_categories": ["authorization.ownership"],
    }


def test_project_and_repository_edits(two_tenants) -> None:  # noqa: F811
    t, alice = two_tenants, two_tenants["alice"]
    pid, rid = t["project"], t["repo"]
    _refused_without_side_effects(t, "PATCH", f"/api/v1/projects/{pid}", {"name": "hijack"})
    r = alice.patch(f"/api/v1/projects/{pid}", json={"name": "renamed by owner"})
    assert r.status_code == 200 and r.json()["name"] == "renamed by owner"

    body = {"automatic_assessments": False}
    _refused_without_side_effects(t, "PATCH", f"/api/v1/repositories/{rid}", body)
    r = alice.patch(f"/api/v1/repositories/{rid}", json=body)
    assert r.status_code == 200 and r.json()["automatic_assessments"] is False


def test_repository_setup(two_tenants) -> None:  # noqa: F811
    t, alice = two_tenants, two_tenants["alice"]
    url = f"/api/v1/repositories/{t['repo']}/setup"
    current = alice.get(url)
    assert current.status_code == 200, current.text
    body = {"answers": current.json()["answers"], "complete": True}
    _refused_without_side_effects(t, "PATCH", url, body)
    r = alice.patch(url, json=body)
    assert r.status_code == 200, r.text


def test_starting_and_cancelling_a_check(two_tenants) -> None:  # noqa: F811
    t, alice = two_tenants, two_tenants["alice"]
    pid = t["project"]
    body = {"scope_id": t["scope"], "repo_id": t["repo"], "commit_sha": HEAD}
    _refused_without_side_effects(t, "POST", f"/api/v1/projects/{pid}/assessments", body)
    started = alice.post(f"/api/v1/projects/{pid}/assessments", json=body)
    assert started.status_code in (200, 201, 202), started.text
    asm = started.json()["assessment"]["id"]

    _refused_without_side_effects(t, "POST", f"/api/v1/assessments/{asm}/cancel")
    r = alice.post(f"/api/v1/assessments/{asm}/cancel")
    assert r.status_code == 200 and r.json()["cancel_requested"] is True, r.text


def test_accepting_risk_on_a_finding(two_tenants) -> None:  # noqa: F811
    t, alice = two_tenants, two_tenants["alice"]
    url = f"/api/v1/findings/{t['fnd']}/accept-risk"
    body = {"reason": "compensating control in place"}
    _refused_without_side_effects(t, "POST", url, body)
    r = alice.post(url, json=body)
    assert r.status_code == 200, r.text
    assert alice.get(f"/api/v1/findings/{t['fnd']}").json()["finding"]["status"] == "accepted_risk"


def test_requesting_approving_and_revoking_a_scope(two_tenants) -> None:  # noqa: F811
    t, alice, bob = two_tenants, two_tenants["alice"], two_tenants["bob"]
    pid = t["project"]
    _refused_without_side_effects(
        t, "POST", f"/api/v1/projects/{pid}/scopes", _scope_body(t["repo"])
    )
    created = alice.post(f"/api/v1/projects/{pid}/scopes", json=_scope_body(t["repo"]))
    assert created.status_code == 201, created.text
    pending = created.json()["id"]

    _refused_without_side_effects(t, "POST", f"/api/v1/scopes/{pending}/approve")
    assert bob.post(f"/api/v1/scopes/{pending}/approve").status_code == 200  # second owner

    _refused_without_side_effects(t, "POST", f"/api/v1/scopes/{pending}/revoke")
    r = alice.post(f"/api/v1/scopes/{pending}/revoke")
    assert r.status_code == 200 and r.json()["status"] == "revoked", r.text


def test_disconnecting_a_repository(two_tenants) -> None:  # noqa: F811
    t, alice = two_tenants, two_tenants["alice"]
    url = f"/api/v1/repositories/{t['repo']}/disconnect"
    _refused_without_side_effects(t, "POST", url)
    r = alice.post(url)
    assert r.status_code == 200, r.text
    assert alice.get(f"/api/v1/repositories/{t['repo']}").json()["disconnected_at"] is not None


def test_csrf_is_checked_before_anything_else(two_tenants) -> None:  # noqa: F811
    """An outsider without a CSRF token is refused at the session layer (403), and tenant A
    is untouched; with the owner's session but no token, the owner is refused too."""
    t = two_tenants
    url = f"/api/v1/projects/{t['project']}"
    for who in ("eve", "alice"):
        client = t[who]
        token = client.headers.pop("X-CSRF-Token")
        try:
            before = _world(t["project"])
            r = client.patch(url, json={"name": "no token"})
            assert r.status_code == 403 and r.json()["error"]["code"] == "CSRF_FAILED", r.text
            assert _world(t["project"]) == before
        finally:
            client.headers["X-CSRF-Token"] = token


def test_fix_it_on_another_tenants_finding(scanned, client_factory) -> None:  # noqa: F811
    """Fix it: an outsider can neither queue a fix, read the problem, nor drain the owner's
    hourly fix allowance; the owner's own request then queues exactly one fix job."""
    from test_fixes import _problems

    alice, pid = scanned["alice"], scanned["pid"]
    notes = _problems(scanned)["rls_disabled"]
    fnd = notes["finding_id"]
    eve = client_factory("eve-fix")
    t = {"eve": eve, "project": pid}
    for _ in range(31):  # more than the per-project limit of 30 an hour
        _refused_without_side_effects(t, "POST", f"/api/v1/findings/{fnd}/fix")
    assert eve.get(f"/api/v1/findings/{fnd}/problem").status_code == 404
    assert eve.get(f"/api/v1/projects/{pid}/problems").status_code == 404

    r = alice.post(f"/api/v1/findings/{fnd}/fix")
    assert r.status_code == 202 and r.json()["state"] == "queued", r.text
    with transaction() as conn:
        queued = conn.execute(
            sa.select(sa.func.count())
            .select_from(fix_requests)
            .where(fix_requests.c.project_id == pid)
        ).scalar_one()
    assert queued == 1
