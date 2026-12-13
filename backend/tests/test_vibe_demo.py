"""End-to-end demo on a Lovable-style app (examples/vibe-notes-supabase, four planted holes).

Through the real API, worker and Postgres: connect the repository, approve the sandbox scope,
run the assessment (no model may be called: the app has no server routes, so the static Supabase
checks run). Then draft each fix, prove it on a throwaway database made on the test Postgres
(our own sample's SQL only), and render the pull request Ari would open. GitHub is not called.

Set ``VIBE_DEMO_REPORT=<path>`` to also write the two-minute report.
"""

from __future__ import annotations

import os
import shutil
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import conftest
import sqlalchemy as sa
from conftest import _admin_engine
from helpers import add_member

from backend import llm, worker

SAMPLE = Path(__file__).resolve().parents[2] / "examples" / "vibe-notes-supabase"
HEAD = "d" * 40


def _throwaway_db() -> tuple[str, str]:
    name = f"vibe_{uuid.uuid4().hex[:12]}"
    with _admin_engine().connect() as c:
        c.execute(sa.text(f'CREATE DATABASE "{name}"'))
    url = sa.engine.make_url(conftest._ADMIN_URL).set(drivername="postgresql", database=name)
    return name, url.render_as_string(hide_password=False)


def _drop(name: str) -> None:
    with _admin_engine().connect() as c:
        c.execute(sa.text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


def test_a_lovable_style_app_from_connect_to_proven_fix_pr(
    client_factory, settings_override, monkeypatch, tmp_path
):
    from security_agents.checks.supabase_fix import (
        draft_policy_fix,
        draft_rls_fix,
        prove_policy_fix,
        prove_rls_fix,
    )
    from security_agents.checks.supabase_pr import render_fix_pr
    from security_agents.checks.supabase_static import scan

    app = tmp_path / "app"
    shutil.copytree(SAMPLE, app, ignore=shutil.ignore_patterns("DEMO_REPORT.md"))
    monkeypatch.setenv("SECURITY_AGENTS_TARGET_DIR", str(app))
    monkeypatch.setenv("SECURITY_AGENTS_WORKDIR", str(tmp_path / "w"))
    settings_override(
        orchestrator_factory="security_agents.api:build_orchestrator", security_sandbox="local-dev"
    )

    def no_model() -> None:
        raise AssertionError("no model may be called for a static-only assessment")

    llm.TRANSPORT_OVERRIDE = no_model
    started = datetime.now(UTC)

    # 1. Connect: project, repository, sandbox scope approved by a second owner.
    alice, bob = client_factory("alice"), client_factory("bob")
    add_member(alice.me["memberships"][0]["organization"]["id"], bob.me["user"]["id"])
    pid = alice.post("/api/v1/projects", json={"name": "vibe-notes"}).json()["id"]
    rid = alice.post(
        f"/api/v1/projects/{pid}/repositories", json={"full_name": "demo/vibe-notes"}
    ).json()["id"]
    sid = alice.post(
        f"/api/v1/projects/{pid}/scopes",
        json={
            "name": "sandbox",
            "expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
            "targets": [
                {"kind": "sandbox_build", "repo_id": rid, "build_recipe_ref": "build_recipe.json"}
            ],
            "allowed_check_categories": ["access_control.authentication"],
        },
    ).json()["id"]
    assert bob.post(f"/api/v1/scopes/{sid}/approve").status_code == 200

    # 2. Scan.
    asm = alice.post(
        f"/api/v1/projects/{pid}/assessments",
        json={"scope_id": sid, "repo_id": rid, "commit_sha": HEAD},
    ).json()["assessment"]["id"]
    worker.drain(kinds=["run_assessment"])
    detail = alice.get(f"/api/v1/assessments/{asm}").json()
    assert detail["assessment"]["state"] == "COMPLETED", detail["assessment"]
    findings = [
        alice.get(f"/api/v1/findings/{f['id']}").json()["finding"] for f in detail["findings"]
    ]
    titles = sorted(f["title"] for f in findings)
    assert titles == [
        "A policy lets any user change rows in public.profiles",
        "Row-level security is off for public.notes",
        "Storage bucket 'invoices' looks public",
        "The Supabase service-role key is exposed to the browser as VITE_SUPABASE_SERVICE_ROLE_KEY",
    ], titles
    assert all(f["status"] == "hypothesis" for f in findings)  # flagged, never "confirmed"

    # 3. Draft and prove each database fix on a throwaway copy.
    fixes = []
    for kind, table, draft, prove in (
        ("rls", "public.notes", draft_rls_fix, prove_rls_fix),
        ("policy", "public.profiles", draft_policy_fix, prove_policy_fix),
    ):
        fix = draft(app, table)
        assert not hasattr(fix, "reason"), fix
        name, dsn = _throwaway_db()
        try:
            proof = prove(dsn, app, fix)
        finally:
            _drop(name)
        assert proof.proven, (kind, proof.problems)
        fixes.append((fix, proof))

    # 4. The pull request Ari would open, and the re-check once it is merged.
    pr = render_fix_pr(fixes, head_sha=HEAD)
    assert pr is not None and len(pr.files) == 2
    assert len({path.split("/")[-1][:14] for path in pr.files}) == 2  # one timestamp each
    for path, sql in pr.files.items():
        (app / path).write_text(sql, encoding="utf-8")
    left = sorted(e.kind for e in scan(app).exposures)
    assert left == ["public_bucket", "service_role_in_client"]  # needs a person, see report

    out = os.environ.get("VIBE_DEMO_REPORT")
    if out:
        Path(out).write_text(
            _report(findings, fixes, pr, left, datetime.now(UTC) - started), encoding="utf-8"
        )


PLAIN = {
    "public_bucket": "the public invoices bucket",
    "service_role_in_client": "the service-role key in the browser",
}


def _report(findings, fixes, pr, left, took) -> str:
    rows = "\n".join(
        f"| {f['title']} | `{f['evidence'][0]['path']}` line {f['evidence'][0]['span']['start_line']} |"
        for f in sorted(findings, key=lambda f: f["title"])
    )
    proof_rows = "\n".join(
        f"| `public.{fix.table}` | {p.before.get('anon_reads')} → {p.after.get('anon_reads')} "
        f"| {p.before.get('anon_updates')} → {p.after.get('anon_updates')} "
        f"| {p.before.get('alice_updates_bobs_rows')} → {p.after.get('alice_updates_bobs_rows')} "
        f"| {'yes' if p.after.get('alice_updates_own_rows') == 1 else 'no'} |"
        for fix, p in fixes
    )
    files = "\n\n".join(f"`{path}`\n\n```sql\n{sql}```" for path, sql in pr.files.items())
    return f"""# Demo: Ari on a typical AI-built Supabase app

**App:** `examples/vibe-notes-supabase`, a notes app laid out like a Lovable export (Vite + React +
Supabase), with four holes planted on purpose. **Run:** the real Ari API, worker and Postgres,
from connecting the repository to the fix pull request, in {took.total_seconds():.0f} s. No AI model
was called for this app; every result below comes from deterministic checks and executed SQL.
Regenerate with `VIBE_DEMO_REPORT=examples/vibe-notes-supabase/DEMO_REPORT.md uv run pytest
backend/tests/test_vibe_demo.py`.

## 1. What Ari found ({len(findings)} of 4 planted holes)

| Finding | Where |
|---|---|
{rows}

All four are labelled **Suspected**: found by reading the code, not yet tried against a live
database.

## 2. The fix, proven on a throwaway database

Ari applied the app's own migrations to an empty Postgres with Supabase's roles, added two test
users with one row each, and tried the same actions before and after its fix.

| Table | Stranger reads rows | Stranger changes rows | User changes another user's row | Owner can still change their own |
|---|---|---|---|---|
{proof_rows}

Strangers lose access; owners keep theirs. Public profile reads, which the app asked for, still
work.

## 3. The pull request Ari would open

**{pr.title}** (branch `{pr.branch}`)

{files}

The pull request was **rendered, not opened**: the demo has no GitHub repository, and opening a
real one needs the Ari GitHub App installed on it. Wiring these fixes into Ari's GitHub delivery
is the next step.

## 4. After the merge

A re-check of the app with both migrations applied finds no open table or open policy. Left for
a person, with the reason:

- **Service-role key in the browser** (`src/lib/admin.ts`): rotate the key in Supabase now and
  move the admin query to an Edge Function. No migration can fix a leaked key.
- **Public `invoices` bucket**: make it private and serve files through signed URLs. Ari does not
  change this itself, because it breaks any public file link the app already shares.

Still open after the fix: {", ".join(PLAIN[k] for k in left)}.
"""
