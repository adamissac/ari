"""Usage metering (backend.usage): counting, idempotency, month rollover, plan limits behind the
``usage_limits`` flag, tenant isolation, and GET /api/v1/usage.

Real API, real PostgreSQL and real git: lines are counted from a git repository made here and
bound through the operator bindings file, as the worker reads repositories in production."""

from __future__ import annotations

import json
import subprocess
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from helpers import add_member

from backend import usage
from backend.db import transaction, usage_events

STARTER_FULL = "You've used your 100,000 lines this month. Buy more lines or upgrade."


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        text=True,
    ).strip()


def _commit(repo: Path, files: dict[str, str | bytes], message: str) -> str:
    for name, content in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def source(tmp_path: Path) -> dict[str, Any]:
    """A repository: 10 source lines, plus vendored code, a lockfile and a binary that never count."""
    repo = tmp_path / "app"
    repo.mkdir()
    _git(repo, "init", "-q")
    first = _commit(
        repo,
        {
            "app.py": "".join(f"line {i}\n" for i in range(7)),
            "src/util.ts": "a\nb\nc",  # no trailing newline: still 3 lines
            "node_modules/dep/index.js": "x\n" * 500,
            "package-lock.json": "{}\n" * 300,
            "dist/app.min.js": "y\n" * 50,
            "logo.png": b"\x89PNG\x00\x01\x02\n\n\n",
        },
        "first",
    )
    # +2 -1 in app.py, +4 in a new file, +100 in a lockfile (ignored)
    lines = (repo / "app.py").read_text().splitlines()
    lines[0] = "changed"
    lines.append("added")
    second = _commit(
        repo,
        {
            "app.py": "\n".join(lines) + "\n",
            "src/new.ts": "1\n2\n3\n4\n",
            "yarn.lock": "z\n" * 100,
        },
        "second",
    )
    return {"repo": repo, "first": first, "second": second}


def _setup(client_factory, settings_override, tmp_path: Path, repo: Path | None) -> dict[str, Any]:
    tag = uuid.uuid4().hex[:8]
    alice, bob = client_factory(f"alice-{tag}"), client_factory(f"bob-{tag}")
    org = alice.me["memberships"][0]["organization"]["id"]
    add_member(org, bob.me["user"]["id"])
    pid = alice.post("/api/v1/projects", json={"name": f"usage-{tag}"}).json()["id"]

    def connect(name: str) -> str:
        r = alice.post(f"/api/v1/projects/{pid}/repositories", json={"full_name": name})
        assert r.status_code == 201, r.text
        return str(r.json()["id"])

    rid = connect(f"usage/{tag}")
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
    bindings = tmp_path / f"bindings-{tag}.json"
    bindings.write_text(
        json.dumps([{"repo_id": rid, "local_path": str(repo), "subdir": "."}] if repo else [])
    )
    settings_override(repository_bindings_file=str(bindings))

    def start(commit: str, *, key: str | None = None, repo_id: str | None = None):
        headers = {"Idempotency-Key": key} if key else {}
        return alice.post(
            f"/api/v1/projects/{pid}/assessments",
            json={"scope_id": sid, "repo_id": repo_id or rid, "commit_sha": commit},
            headers=headers,
        )

    return {
        "alice": alice,
        "bob": bob,
        "org": org,
        "pid": pid,
        "rid": rid,
        "sid": sid,
        "start": start,
        "connect": connect,
    }


def _rows(org: str) -> list[dict[str, Any]]:
    with transaction() as conn:
        return [
            dict(r)
            for r in conn.execute(
                sa.select(usage_events)
                .where(usage_events.c.org_id == org)
                .order_by(usage_events.c.created_at)
            ).mappings()
        ]


def _set_plan(org: str, plan: str) -> None:
    assert usage.main(["set-plan", org, plan]) == 0


def _add_lines(org: str, lines: int, at: datetime) -> None:
    with transaction() as conn:
        conn.execute(
            sa.insert(usage_events).values(
                id=f"use_{uuid.uuid4().hex}",
                org_id=org,
                period=usage.period_of(at),
                kind="check",
                ref_id=f"asm_seed_{uuid.uuid4().hex}",
                lines=lines,
                basis="changed",
                created_at=at,
                measured_at=at,
            )
        )


# --------------------------------------------------------------------------- counting lines


def test_source_filter_skips_vendored_lockfiles_and_bundles() -> None:
    assert usage.counts_as_source("src/app.py")
    assert usage.counts_as_source("target/app.py")
    assert not usage.counts_as_source("node_modules/x/index.js")
    assert not usage.counts_as_source("web/vendor/lib.go")
    assert not usage.counts_as_source("package-lock.json")
    assert not usage.counts_as_source("sub/poetry.lock")
    assert not usage.counts_as_source("public/app.min.js")


def test_repository_size_and_changed_lines_from_git(source) -> None:
    repo = source["repo"]
    assert usage.repository_lines(repo, source["first"]) == 10
    assert usage.changed_lines(repo, source["first"], source["second"]) == 2 + 1 + 4
    assert usage.changed_lines(repo, source["second"], source["second"]) == 0


