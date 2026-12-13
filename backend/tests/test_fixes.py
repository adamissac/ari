"""Problems and "Fix it" on the Lovable-style sample (examples/vibe-notes-supabase).

Real API, worker, Postgres and fix drafting; the proof runs on a throwaway database made on the
test Postgres (our own sample's SQL only). GitHub is replaced only at its edge (``_open_pr``)."""

from __future__ import annotations

import logging
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import conftest
import httpx
import pytest
import sqlalchemy as sa
from helpers import add_member

from backend import fixes, llm, worker
from backend.db import repositories, transaction

SAMPLE = Path(__file__).resolve().parents[2] / "examples" / "vibe-notes-supabase"
HEAD, NEXT = "d" * 40, "e" * 40


@pytest.fixture
def scanned(client_factory, settings_override, monkeypatch, tmp_path):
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

    def scan(commit: str) -> str:
        asm = alice.post(
            f"/api/v1/projects/{pid}/assessments",
            json={"scope_id": sid, "repo_id": rid, "commit_sha": commit},
        ).json()["assessment"]["id"]
        worker.drain(kinds=["run_assessment"])
        state = alice.get(f"/api/v1/assessments/{asm}").json()["assessment"]["state"]
        assert state == "COMPLETED"
        return asm

    scan(HEAD)
    yield {"alice": alice, "bob": bob, "pid": pid, "rid": rid, "app": app, "scan": scan}
    llm.TRANSPORT_OVERRIDE = None


def _problems(s) -> dict[str, dict]:
    body = s["alice"].get(f"/api/v1/projects/{s['pid']}/problems").json()
    return {p["kind"]: p for p in body["items"]}


def _proof_db(settings_override) -> None:
    settings_override(fix_proof_database_url=conftest._ADMIN_URL)


def test_problems_are_plain_and_keyed(scanned):
    problems = _problems(scanned)
    assert set(problems) == {
        "rls_disabled",
        "policy_allows_all",
        "public_bucket",
        "service_role_in_client",
    }
    notes = problems["rls_disabled"]
    assert notes["what"] == "Anyone can read and change every row in public.notes."
    assert notes["why"] and notes["state"] == "open" and notes["fixable"] is True
    assert problems["public_bucket"]["fixable"] is False
    assert len({p["key"] for p in problems.values()}) == 4
    one = scanned["alice"].get(f"/api/v1/findings/{notes['finding_id']}/problem").json()
    assert one["key"] == notes["key"]


def test_fix_without_a_proof_database_is_drafted_not_opened(scanned):
    notes = _problems(scanned)["rls_disabled"]
    r = scanned["alice"].post(f"/api/v1/findings/{notes['finding_id']}/fix")
    assert r.status_code == 202, r.text
    assert r.json()["state"] == "queued"
    worker.drain(kinds=["fix_request"])
    fix = _problems(scanned)["rls_disabled"]["fix"]
    assert fix["state"] == "drafted", fix
    assert "no isolated database" in fix["message"]
    [(path, sql)] = fix["files"].items()
    assert path.startswith("supabase/migrations/") and "enable row level security" in sql.lower()
    assert fix["pr_url"] is None


def test_viewer_cannot_ask_and_unfixable_problem_says_why(scanned, client_factory):
    problems = _problems(scanned)
    carol = client_factory("carol")
    org = scanned["alice"].me["memberships"][0]["organization"]["id"]
    add_member(org, carol.me["user"]["id"], role="member")
    r = carol.post(f"/api/v1/findings/{problems['rls_disabled']['finding_id']}/fix")
    assert r.status_code in (403, 404), r.text
    r = scanned["alice"].post(f"/api/v1/findings/{problems['public_bucket']['finding_id']}/fix")
    assert r.status_code == 422
    assert "can't write this fix itself" in r.json()["error"]["message"]


