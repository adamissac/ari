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
    assert notes["what"] == "Not proven · Row access · public.notes"
    assert notes["why"] and notes["state"] == "open" and notes["fixable"] is True
    assert problems["public_bucket"]["fixable"] is False
    assert len({p["key"] for p in problems.values()}) == 4
    one = scanned["alice"].get(f"/api/v1/findings/{notes['finding_id']}/problem").json()
    assert one["key"] == notes["key"]


@pytest.mark.parametrize("configured", [False, True])
def test_repair_capability_before_request(scanned, settings_override, configured):
    if configured:
        _proof_db(settings_override)
    notes = _problems(scanned)["rls_disabled"]
    assert notes["draft_only"] is (not configured)
    response = scanned["alice"].get(f"/api/v1/findings/{notes['finding_id']}/problem")
    assert response.json()["draft_only"] is (not configured)
    assert notes["request_blocker"] is None
    assert notes["can_request"]


def test_fix_without_a_proof_database_is_drafted_not_opened(scanned, monkeypatch):
    states = []
    save = fixes._set

    def observe(fix_id, state, message, **kwargs):
        states.append(state)
        save(fix_id, state, message, **kwargs)

    monkeypatch.setattr(fixes, "_set", observe)
    notes = _problems(scanned)["rls_disabled"]
    r = scanned["alice"].post(f"/api/v1/findings/{notes['finding_id']}/fix")
    assert r.status_code == 202, r.text
    assert r.json()["state"] == "queued"
    worker.drain(kinds=["fix_request"])
    fix = _problems(scanned)["rls_disabled"]["fix"]
    assert states == ["drafting", "drafted"]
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

    def fake_open(repo, commit, branch, pr, recheck):
        recheck()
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


# --------------------------------------------------------------------------- request lifecycle


def _fix_row(fix_id: str) -> dict:
    from backend.db import fix_requests

    with transaction() as conn:
        return dict(
            conn.execute(sa.select(fix_requests).where(fix_requests.c.id == fix_id))
            .mappings()
            .one()
        )


def test_a_stale_request_is_failed_and_can_be_asked_for_again(scanned):
    from backend.db import fix_requests

    notes = _problems(scanned)["rls_disabled"]
    first = scanned["alice"].post(f"/api/v1/findings/{notes['finding_id']}/fix").json()
    assert first["state"] == "queued"
    # The worker never got to it (crashed, hung): untouched past the job deadline.
    with transaction() as conn:
        conn.execute(
            sa.update(fix_requests)
            .where(fix_requests.c.id == first["id"])
            .values(state="proving", updated_at=datetime.now(UTC) - timedelta(hours=2))
        )
    shown = _problems(scanned)["rls_disabled"]["fix"]
    assert shown["state"] == "failed" and shown["message"] == fixes.ABANDONED
    again = scanned["alice"].post(f"/api/v1/findings/{notes['finding_id']}/fix").json()
    assert again["id"] != first["id"] and again["state"] == "queued"
    old = _fix_row(first["id"])
    assert old["state"] == "failed" and old["message"] == fixes.ABANDONED
    # The abandoned run, if it ever wakes, stops instead of racing the new request.
    with pytest.raises(fixes._Superseded):
        fixes._set(first["id"], "opening_pr", "Opening the pull request.")
    assert _fix_row(first["id"])["state"] == "failed"


def test_a_dead_job_frees_its_request(scanned):
    notes = _problems(scanned)["rls_disabled"]
    first = scanned["alice"].post(f"/api/v1/findings/{notes['finding_id']}/fix").json()
    same = scanned["alice"].post(f"/api/v1/findings/{notes['finding_id']}/fix").json()
    assert same["id"] == first["id"]  # job still queued: the request is in progress
    with transaction() as conn:
        conn.execute(
            sa.text(
                "UPDATE jobs SET status = 'dead' WHERE kind = 'fix_request' "
                "AND payload->>'fix_id' = :id"
            ),
            {"id": first["id"]},
        )
    shown = _problems(scanned)["rls_disabled"]["fix"]
    assert shown["state"] == "failed" and shown["message"] == fixes.ABANDONED
    again = scanned["alice"].post(f"/api/v1/findings/{notes['finding_id']}/fix").json()
    assert again["id"] != first["id"]
    assert _fix_row(first["id"])["state"] == "failed"


