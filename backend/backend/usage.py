"""Usage metering for Ari's plans: what an organization has used this month, and whether a new
check or fix is within its allowance.

**Plans** (``PLANS``, the one source of truth). Free is a one-off allowance (one full check, one
proven fix, ever); the paid plans reset every UTC calendar month.

**Ledger** (``usage_events``): one row per counted event, keyed ``(kind, ref_id)``:

- ``check``: recorded when an assessment is created (``record_check``, called from
  ``services.create_assessment``, so manual and push-triggered checks both count). Its lines
  are measured once by the worker after the source is fetched (``measure_check``): the first
  measured check of a repository counts the repository's size (non-vendored, non-lockfile text
  lines); every later check counts the lines changed (additions + deletions) since the last
  measured commit of that repository, which is the push's compare for a push-triggered check.
- ``fix``: recorded when a Fix it request starts (``record_fix``). A fix that failed on Ari's
  side does not use up the allowance (``fixes_used`` skips failed fix requests).

The unique key makes every recording idempotent: a retried job, a reused assessment or a
second click never counts twice.

**Limits** are enforced only while the ``usage_limits`` feature flag is on
(``FEATURE_FLAGS=usage_limits``); usage is always recorded so the meter works with it off.
There is no billing: "Buy more lines or upgrade" is advice, nothing here charges money.

**Plan changes** are operator-only: ``python -m backend.usage set-plan <org_id> <plan>``.
"""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Literal

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection

from backend.db import (
    assessments,
    fix_requests,
    organizations,
    projects,
    repositories,
    transaction,
    usage_events,
)
from backend.settings import get_settings
from shared.base import utcnow
from shared.ids import ulid

log = logging.getLogger(__name__)

PlanName = Literal["free", "starter", "pro", "team"]
Kind = Literal["check", "fix"]
FLAG = "usage_limits"
GIT_TIMEOUT_S = 60


@dataclass(frozen=True)
class Plan:
    name: PlanName
    label: str
    apps: int
    # None: the plan has no monthly line allowance (Free: one full check instead).
    lines_per_month: int | None
    # None: unlimited checks (paid plans are metered by lines).
    checks: int | None
    fixes: int
    # "month": allowances reset each UTC calendar month; "ever": a one-off allowance.
    period: Literal["month", "ever"]


PLANS: dict[str, Plan] = {
    "free": Plan("free", "Free", apps=1, lines_per_month=None, checks=1, fixes=1, period="ever"),
    "starter": Plan(
        "starter", "Starter", apps=1, lines_per_month=100_000, checks=None, fixes=10, period="month"
    ),
    "pro": Plan(
        "pro", "Pro", apps=3, lines_per_month=500_000, checks=None, fixes=40, period="month"
    ),
    "team": Plan(
        "team", "Team", apps=10, lines_per_month=2_000_000, checks=None, fixes=150, period="month"
    ),
}
DEFAULT_PLAN: PlanName = "free"

# Not the customer's own source: dependencies, build output, lockfiles, minified bundles.
VENDORED_DIRS = frozenset(
    {
        "node_modules",
        "vendor",
        "vendors",
        "third_party",
        "third-party",
        "bower_components",
        "jspm_packages",
        "dist",
        "build",
        ".next",
        ".nuxt",
        ".svelte-kit",
        ".venv",
        "venv",
        "__pycache__",
        ".git",
        "Pods",
        "coverage",
    }
)
LOCKFILES = frozenset(
    {
        "package-lock.json",
        "npm-shrinkwrap.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "bun.lockb",
        "bun.lock",
        "poetry.lock",
        "Pipfile.lock",
        "uv.lock",
        "pdm.lock",
        "Cargo.lock",
        "Gemfile.lock",
        "composer.lock",
        "go.sum",
        "mix.lock",
        "pubspec.lock",
        "Podfile.lock",
        "packages.lock.json",
        "flake.lock",
    }
)
GENERATED_SUFFIXES = (".min.js", ".min.css", ".map", ".lock")