def test_first_check_counts_size_then_pushes_count_changes(
    client_factory, settings_override, tmp_path, source
) -> None:
    s = _setup(client_factory, settings_override, tmp_path, source["repo"])
    first = s["start"](source["first"])
    assert first.status_code == 202, first.text
    a1 = first.json()["assessment"]["id"]
    body = s["alice"].get("/api/v1/usage").json()
    assert body["checks_used"] == 1 and body["checks_measuring"] == 1 and body["lines_used"] == 0

    assert usage.measure_check(a1) == {"basis": "full", "lines": 10}
    a2 = s["start"](source["second"]).json()["assessment"]["id"]
    assert usage.measure_check(a2) == {"basis": "changed", "lines": 7}
    # The same commit checked again changes nothing.
    a3 = s["start"](source["second"]).json()["assessment"]["id"]
    assert usage.measure_check(a3) == {"basis": "changed", "lines": 0}

    body = s["alice"].get("/api/v1/usage").json()
    assert body["lines_used"] == 17
    assert body["checks_used"] == 3 and body["checks_measuring"] == 0
    assert [r["basis"] for r in _rows(s["org"])] == ["full", "changed", "changed"]


def test_without_a_copy_of_the_repository_the_check_is_unmeasured(
    client_factory, settings_override, tmp_path, source
) -> None:
    s = _setup(client_factory, settings_override, tmp_path, None)
    a = s["start"](source["first"]).json()["assessment"]["id"]
    assert usage.measure_check(a) == {"basis": "unmeasured", "lines": 0}
    # A later check with a copy still counts the whole repository once (no measured base).
    settings_override(
        repository_bindings_file=str(_bind(tmp_path, s["rid"], source["repo"])),
    )
    b = s["start"](source["second"]).json()["assessment"]["id"]
    assert usage.measure_check(b)["basis"] == "full"


def _bind(tmp_path: Path, rid: str, repo: Path) -> Path:
    path = tmp_path / f"bind-{uuid.uuid4().hex[:6]}.json"
    path.write_text(json.dumps([{"repo_id": rid, "local_path": str(repo), "subdir": "."}]))
    return path


# --------------------------------------------------------------------------- idempotency


def test_retries_never_double_count(client_factory, settings_override, tmp_path, source) -> None:
    s = _setup(client_factory, settings_override, tmp_path, source["repo"])
    one = s["start"](source["first"], key="same-key-1")
    two = s["start"](source["first"], key="same-key-1")
    assert one.status_code == two.status_code == 202
    a = one.json()["assessment"]["id"]
    assert two.json()["assessment"]["id"] == a
    assert len(_rows(s["org"])) == 1
    # Recording the same assessment again (a retried job) is a no-op.
    with transaction() as conn:
        assert not usage.record_check(
            conn, assessment_id=a, project_id=s["pid"], repo_id=s["rid"], commit_sha="f" * 40
        )
    assert usage.measure_check(a) == {"basis": "full", "lines": 10}
    # Measuring again (a resumed run) does not count the lines twice.
    assert usage.measure_check(a)["noop"] is True
    assert s["alice"].get("/api/v1/usage").json()["lines_used"] == 10
    with transaction() as conn:
        assert usage.record_fix(conn, fix_id="fix_x1", project_id=s["pid"], repo_id=s["rid"])
        assert not usage.record_fix(conn, fix_id="fix_x1", project_id=s["pid"], repo_id=s["rid"])
    assert s["alice"].get("/api/v1/usage").json()["fixes_used"] == 1


# --------------------------------------------------------------------------- months


def test_paid_plans_reset_each_calendar_month_free_does_not(
    client_factory, settings_override, tmp_path
) -> None:
    s = _setup(client_factory, settings_override, tmp_path, None)
    nov = datetime(2026, 11, 30, 23, 59, tzinfo=UTC)
    dec = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    _add_lines(s["org"], 90_000, nov)
    _add_lines(s["org"], 1_000, dec)
    _set_plan(s["org"], "starter")
    with transaction() as conn:
        assert usage.current(conn, s["org"], nov).lines_used == 90_000
        dec_usage = usage.summary(conn, s["org"], dec)
        assert dec_usage["month"] == "2026-12" and dec_usage["lines_used"] == 1_000
        jan = usage.summary(conn, s["org"], datetime(2027, 1, 2, tzinfo=UTC))
        assert jan["month"] == "2027-01" and jan["lines_used"] == 0
    _set_plan(s["org"], "free")
    with transaction() as conn:
        # Free is a one-off allowance: nothing resets.
        assert usage.current(conn, s["org"], datetime(2027, 1, 2, tzinfo=UTC)).checks_used == 2


# --------------------------------------------------------------------------- limits