def test_the_last_attempt_ends_the_request_as_failed(scanned, settings_override, monkeypatch):
    from backend import checkouts

    _proof_db(settings_override)
    with transaction() as conn:
        conn.execute(
            sa.update(repositories)
            .where(repositories.c.id == scanned["rid"])
            .values(installation_id=4242)
        )

    def always_502(repo, commit, branch, pr, recheck):
        request = httpx.Request("POST", "https://api.github.com/x")
        raise httpx.HTTPStatusError(
            "bad gateway", request=request, response=httpx.Response(502, request=request)
        )

    monkeypatch.setattr(fixes, "_open_pr", always_502)
    monkeypatch.setattr(checkouts, "ensure_checkout", lambda *a, **k: None)
    notes = _problems(scanned)["rls_disabled"]
    fix = scanned["alice"].post(f"/api/v1/findings/{notes['finding_id']}/fix").json()
    for _ in range(4):
        worker.drain(kinds=["fix_request"])
        with transaction() as conn:
            conn.execute(sa.text("UPDATE jobs SET run_after = now() WHERE kind = 'fix_request'"))
    row = _fix_row(fix["id"])
    assert row["state"] == "failed", row
    assert "could not confirm delivery after several tries" in row["message"]
    assert "Check GitHub" in row["message"]
    with transaction() as conn:
        status = conn.execute(
            sa.text("SELECT status, attempts FROM jobs WHERE payload->>'fix_id' = :id"),
            {"id": fix["id"]},
        ).one()
    assert tuple(status) == ("dead", 3)