class OverAllowance(Exception):
    """A new check or fix is outside the plan's allowance; the message is for the owner."""

    def __init__(self, message: str, details: dict[str, Any]) -> None:
        super().__init__(message)
        self.details = details


@dataclass(frozen=True)
class Decision:
    allowed: bool
    message: str
    reason: str = "ok"


# --------------------------------------------------------------------------- helpers


def period_of(now: datetime) -> date:
    """First day of the UTC calendar month ``now`` falls in."""
    return date(now.year, now.month, 1)


def limits_enforced() -> bool:
    return get_settings().feature_enabled(FLAG)


def counts_as_source(path: str) -> bool:
    """True for the customer's own source; False for vendored code, lockfiles and bundles."""
    p = PurePosixPath(path)
    if any(part in VENDORED_DIRS for part in p.parts[:-1]):
        return False
    return p.name not in LOCKFILES and not p.name.endswith(GENERATED_SUFFIXES)


def org_plan(conn: Connection, org_id: str) -> Plan:
    name = conn.execute(
        sa.select(organizations.c.plan).where(organizations.c.id == org_id)
    ).scalar_one_or_none()
    return PLANS.get(str(name or DEFAULT_PLAN), PLANS[DEFAULT_PLAN])


def _org_of_project(conn: Connection, project_id: str) -> str:
    return str(
        conn.execute(sa.select(projects.c.org_id).where(projects.c.id == project_id)).scalar_one()
    )


def set_plan(conn: Connection, org_id: str, plan: str) -> None:
    """Operator only (``python -m backend.usage set-plan``); no user-facing route calls this."""
    if plan not in PLANS:
        raise ValueError(f"unknown plan {plan!r}; one of {', '.join(PLANS)}")
    from backend import audit
    from shared.audit import ActorType

    updated = conn.execute(
        sa.update(organizations).where(organizations.c.id == org_id).values(plan=plan)
    ).rowcount
    if not updated:
        raise ValueError(f"organization {org_id} not found")
    audit.record(
        conn,
        org_id=org_id,
        actor_type=ActorType.system,
        actor_id="operator",
        action="organization.plan_set",
        subject_type="organization",
        subject_id=org_id,
        details={"plan": plan},
    )


# --------------------------------------------------------------------------- recording


def _record(
    conn: Connection,
    *,
    kind: Kind,
    ref_id: str,
    project_id: str,
    repo_id: str | None,
    commit_sha: str | None,
    basis: str,
    now: datetime | None,
) -> bool:
    """Insert the event once. Returns False when it was already recorded."""
    at = now or utcnow()
    row = conn.execute(
        pg_insert(usage_events)
        .values(
            id=f"use_{ulid()}",
            org_id=_org_of_project(conn, project_id),
            period=period_of(at),
            kind=kind,
            ref_id=ref_id,
            project_id=project_id,
            repo_id=repo_id,
            commit_sha=commit_sha or None,
            basis=basis,
            created_at=at,
        )
        .on_conflict_do_nothing(constraint="uq_usage_events_kind_ref")
        .returning(usage_events.c.id)
    ).first()
    return row is not None


def record_check(
    conn: Connection,
    *,
    assessment_id: str,
    project_id: str,
    repo_id: str,
    commit_sha: str,
    now: datetime | None = None,
) -> bool:
    """Count a check when its assessment is created; its lines are measured by the worker."""
    return _record(
        conn,
        kind="check",
        ref_id=assessment_id,
        project_id=project_id,
        repo_id=repo_id,
        commit_sha=commit_sha,
        basis="pending",
        now=now,
    )


def record_fix(
    conn: Connection,
    *,
    fix_id: str,
    project_id: str,
    repo_id: str,
    now: datetime | None = None,
) -> bool:
    return _record(
        conn,
        kind="fix",
        ref_id=fix_id,
        project_id=project_id,
        repo_id=repo_id,
        commit_sha=None,
        basis="none",
        now=now,
    )