def test_over_the_line_allowance_is_refused_only_with_the_flag_on(
    client_factory, settings_override, tmp_path, source
) -> None:
    s = _setup(client_factory, settings_override, tmp_path, source["repo"])
    _set_plan(s["org"], "starter")
    _add_lines(s["org"], 100_000, datetime.now(UTC))

    settings_override(feature_flags="")
    off = s["start"](source["first"])
    assert off.status_code == 202, off.text  # recorded, not refused
    body = s["alice"].get("/api/v1/usage").json()
    assert body["limits_enforced"] is False and body["message"] == STARTER_FULL
    assert body["lines_allowed"] == 100_000 and body["lines_used"] == 100_000

    settings_override(feature_flags="live_check,usage_limits")
    before = len(_rows(s["org"]))
    on = s["start"](source["second"])
    assert on.status_code == 402, on.text
    err = on.json()["error"]
    assert err["code"] == "BUDGET_EXHAUSTED" and err["message"] == STARTER_FULL
    assert err["details"] == {"reason": "lines", "plan": "starter", "kind": "check"}
    assert len(_rows(s["org"])) == before  # a refused check counts nothing

    _set_plan(s["org"], "pro")  # the operator upgrades the plan: checks start again
    assert s["start"](source["second"]).status_code == 202


def test_free_plan_one_full_check_and_one_app(
    client_factory, settings_override, tmp_path, source
) -> None:
    s = _setup(client_factory, settings_override, tmp_path, source["repo"])
    settings_override(feature_flags="usage_limits")
    second_app = s["connect"](f"usage/second-{uuid.uuid4().hex[:6]}")
    refused = s["start"](source["first"], repo_id=second_app)
    assert refused.status_code == 402
    assert refused.json()["error"]["message"] == (
        "Your Free plan covers 1 app. Disconnect one or upgrade to check this app."
    )
    assert s["start"](source["first"]).status_code == 202
    again = s["start"](source["second"])
    assert again.status_code == 402
    assert again.json()["error"]["message"] == (
        "You've used your free full check. Upgrade to keep checking."
    )
    body = s["alice"].get("/api/v1/usage").json()
    assert body["plan"] == "free" and body["period"] == "ever"
    assert body["checks_used"] == 1 and body["checks_allowed"] == 1
    assert body["apps_used"] == 2 and body["apps_allowed"] == 1
    assert body["limits_enforced"] is True


def test_decide_says_what_is_left_in_plain_words(
    client_factory, settings_override, tmp_path
) -> None:
    s = _setup(client_factory, settings_override, tmp_path, None)
    _set_plan(s["org"], "team")
    _add_lines(s["org"], 1_500_000, datetime.now(UTC))
    with transaction() as conn:
        check = usage.decide(conn, s["org"], "check")
        fix = usage.decide(conn, s["org"], "fix")
    assert (
        check.allowed and check.message == "Within your Team plan: 500,000 lines left this month."
    )
    assert fix.allowed and fix.message == "Within your Team plan: 150 proven fixes left this month."


# --------------------------------------------------------------------------- tenancy and plan


def test_usage_is_per_organization_and_members_only(
    client_factory, settings_override, tmp_path, source
) -> None:
    s = _setup(client_factory, settings_override, tmp_path, source["repo"])
    a = s["start"](source["first"]).json()["assessment"]["id"]
    usage.measure_check(a)
    carol = client_factory(f"carol-{uuid.uuid4().hex[:8]}")
    mine = carol.get("/api/v1/usage")
    assert mine.status_code == 200
    assert mine.json()["lines_used"] == 0 and mine.json()["checks_used"] == 0
    assert mine.json()["org_id"] != s["org"]
    assert carol.get("/api/v1/usage", params={"org_id": s["org"]}).status_code == 404
    # Bob is a member of Alice's organization and may read it by id.
    bob = s["bob"].get("/api/v1/usage", params={"org_id": s["org"]}).json()
    assert bob["lines_used"] == 10
    # Alice's usage counts only her organization's checks.
    assert s["alice"].get("/api/v1/usage").json()["lines_used"] == 10
    assert client_factory().get("/api/v1/usage").status_code == 401


def test_plan_defaults_to_free_and_no_user_route_changes_it(
    client_factory, settings_override, tmp_path
) -> None:
    s = _setup(client_factory, settings_override, tmp_path, None)
    body = s["alice"].get("/api/v1/usage").json()
    assert body["plan"] == "free" and body["plan_label"] == "Free"
    assert body["fixes_allowed"] == 1 and body["lines_allowed"] is None
    for method in ("post", "put", "patch"):
        r = getattr(s["alice"], method)("/api/v1/usage", json={"plan": "team"})
        assert r.status_code == 405
    assert s["alice"].get("/api/v1/usage").json()["plan"] == "free"
    with pytest.raises(ValueError):
        with transaction() as conn:
            usage.set_plan(conn, s["org"], "platinum")
    _set_plan(s["org"], "pro")
    body = s["alice"].get("/api/v1/usage").json()
    assert (body["plan"], body["apps_allowed"], body["lines_allowed"], body["fixes_allowed"]) == (
        "pro",
        3,
        500_000,
        40,
    )
