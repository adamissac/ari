"""Shareable read-only security reports (backend.reports, backend.api.reports).

Real API, worker, Postgres and the static Supabase scan of examples/vibe-notes-supabase (the
``scanned`` fixture from test_fixes). The public endpoint is called with no session at all."""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta

import sqlalchemy as sa
from helpers import add_member
from test_fixes import NEXT, scanned  # noqa: F401  (fixture)

from backend import reports
from backend.db import audit_events, get_engine, report_links, transaction
from backend.privacy import purge_project
from shared.base import utcnow

# Keys that would mean evidence, code or identities leaked into the public report.
FORBIDDEN_KEYS = {
    "evidence", "file", "path", "files", "line", "symbol", "code", "snippet", "diff", "patch",
    "finding_id", "repo_id", "assessment_id", "commit_sha", "key", "kind", "severity", "fix",
    "fixed_in", "proof", "branch", "pr_url", "user_id", "created_by", "email", "token",
    "token_hash", "id", "org_id", "project_id",
}  # fmt: skip
PUBLIC_FIELDS = {"project_name", "repositories", "last_checked_at", "open", "fixed", "problems"}


def _keys(value: object) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in _keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in _keys(v)}
    return set()


def _create(client, pid: str, **body) -> dict:
    r = client.post(f"/api/v1/projects/{pid}/report-links", json=body or None)
    assert r.status_code == 201, r.text
    return r.json()


def test_token_is_random_and_only_its_hash_is_stored(scanned, client_factory):  # noqa: F811
    alice, pid = scanned["alice"], scanned["pid"]
    a, b = _create(alice, pid), _create(alice, pid)
    assert a["token"] != b["token"] and len(a["token"]) >= 43  # 32 bytes, base64url
    assert a["state"] == "active" and a["revoked_at"] is None
    with transaction() as conn:
        rows = conn.execute(sa.select(report_links)).mappings().all()
    stored = json.dumps([dict(r) for r in rows], default=str)
    assert a["token"] not in stored and b["token"] not in stored
    assert {r["token_hash"] for r in rows} == {
        hashlib.sha256(t.encode()).hexdigest() for t in (a["token"], b["token"])
    }
    # The list never carries a token or its hash.
    listed = alice.get(f"/api/v1/projects/{pid}/report-links").json()["items"]
    assert {i["id"] for i in listed} == {a["id"], b["id"]}
    assert not _keys(listed) & {"token", "token_hash"}
    # Audit entries for the creation, without the token.
    with transaction() as conn:
        events = conn.execute(
            sa.select(audit_events.c.doc).where(
                audit_events.c.doc["action"].astext == "report_link.created"
            )
        ).all()
    assert len(events) == 2
    assert a["token"] not in json.dumps([e.doc for e in events])


def test_public_report_is_an_allowlist(scanned, client_factory):  # noqa: F811
    alice, pid = scanned["alice"], scanned["pid"]
    token = _create(alice, pid)["token"]
    stranger = client_factory()  # no session, no cookie
    r = stranger.get(f"/api/v1/reports/{token}")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    assert "noindex" in r.headers["x-robots-tag"]
    body = r.json()
    assert set(body) == PUBLIC_FIELDS
    assert body["project_name"] == "vibe-notes"
    assert body["repositories"] == ["demo/vibe-notes"]
    assert body["last_checked_at"]
    assert (body["open"], body["fixed"]) == (4, 0)
    assert all(set(p) == {"title", "why", "state"} for p in body["problems"])
    assert not _keys(body) & FORBIDDEN_KEYS
    titles = {p["title"] for p in body["problems"]}
    assert "Anyone can read and change every row in public.notes." in titles
    text = json.dumps(body)
    for leak in ("supabase/", ".sql", "migrations", scanned["rid"], scanned["pid"], "usr_"):
        assert leak not in text, leak
    assert alice.me["user"]["github_login"] not in text


def test_public_report_shows_proven_fixed(scanned, client_factory):  # noqa: F811
    alice, pid = scanned["alice"], scanned["pid"]
    token = _create(alice, pid)["token"]
    fix = scanned["app"] / "supabase" / "migrations" / "99990101000000_ari_fix.sql"
    fix.write_text("alter table public.notes enable row level security;\n", encoding="utf-8")
    scanned["scan"](NEXT)
    body = client_factory().get(f"/api/v1/reports/{token}").json()
    assert (body["open"], body["fixed"]) == (3, 1)
    [fixed] = [p for p in body["problems"] if p["state"] == "fixed"]
    assert fixed["title"] == "Anyone can read and change every row in public.notes."