# --------------------------------------------------------------------------- measuring lines


def _binding(repo_id: str) -> tuple[Path, str] | None:
    """The operator binding (bare clone or local checkout) and subdir for ``repo_id``."""
    path = get_settings().repository_bindings_file
    if path is None or not path.is_file():
        return None
    entries = json.loads(path.read_text(encoding="utf-8") or "[]")
    entry = next((e for e in entries if e.get("repo_id") == repo_id), None)
    if entry is None:
        return None
    return Path(str(entry["local_path"])), str(entry.get("subdir", "")).strip("/.")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=True,
        text=True,
        timeout=GIT_TIMEOUT_S,
    ).stdout


def _has_commit(repo: Path, sha: str) -> bool:
    try:
        _git(repo, "cat-file", "-e", f"{sha}^{{commit}}")
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return False
    return True


def repository_lines(repo: Path, sha: str, subdir: str = "") -> int:
    """Text lines in the repository at ``sha``, skipping vendored code, lockfiles and binaries."""
    spec = [subdir] if subdir else ["."]
    # `git grep -c ''` counts every line of every text file (-I skips binaries) in the tree.
    out = _git(repo, "grep", "-I", "-c", "--no-color", "-e", "", sha, "--", *spec)
    total = 0
    prefix = f"{sha}:"
    for line in out.splitlines():
        rest = line.removeprefix(prefix)
        path, _, count = rest.rpartition(":")
        if path and count.isdigit() and counts_as_source(path):
            total += int(count)
    return total


def changed_lines(repo: Path, base: str, head: str, subdir: str = "") -> int:
    """Additions + deletions from ``base`` to ``head`` (the push's compare), source files only."""
    spec = [subdir] if subdir else ["."]
    out = _git(repo, "diff", "--numstat", "--no-renames", base, head, "--", *spec)
    total = 0
    for line in out.splitlines():
        added, deleted, path = (line.split("\t", 2) + ["", "", ""])[:3]
        # Binary files show "-"; they are not lines.
        if added.isdigit() and deleted.isdigit() and counts_as_source(path):
            total += int(added) + int(deleted)
    return total


def measure_check(assessment_id: str) -> dict[str, Any]:
    """Fill in the lines of a recorded check, once. Never raises: metering must not fail a check.

    Called by the worker right after the repository is fetched at the assessed commit."""
    try:
        return _measure(assessment_id)
    except Exception:  # pragma: no cover - defensive: metering never breaks an assessment
        log.exception("usage: measuring %s failed", assessment_id)
        return {"basis": "error"}