@pytest.mark.parametrize("retry", [False, True])
def test_concurrent_clicks_get_the_same_request(scanned, monkeypatch, retry):
    import threading

    notes = _problems(scanned)["rls_disabled"]
    user_id = scanned["alice"].me["user"]["id"]
    if retry:
        scanned["alice"].post(f"/api/v1/findings/{notes['finding_id']}/fix")
        worker.drain(kinds=["fix_request"])
        assert _problems(scanned)["rls_disabled"]["fix"]["state"] == "drafted"
    both_checked = threading.Barrier(2, timeout=10)
    real_kind = fixes.finding_kind

    def kind_then_wait(conn, finding_id):
        kind = real_kind(conn, finding_id)
        both_checked.wait()  # both requests look for an open one before either inserts
        return kind

    monkeypatch.setattr(fixes, "finding_kind", kind_then_wait)
    results: list[dict] = []
    errors: list[BaseException] = []

    def click() -> None:
        try:
            with transaction() as conn:
                results.append(fixes.request_fix(conn, notes["finding_id"], user_id))
        except BaseException as exc:  # noqa: BLE001 - surfaced by the assertion below
            errors.append(exc)

    threads = [threading.Thread(target=click) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert errors == []
    assert len(results) == 2 and results[0]["id"] == results[1]["id"]
    with transaction() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM fix_requests")).scalar_one() == 1
        jobs_made = conn.execute(
            sa.text("SELECT count(*) FROM jobs WHERE kind = 'fix_request'")
        ).scalar_one()
    assert jobs_made == (2 if retry else 1)


def test_repository_migration_error_says_so(scanned, settings_override, monkeypatch):
    from backend import checkouts

    _proof_db(settings_override)
    monkeypatch.setattr(checkouts, "ensure_checkout", lambda *a, **k: None)
    monkeypatch.setattr(fixes, "_open_pr", lambda *a: pytest.fail("no PR may be opened"))
    (scanned["app"] / "supabase" / "migrations" / "20250310000000_broken.sql").write_text(
        "create table public.oops (id uuid references public.missing (id));\n", encoding="utf-8"
    )
    notes = _problems(scanned)["rls_disabled"]
    scanned["alice"].post(f"/api/v1/findings/{notes['finding_id']}/fix")
    worker.drain(kinds=["fix_request"])
    fix = _problems(scanned)["rls_disabled"]["fix"]
    assert fix["state"] == "failed", fix
    assert fix["message"].startswith("Your migrations failed on a fresh database: ")
    assert "missing" in fix["message"] and "Ari's side" not in fix["message"]


def test_two_reviews_are_eight_observations_not_eight_confirmations(scanned):
    alice = scanned["alice"]
    base = f"/api/v1/projects/{scanned['pid']}"
    old = _problems(scanned)["policy_allows_all"]
    scanned["scan"](NEXT)
    raw = alice.get(base + "/findings?dedupe=false").json()["items"]
    grouped = alice.get(base + "/findings?dedupe=true").json()["items"]
    assert len(raw) == 8 and len(grouped) == 4
    assert {f["status"] for f in raw} == {"hypothesis"}
    items = _problems(scanned)
    assert len(items) == 4
    for p in items.values():
        assert p["evidence_state"] == "unproven" and p["what"].startswith("Not proven")
    assert alice.post(f"/api/v1/findings/{old['finding_id']}/fix").status_code == 422
    path = f"/api/v1/findings/{items['policy_allows_all']['finding_id']}"
    with transaction() as conn:
        conn.execute(
            fixes.findings.update()
            .where(fixes.findings.c.id == items["policy_allows_all"]["finding_id"])
            .values(status="refuted")
        )
    assert "policy_allows_all" not in _problems(scanned)
    refuted = alice.get(path + "/problem").json()
    assert refuted["evidence_state"] == "refuted" and not refuted["can_request"]
    assert alice.post(path + "/fix").status_code == 422


def test_status_without_validation_is_not_proof(scanned):
    from backend.db import finding_records, findings

    policy = _problems(scanned)["policy_allows_all"]
    fid = policy["finding_id"]
    with transaction() as conn:
        conn.execute(findings.update().where(findings.c.id == fid).values(status="validated"))

    def dashboard_status():
        path = f"/api/v1/projects/{scanned['pid']}/findings?dedupe=true"
        return next(
            f["status"] for f in scanned["alice"].get(path).json()["items"] if f["id"] == fid
        )

    assert dashboard_status() == "inconclusive"
    assert not _problems(scanned)["policy_allows_all"]["can_request"]
    assert scanned["alice"].post(f"/api/v1/findings/{fid}/fix").status_code == 422
    with transaction() as conn:
        conn.execute(
            finding_records.insert().values(
                id="fixture-outcome",
                finding_id=fid,
                record_type="validation_result",
                doc={"outcome": "confirmed"},
            )
        )
    confirmed = _problems(scanned)["policy_allows_all"]
    assert confirmed["evidence_state"] == "confirmed" and confirmed["can_request"]
    assert dashboard_status() == "validated"
    assert "Confirmed in testing" in confirmed["what"]
    with transaction() as conn:
        conn.execute(
            finding_records.update()
            .where(finding_records.c.id == "fixture-outcome")
            .values(doc={"outcome": "refuted"})
        )
    assert dashboard_status() == "refuted"
    assert scanned["alice"].post(f"/api/v1/findings/{fid}/fix").status_code == 422


def test_recheck_authorization_before_drafting(scanned, settings_override, monkeypatch):
    row = _problems(scanned)["rls_disabled"]
    assert row["can_request"]
    path = f"/api/v1/findings/{row['finding_id']}/fix"
    request = scanned["alice"].post(path).json()
    settings_override(pilot_recommendation_only=True)
    assert _problems(scanned)["rls_disabled"]["request_blocker"] == "recommendations_only"
    assert not _problems(scanned)["rls_disabled"]["can_request"]
    assert scanned["alice"].post(path).status_code == 422
    monkeypatch.setattr(fixes, "_extract", lambda *_: pytest.fail("drafting after revocation"))
    assert fixes.run_fix(request["id"]) == {"state": "failed"}


def test_revocation_during_proof_stops_delivery(scanned, settings_override, monkeypatch):
    _proof_db(settings_override)
    from backend import checkouts

    monkeypatch.setattr(checkouts, "ensure_checkout", lambda *a, **k: None)
    with transaction() as conn:
        conn.execute(
            repositories.update()
            .where(repositories.c.id == scanned["rid"])
            .values(installation_id=123)
        )
    row = _problems(scanned)["rls_disabled"]
    request = scanned["alice"].post(f"/api/v1/findings/{row['finding_id']}/fix").json()
    prove = fixes._prove

    def revoke(*args):
        result = prove(*args)
        assert result[1].proven
        settings_override(pilot_recommendation_only=True)
        return result

    monkeypatch.setattr(fixes, "_prove", revoke)
    monkeypatch.setattr(fixes, "_open_pr", lambda *_: pytest.fail("delivery after revocation"))
    assert fixes.run_fix(request["id"]) == {"state": "failed"}
    assert "permission" in _problems(scanned)["rls_disabled"]["fix"]["message"]


@pytest.mark.parametrize("loss", ["requester", "approver", "scope", "approval", "disconnect"])
def test_original_authorization_required_at_enqueue_and_execution(scanned, monkeypatch, loss):
    from backend.db import approvals, assessments, memberships

    alice = scanned["alice"]
    item = _problems(scanned)["policy_allows_all"]
    endpoint = f"/api/v1/findings/{item['finding_id']}/fix"
    queued = alice.post(endpoint)
    assert queued.status_code == 202
    with transaction() as conn:
        sid = conn.scalar(
            sa.select(assessments.c.scope_id).where(assessments.c.repo_id == scanned["rid"])
        )
    if loss == "scope":
        assert alice.post(f"/api/v1/scopes/{sid}/revoke").status_code == 200
        # A new approval on the same repository cannot authorize the original assessment.
        replacement = alice.post(
            f"/api/v1/projects/{scanned['pid']}/scopes",
            json={
                "name": "replacement",
                "expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
                "targets": [
                    {
                        "kind": "sandbox_build",
                        "repo_id": scanned["rid"],
                        "build_recipe_ref": "build_recipe.json",
                    }
                ],
                "allowed_check_categories": ["access_control.authentication"],
            },
        ).json()["id"]
        assert alice.post(f"/api/v1/scopes/{replacement}/approve").status_code == 200
    else:
        with transaction() as conn:
            if loss == "disconnect":
                conn.execute(
                    repositories.update()
                    .where(repositories.c.id == scanned["rid"])
                    .values(disconnected_at=datetime.now(UTC))
                )
            elif loss == "approval":
                conn.execute(
                    approvals.update()
                    .where(approvals.c.subject_id == sid)
                    .values(status="declined")
                )
            else:
                user = alice if loss == "requester" else scanned["bob"]
                conn.execute(
                    memberships.update()
                    .where(memberships.c.user_id == user.me["user"]["id"])
                    .values(role="viewer")
                )
    assert not alice.get(endpoint.removesuffix("/fix") + "/problem").json()["can_request"]
    assert alice.post(endpoint).status_code in (403, 422)
    monkeypatch.setattr(fixes, "_extract", lambda *_: pytest.fail("unauthorized drafting"))
    assert fixes.run_fix(queued.json()["id"]) == {"state": "failed"}


@pytest.mark.parametrize("state", ["FAILED", "RECON", "CANCELLED", "error", "agent_failed"])
def test_incomplete_review_cannot_clear_or_repair_prior_evidence(scanned, state):
    from backend.db import agent_runs, assessments, findings

    original = _problems(scanned)["rls_disabled"]
    latest = scanned["scan"](NEXT)
    with transaction() as conn:
        conn.execute(
            findings.update().where(findings.c.assessment_id == latest).values(status="refuted")
        )
        if state == "error":
            conn.execute(
                assessments.update()
                .where(assessments.c.id == latest)
                .values(doc=assessments.c.doc.concat({"error": {"message": "incomplete"}}))
            )
        elif state == "agent_failed":
            conn.execute(
                agent_runs.insert().values(
                    id="failed_fixture",
                    assessment_id=latest,
                    status="failed",
                    agent="reviewer",
                    doc={},
                )
            )
        else:
            conn.execute(assessments.update().where(assessments.c.id == latest).values(state=state))
    saved = _problems(scanned)["rls_disabled"]
    assert saved["finding_id"] == original["finding_id"]
    assert saved["state"] == "open" and not saved["can_request"] and saved["fixed_in"] is None
    assert scanned["alice"].post(f"/api/v1/findings/{saved['finding_id']}/fix").status_code == 422


def test_other_branch_or_repository_cannot_clear_a_default_branch_finding(scanned):
    from backend.db import (
        assessments,
        findings,
    )
    from backend.db import (
        monitoring_events as events,
    )
    from backend.db import (
        reassessment_requests as requests,
    )

    original = _problems(scanned)["policy_allows_all"]
    latest = scanned["scan"](NEXT)
    alice = scanned["alice"]
    pid, rid = scanned["pid"], scanned["rid"]
    other = alice.post(
        f"/api/v1/projects/{pid}/repositories", json={"full_name": "demo/other"}
    ).json()["id"]
    with transaction() as conn:
        conn.execute(
            requests.insert().values(
                id="request_fixture",
                project_id=pid,
                repo_id=rid,
                status="completed",
                doc={"event_ids": ["event_fixture"], "head_sha": NEXT},
            )
        )
        conn.execute(
            assessments.update()
            .where(assessments.c.id == latest)
            .values(trigger="monitoring", reassessment_request_id="request_fixture")
        )
        conn.execute(
            findings.update().where(findings.c.assessment_id == latest).values(status="refuted")
        )
        conn.execute(
            events.insert().values(
                id="event_fixture",
                project_id=pid,
                repo_id=rid,
                dedupe_key="fixture",
                status="processed",
                doc={},
            )
        )
    for repo, ref, pr in [
        (rid, "refs/heads/topic", None),
        (other, "refs/heads/main", None),
        (rid, "refs/heads/main", 4),
        (rid, "refs/heads/main", None),
    ]:
        with transaction() as conn:
            conn.execute(
                events.update()
                .where(events.c.id == "event_fixture")
                .values(
                    repo_id=repo,
                    doc={"ref": ref, "pr_number": pr, "commit_range": {"head_sha": NEXT}},
                )
            )
        if (repo, ref, pr) == (rid, "refs/heads/main", None):
            assert "policy_allows_all" not in _problems(scanned)
        else:
            assert _problems(scanned)["policy_allows_all"]["finding_id"] == original["finding_id"]
    assert alice.get(f"/api/v1/projects/{pid}/problems?repo_id={other}").json()["items"] == []


def test_latest_disposition_wins_within_a_review(scanned):
    from backend.db import findings

    original = _problems(scanned)["policy_allows_all"]
    with transaction() as conn:
        row = dict(
            conn.execute(sa.select(findings).where(findings.c.id == original["finding_id"]))
            .mappings()
            .one()
        )
        newer = {
            **row,
            "id": "later_policy",
            "created_at": row["created_at"] + timedelta(seconds=1),
            "status": "refuted",
            "doc": {**row["doc"], "id": "later_policy", "status": "refuted"},
        }
        conn.execute(findings.insert().values(**newer))
    assert "policy_allows_all" not in _problems(scanned)
    assert (
        scanned["alice"].post(f"/api/v1/findings/{original['finding_id']}/fix").status_code == 422
    )
    historical = scanned["alice"].get(f"/api/v1/findings/{original['finding_id']}/problem").json()
    assert historical["finding_id"] == original["finding_id"] and not historical["can_request"]


def test_moved_default_tip_prevents_publication(monkeypatch, settings_override, tmp_path):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from backend import checkouts, connection_guard, delivery, github

    settings_override(security_workdir=str(tmp_path))
    monkeypatch.setattr(connection_guard, "github_write", lambda *_: nullcontext())
    monkeypatch.setattr(checkouts, "_locked", lambda *_: nullcontext())
    monkeypatch.setattr(
        github, "GitHubApp", lambda **_: SimpleNamespace(installation_token=lambda *a, **kw: "")
    )

    def changed(_dir, name, branch, _diff, _token, **options):
        assert (name, branch, options["base_sha"]) == ("demo/vibe-notes", "main", HEAD)
        return NEXT, "applies"

    monkeypatch.setattr(delivery, "default_tip_state", changed)
    monkeypatch.setattr(delivery, "push_patch", lambda *a, **kw: pytest.fail("must not push"))
    with pytest.raises(fixes.FixError, match="default branch changed"):
        fixes._open_pr(
            {
                "id": "fixture",
                "installation_id": 1,
                "full_name": "demo/vibe-notes",
                "default_branch": "main",
            },
            HEAD,
            "candidate",
            SimpleNamespace(title="fixture", files={}),
            lambda: None,
        )


def test_failed_ai_reviewer_preserves_static_observations_without_clearing_old_ones(scanned):
    from backend.db import agent_runs, assessments, findings

    with transaction() as conn:
        first = conn.scalar(
            sa.select(assessments.c.id).where(assessments.c.repo_id == scanned["rid"])
        )
        conn.execute(
            agent_runs.insert().values(
                id="partial_fixture_first",
                assessment_id=first,
                agent="reviewer",
                status="failed",
                doc={},
            )
        )
    items = _problems(scanned)
    assert len(items) == 4
    assert all(i["incomplete_review"] and i["evidence_state"] == "unproven" for i in items.values())
    assert items["rls_disabled"]["can_request"]
    latest = scanned["scan"](NEXT)
    with transaction() as conn:
        conn.execute(
            agent_runs.insert().values(
                id="partial_fixture_next",
                assessment_id=latest,
                agent="reviewer",
                status="failed",
                doc={},
            )
        )
        conn.execute(
            findings.update()
            .where(findings.c.assessment_id == latest)
            .values(status="inconclusive")
        )
    stale = _problems(scanned)["rls_disabled"]
    assert stale["previous_observation"] and not stale["can_request"]
    assert stale["fixed_in"] is None


def test_repeat_candidate_does_not_show_old_proof_or_reuse_finished_job(scanned, settings_override):
    _proof_db(settings_override)
    finding = _problems(scanned)["rls_disabled"]["finding_id"]
    path = f"/api/v1/findings/{finding}/fix"
    alice = scanned["alice"]
    first = alice.post(path).json()
    worker.drain(kinds=["fix_request"])
    saved = _fix_row(first["id"])
    assert saved["state"] == "proven" and saved["proof"]["proven"]
    assert fixes.run_fix(first["id"]) == {"skipped": "already finished"}
    # Force two completed attempts into the same wall-clock second.
    for _ in range(2):
        with transaction() as conn:
            conn.execute(
                fixes.fix_requests.update()
                .where(fixes.fix_requests.c.id == first["id"])
                .values(updated_at=saved["updated_at"])
            )
        retry = alice.post(path).json()
        assert retry["id"] == first["id"] and retry["state"] == "queued"
        assert retry["proof"] is None and retry["files"] is None
        assert alice.post(path).json()["id"] == first["id"]
        worker.drain(kinds=["fix_request"])
        assert _fix_row(first["id"])["state"] == "proven"
    with transaction() as conn:
        assert conn.scalar(sa.text("select count(*) from jobs where kind='fix_request'")) == 3


def test_unpublished_draft_does_not_block_a_new_review(scanned):
    alice = scanned["alice"]
    old = _problems(scanned)["rls_disabled"]["finding_id"]
    first = alice.post(f"/api/v1/findings/{old}/fix").json()
    worker.drain(kinds=["fix_request"])
    assert _fix_row(first["id"])["state"] == "drafted"
    scanned["scan"](NEXT)
    new = _problems(scanned)["rls_disabled"]["finding_id"]
    assert new != old
    response = alice.post(f"/api/v1/findings/{new}/fix")
    assert response.status_code == 202
    assert response.json()["id"] != first["id"]
    assert fixes.run_fix(first["id"]) == {"skipped": "already finished"}
    worker.drain(kinds=["fix_request"])
    assert _fix_row(response.json()["id"])["state"] == "drafted"


@pytest.mark.parametrize("change", ["cancel", "reclaim", "expire"])
def test_worker_losing_lease_during_proof_cannot_publish(
    scanned, settings_override, monkeypatch, change
):
    from backend import checkouts, jobs

    _proof_db(settings_override)
    monkeypatch.setattr(checkouts, "ensure_checkout", lambda *a, **k: None)
    with transaction() as conn:
        conn.execute(
            repositories.update()
            .where(repositories.c.id == scanned["rid"])
            .values(installation_id=4242)
        )
    finding = _problems(scanned)["rls_disabled"]["finding_id"]
    request = scanned["alice"].post(f"/api/v1/findings/{finding}/fix").json()
    with transaction() as conn:
        job = jobs.claim(conn, "local-proof", 120, ["fix_request"])
    assert job
    prove = fixes._prove

    def interrupt(*args):
        result = prove(*args)
        assert result[1].proven
        with transaction() as conn:
            if change == "cancel":
                jobs.request_cancel(conn, job.id)
            else:
                conn.execute(
                    fixes.jobs_table.update()
                    .where(fixes.jobs_table.c.id == job.id)
                    .values(
                        **(
                            {"attempts": job.attempts + 1}
                            if change == "reclaim"
                            else {"lease_expires_at": datetime.now(UTC) - timedelta(minutes=1)}
                        )
                    )
                )
        return result

    monkeypatch.setattr(fixes, "_prove", interrupt)
    monkeypatch.setattr(fixes, "_open_pr", lambda *_: pytest.fail("stale worker tried to publish"))
    with pytest.raises(worker.JobCancelled):
        fixes.run_fix_request(worker.JobContext(job, "local-proof"))
    row = _fix_row(request["id"])
    assert row["state"] == "proving" and not row["proof"] and not row["pr_url"]


@pytest.mark.parametrize("field", ["lease_expires_at", "deadline_at"])
def test_expiry_is_checked_after_the_transaction_starts(scanned, field):
    from backend import jobs

    finding = _problems(scanned)["rls_disabled"]["finding_id"]
    scanned["alice"].post(f"/api/v1/findings/{finding}/fix")
    with transaction() as conn:
        job = jobs.claim(conn, "local-proof", 120, ["fix_request"])
        assert job
        # The expiry lies strictly after transaction start but before the guard.
        conn.execute(sa.text("select pg_sleep(0.01)"))
        conn.execute(
            fixes.jobs_table.update()
            .where(fixes.jobs_table.c.id == job.id)
            .values({field: sa.func.now() + sa.text("interval '1 millisecond'")})
        )
        with pytest.raises(worker.JobCancelled):
            fixes._check_attempt(conn, worker.JobContext(job, "local-proof"))