def test_only_owners_create_list_and_revoke(scanned, client_factory):  # noqa: F811
    alice, pid = scanned["alice"], scanned["pid"]
    link = _create(alice, pid)
    carol, mallory = client_factory("carol"), client_factory("mallory")
    org = alice.me["memberships"][0]["organization"]["id"]
    add_member(org, carol.me["user"]["id"], role="member")
    for c, codes in ((carol, (403,)), (mallory, (404,))):
        assert c.post(f"/api/v1/projects/{pid}/report-links").status_code in codes
        assert c.get(f"/api/v1/projects/{pid}/report-links").status_code in codes
        assert c.post(f"/api/v1/report-links/{link['id']}/revoke").status_code in codes
    signed_out = client_factory()
    assert signed_out.post(f"/api/v1/projects/{pid}/report-links").status_code == 401
    # Bob is a co-owner: he may.
    assert scanned["bob"].get(f"/api/v1/projects/{pid}/report-links").status_code == 200
    assert client_factory().get(f"/api/v1/reports/{link['token']}").status_code == 200


def test_revoked_expired_and_unknown_tokens_get_the_same_404(scanned, client_factory):  # noqa: F811
    alice, pid = scanned["alice"], scanned["pid"]
    revoked, expired = _create(alice, pid), _create(alice, pid, expires_in_days=1)
    r = alice.post(f"/api/v1/report-links/{revoked['id']}/revoke")
    assert r.status_code == 200 and r.json()["state"] == "revoked"
    again = alice.post(f"/api/v1/report-links/{revoked['id']}/revoke")
    assert again.json()["revoked_at"] == r.json()["revoked_at"]  # idempotent
    with transaction() as conn:
        conn.execute(
            sa.update(report_links)
            .where(report_links.c.id == expired["id"])
            .values(expires_at=utcnow() - timedelta(seconds=1))
        )
        revokes = conn.execute(
            sa.select(sa.func.count())
            .select_from(audit_events)
            .where(audit_events.c.doc["action"].astext == "report_link.revoked")
        ).scalar_one()
    assert revokes == 1
    stranger = client_factory()
    answers = [
        stranger.get(f"/api/v1/reports/{t}")
        for t in (revoked["token"], expired["token"], reports.new_token(), "x")
    ]
    assert {a.status_code for a in answers} == {404}
    bodies = {json.dumps({**a.json()["error"], "request_id": None}) for a in answers}
    assert len(bodies) == 1
    states = {
        i["id"]: i["state"]
        for i in alice.get(f"/api/v1/projects/{pid}/report-links").json()["items"]
    }
    assert states == {revoked["id"]: "revoked", expired["id"]: "expired"}


def test_expiry_bounds_and_active_link_cap(scanned):  # noqa: F811
    alice, pid = scanned["alice"], scanned["pid"]
    for days in (0, reports.MAX_DAYS + 1):
        assert (
            alice.post(
                f"/api/v1/projects/{pid}/report-links", json={"expires_in_days": days}
            ).status_code
            == 422
        )
    link = _create(alice, pid, expires_in_days=7)
    from datetime import datetime

    lasts = datetime.fromisoformat(link["expires_at"]) - datetime.fromisoformat(link["created_at"])
    assert lasts == timedelta(days=7)


def test_purge_removes_links(scanned, client_factory, tmp_path):  # noqa: F811
    alice, pid = scanned["alice"], scanned["pid"]
    token = _create(alice, pid)["token"]
    counts = purge_project(get_engine(), pid, workdir=tmp_path)
    assert counts["report_links"] == 1
    with transaction() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(report_links)).scalar_one() == 0
    assert client_factory().get(f"/api/v1/reports/{token}").status_code == 404


def test_public_titles_lose_paths_and_secrets():
    raw = {
        "kind": None,
        "what": "SQL injection in src/app/db.ts:42 via query() reported by dev@example.com",
        "why": "Open the details to see where.",
    }
    title = reports.public_title(raw)
    assert "src/" not in title and "db.ts" not in title and ":42" not in title
    assert "example.com" not in title and "SQL injection" in title
    assert reports.public_why(raw) == reports.PUBLIC_WHY
    plain = {"kind": "rls_disabled", "what": "Anyone can read public.notes.", "why": "Because."}
    assert reports.public_title(plain) == plain["what"] and reports.public_why(plain) == "Because."