def test_fix_it_opens_one_pr_and_the_recheck_says_fixed(
    scanned, settings_override, monkeypatch, caplog
):
    _proof_db(settings_override)
    with transaction() as conn:
        conn.execute(
            sa.update(repositories)
            .where(repositories.c.id == scanned["rid"])
            .values(installation_id=4242)
        )
    opened: list[tuple[str, str, dict]] = []
    flaky = {"left": 1}

    def fake_open(repo, commit, branch, pr):
        if flaky["left"]:
            flaky["left"] -= 1
            request = httpx.Request("POST", "https://api.github.com/x")
            raise httpx.HTTPStatusError(
                "bad gateway", request=request, response=httpx.Response(502, request=request)
            )
        opened.append((commit, branch, dict(pr.files)))
        return f"https://github.com/demo/vibe-notes/pull/{len(opened)}"

    monkeypatch.setattr(fixes, "_open_pr", fake_open)
    from backend import checkouts

    monkeypatch.setattr(checkouts, "ensure_checkout", lambda *a, **k: None)
    notes = _problems(scanned)["rls_disabled"]
    alice = scanned["alice"]
    first = alice.post(f"/api/v1/findings/{notes['finding_id']}/fix").json()
    second = alice.post(f"/api/v1/findings/{notes['finding_id']}/fix").json()
    assert first["id"] == second["id"]  # a second click reuses the request

    caplog.set_level(logging.INFO, logger="backend.fixes")
    # GitHub answers 502 once: the job is retried by the queue and the second attempt opens it.
    for _ in range(3):
        worker.drain(kinds=["fix_request"])
        with transaction() as conn:
            conn.execute(sa.text("UPDATE jobs SET run_after = now() WHERE kind = 'fix_request'"))
    fix = _problems(scanned)["rls_disabled"]["fix"]
    assert fix["state"] == "pr_opened", fix
    assert fix["pr_url"] == "https://github.com/demo/vibe-notes/pull/1"
    assert fix["proof"]["proven"] is True and fix["branch"].startswith("ari/fix-")
    assert len(opened) == 1 and opened[0][0] == HEAD
    assert any(getattr(r, "event", None) == "fix.state" for r in caplog.records)

    # Clicking again, and re-running the job, never opens a second PR.
    again = alice.post(f"/api/v1/findings/{notes['finding_id']}/fix").json()
    assert again["state"] == "pr_opened"
    assert fixes.run_fix(fix["id"]) == {"skipped": "already finished"}
    assert len(opened) == 1

    # The owner merges the PR; the re-check on the push no longer finds the problem.
    for path, sql in opened[0][2].items():
        (scanned["app"] / path).write_text(sql, encoding="utf-8")
    scanned["scan"](NEXT)
    after = _problems(scanned)
    assert after["rls_disabled"]["state"] == "fixed"
    assert after["rls_disabled"]["fixed_in"]["commit_sha"] == NEXT
    assert after["public_bucket"]["state"] == "open"
    body = alice.get(f"/api/v1/projects/{scanned['pid']}/problems").json()
    assert (body["open"], body["fixed"]) == (3, 1)


def test_a_fix_that_fails_its_own_test_opens_nothing(scanned, settings_override, monkeypatch):
    from security_agents.checks import supabase_fix

    _proof_db(settings_override)

    def failing(dsn, root, fix):
        return supabase_fix.RlsProof(proven=False, table=fix.table, problems=["bob read alice"])

    monkeypatch.setattr(supabase_fix, "prove_rls_fix", failing)
    monkeypatch.setattr(fixes, "_open_pr", lambda *a: pytest.fail("no PR may be opened"))
    notes = _problems(scanned)["rls_disabled"]
    scanned["alice"].post(f"/api/v1/findings/{notes['finding_id']}/fix")
    worker.drain(kinds=["fix_request"])
    fix = _problems(scanned)["rls_disabled"]["fix"]
    assert fix["state"] == "failed" and "bob read alice" in fix["message"]
    # A failed request may be asked for again.
    again = scanned["alice"].post(f"/api/v1/findings/{notes['finding_id']}/fix").json()
    assert again["id"] != fix["id"] and again["state"] == "queued"


def test_proof_refuses_ari_own_server_outside_dev(settings_override):
    from backend.settings import get_settings

    settings_override(app_env="production", fix_proof_database_url=get_settings().database_url)
    with pytest.raises(fixes.FixError, match="refuses"):
        fixes._proof_db()