def _measure(assessment_id: str) -> dict[str, Any]:
    with transaction() as conn:
        row = (
            conn.execute(
                sa.select(usage_events)
                .where(usage_events.c.kind == "check", usage_events.c.ref_id == assessment_id)
                .with_for_update()
            )
            .mappings()
            .first()
        )
        if row is None or row["basis"] != "pending":
            return {"basis": row["basis"] if row else "unrecorded", "noop": True}
        repo_id, head = row["repo_id"], row["commit_sha"]
        # One measurement per repository at a time, so two first checks cannot both count the
        # whole repository.
        conn.execute(sa.select(sa.func.pg_advisory_xact_lock(sa.func.hashtext(f"usage:{repo_id}"))))
        base = conn.execute(
            sa.select(usage_events.c.commit_sha)
            .where(
                usage_events.c.kind == "check",
                usage_events.c.repo_id == repo_id,
                usage_events.c.basis.in_(("full", "changed")),
                usage_events.c.id != row["id"],
                usage_events.c.commit_sha.is_not(None),
            )
            .order_by(usage_events.c.measured_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        bound = _binding(str(repo_id)) if repo_id else None
        lines, basis = 0, "unmeasured"
        if bound is not None and head and _has_commit(bound[0], head):
            repo, subdir = bound
            try:
                if base is None:
                    lines, basis = repository_lines(repo, head, subdir), "full"
                elif _has_commit(repo, base):
                    lines, basis = changed_lines(repo, base, head, subdir), "changed"
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
                log.warning("usage: could not count lines for %s: %s", assessment_id, exc)
                lines, basis = 0, "unmeasured"
        conn.execute(
            sa.update(usage_events)
            .where(usage_events.c.id == row["id"])
            .values(lines=lines, basis=basis, measured_at=utcnow())
        )
    log.info("usage.check_measured assessment=%s basis=%s lines=%d", assessment_id, basis, lines)
    return {"basis": basis, "lines": lines}


# --------------------------------------------------------------------------- reading usage


@dataclass(frozen=True)
class Usage:
    org_id: str
    plan: Plan
    period: date
    lines_used: int
    checks_used: int
    checks_measuring: int
    fixes_used: int
    apps_used: int


def _window(plan: Plan, period: date) -> list[Any]:
    return [] if plan.period == "ever" else [usage_events.c.period == period]


def current(conn: Connection, org_id: str, now: datetime | None = None) -> Usage:
    plan = org_plan(conn, org_id)
    period = period_of(now or utcnow())
    base = [usage_events.c.org_id == org_id, *_window(plan, period)]
    lines, measuring = conn.execute(
        sa.select(
            sa.func.coalesce(sa.func.sum(usage_events.c.lines), 0),
            sa.func.count().filter(usage_events.c.basis == "pending"),
        ).where(*base, usage_events.c.kind == "check")
    ).one()
    # A check that failed or was cancelled before finishing does not use up a check
    # allowance (its lines, if any were measured, still show on the meter).
    checks = conn.execute(
        sa.select(sa.func.count())
        .select_from(usage_events.outerjoin(assessments, assessments.c.id == usage_events.c.ref_id))
        .where(
            *base,
            usage_events.c.kind == "check",
            sa.func.coalesce(assessments.c.state, "").notin_(("FAILED", "CANCELLED")),
        )
    ).scalar_one()
    # A fix that failed on Ari's side does not use up the allowance.
    fixes = conn.execute(
        sa.select(sa.func.count())
        .select_from(
            usage_events.outerjoin(fix_requests, fix_requests.c.id == usage_events.c.ref_id)
        )
        .where(
            *base,
            usage_events.c.kind == "fix",
            sa.func.coalesce(fix_requests.c.state, "") != "failed",
        )
    ).scalar_one()
    apps = conn.execute(
        sa.select(sa.func.count())
        .select_from(repositories.join(projects, projects.c.id == repositories.c.project_id))
        .where(projects.c.org_id == org_id, repositories.c.disconnected_at.is_(None))
    ).scalar_one()
    return Usage(
        org_id=org_id,
        plan=plan,
        period=period,
        lines_used=int(lines),
        checks_used=int(checks),
        checks_measuring=int(measuring),
        fixes_used=int(fixes),
        apps_used=int(apps),
    )


def _app_allowed(conn: Connection, org_id: str, repo_id: str, plan: Plan) -> bool:
    """The plan covers the organization's first ``plan.apps`` connected repositories."""
    covered = conn.execute(
        sa.select(repositories.c.id)
        .join(projects, projects.c.id == repositories.c.project_id)
        .where(projects.c.org_id == org_id, repositories.c.disconnected_at.is_(None))
        .order_by(repositories.c.created_at.asc(), repositories.c.id.asc())
        .limit(plan.apps)
    ).scalars()
    return repo_id in set(covered)


def _n(value: int) -> str:
    return f"{value:,}"


def _plural(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


def decide(
    conn: Connection,
    org_id: str,
    kind: Kind,
    *,
    repo_id: str | None = None,
    now: datetime | None = None,
) -> Decision:
    """Whether a new check or fix is within the plan's allowance, in plain words."""
    u = current(conn, org_id, now)
    plan = u.plan
    this = "this month" if plan.period == "month" else "on the Free plan"
    if kind == "check":
        if repo_id is not None and not _app_allowed(conn, org_id, repo_id, plan):
            return Decision(
                False,
                f"Your {plan.label} plan covers {plan.apps} {_plural(plan.apps, 'app', 'apps')}. "
                "Disconnect one or upgrade to check this app.",
                "apps",
            )
        if plan.checks is not None and u.checks_used >= plan.checks:
            what = "your free full check" if plan.checks == 1 else f"your {plan.checks} checks"
            return Decision(False, f"You've used {what}. Upgrade to keep checking.", "checks")
        if plan.lines_per_month is not None and u.lines_used >= plan.lines_per_month:
            return Decision(
                False,
                f"You've used your {_n(plan.lines_per_month)} lines this month. "
                "Buy more lines or upgrade.",
                "lines",
            )
        left = (
            f"{_n(plan.lines_per_month - u.lines_used)} lines left this month"
            if plan.lines_per_month is not None
            else f"{_n(max(0, (plan.checks or 0) - u.checks_used))} free check left"
        )
        return Decision(True, f"Within your {plan.label} plan: {left}.")
    if u.fixes_used >= plan.fixes:
        what = (
            "your free proven fix"
            if plan.period == "ever" and plan.fixes == 1
            else f"your {_n(plan.fixes)} proven {_plural(plan.fixes, 'fix', 'fixes')} {this}"
        )
        return Decision(False, f"You've used {what}. Buy more fixes or upgrade.", "fixes")
    fixes_left = plan.fixes - u.fixes_used
    return Decision(
        True,
        f"Within your {plan.label} plan: {fixes_left} proven {_plural(fixes_left, 'fix', 'fixes')} left {this}.",
    )


def require_allowance(
    conn: Connection,
    org_id: str,
    kind: Kind,
    *,
    repo_id: str | None = None,
    now: datetime | None = None,
) -> None:
    """Raise ``OverAllowance`` when limits are on and the plan has no room. No-op with the flag off."""
    if not limits_enforced():
        return
    d = decide(conn, org_id, kind, repo_id=repo_id, now=now)
    if not d.allowed:
        plan = org_plan(conn, org_id)
        raise OverAllowance(d.message, {"reason": d.reason, "plan": plan.name, "kind": kind})


def summary(conn: Connection, org_id: str, now: datetime | None = None) -> dict[str, Any]:
    """GET /api/v1/usage body (shared.api.UsageSummary)."""
    u = current(conn, org_id, now)
    p = u.plan
    check = decide(conn, org_id, "check", now=now)
    fix = decide(conn, org_id, "fix", now=now)
    blocked = " ".join(d.message for d in (check, fix) if not d.allowed) or None
    return {
        "org_id": org_id,
        "plan": p.name,
        "plan_label": p.label,
        "period": p.period,
        "month": u.period.strftime("%Y-%m"),
        "lines_used": u.lines_used,
        "lines_allowed": p.lines_per_month,
        "checks_used": u.checks_used,
        "checks_allowed": p.checks,
        "checks_measuring": u.checks_measuring,
        "fixes_used": u.fixes_used,
        "fixes_allowed": p.fixes,
        "apps_used": u.apps_used,
        "apps_allowed": p.apps,
        "limits_enforced": limits_enforced(),
        "message": blocked,
    }


# --------------------------------------------------------------------------- operator command


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.usage", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("set-plan", help="set an organization's plan (operator only)")
    sp.add_argument("org_id")
    sp.add_argument("plan", choices=sorted(PLANS))
    show = sub.add_parser("show", help="print an organization's usage this month")
    show.add_argument("org_id")
    args = parser.parse_args(argv)
    with transaction() as conn:
        if args.cmd == "set-plan":
            set_plan(conn, args.org_id, args.plan)
            print(f"{args.org_id}: plan set to {args.plan}")
        else:
            print(json.dumps(summary(conn, args.org_id), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
