"""Problems and "Fix it": the product path from a finding to a proven fix in a pull request.

**Stable keys.** Every finding gets a key from its repository, title and the symbol its first
piece of evidence names (``finding_key``). The same problem found again on a later commit has
the same key, so a re-check can say *still open* (the newest finished check of that repository
found the key again) or *fixed* (a newer finished check did not).

**Fix it** (``request_fix`` then the ``fix_request`` job), for the database problems Ari can fix
itself (row-level security off, an always-true write policy):

1. extract the repository at the assessed commit;
2. draft the migration (``supabase_fix.draft_*``);
3. prove it on a throwaway database made on ``FIX_PROOF_DATABASE_URL``, an isolated Postgres the
   operator provides only for this. The guard compares server identities (not URL text) with
   Ari's own databases and, outside dev/test, refuses loopback and unix sockets. The
   repository's SQL runs as a throwaway login role (no superuser, createrole, createdb,
   bypassrls) that owns only that database, under a wall-clock watchdog that terminates its
   sessions from outside; database and role are always dropped, and the maintenance sweep
   drops leftovers. Without the setting, the fix is drafted and shown, and no PR is opened;
4. open one pull request through the GitHub App, on a branch named after the problem's key and
   a hash of the proven files. A retried job, a second click or a second request reuses that
   branch and PR, and a branch that holds anything but the proven files fails closed.

A request whose job gave up, timed out or whose worker died is marked failed (``_abandoned``),
so the owner can ask again; a run that outlives its request stops at its next step.

Each step has a timeout; transient GitHub errors are retried by the queue; every other failure
ends the request with a sentence the owner can act on.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import os
import re
import secrets
import shutil
import socket
import subprocess
import tarfile
import tempfile
import threading
import time
from collections.abc import Callable
from datetime import timedelta
from functools import partial
from pathlib import Path
from typing import Any

import httpx
import sqlalchemy as sa
from sqlalchemy import Connection
from sqlalchemy.dialects.postgresql import insert as pg_insert

from backend import audit, jobs
from backend.db import (
    agent_runs,
    approvals,
    assessments,
    authorized_scopes,
    finding_records,
    findings,
    fix_requests,
    monitoring_events,
    reassessment_requests,
    repositories,
    transaction,
)
from backend.db import jobs as jobs_table
from backend.services import project_org
from backend.settings import get_settings
from backend.worker import JobCancelled, JobContext, PermanentJobError, handler
from shared.audit import ActorType
from shared.base import utcnow
from shared.errors import ErrorCode
from shared.ids import ulid

log = logging.getLogger(__name__)

FIXABLE = ("rls_disabled", "policy_allows_all")
_KIND = re.compile(r"static check \((\w+)\)")
PROOF_TIMEOUT_MS = 20_000  # per statement, as the proof role's default
PROOF_CONNECT_TIMEOUT_S = 10
PROOF_LEFTOVER_AGE_S = 3600
API_ROLES = ("anon", "authenticated")
_PROOF_NAME = re.compile(r"^ari_proof_(r_)?([0-9a-f]{8})_[0-9a-f]{12}$")
ARCHIVE_LIMIT_BYTES = 200 * 1024 * 1024
ARCHIVE_TIMEOUT_S = 60
FIX_JOB_DEADLINE_S = 900
# A request still open this long after its last update can no longer finish: its job's
# deadline has passed (or its worker died).
STALE_AFTER_S = FIX_JOB_DEADLINE_S + 300
OPEN_STATES = ("queued", "drafting", "proving", "opening_pr")
_JOB_OVER = ("succeeded", "failed", "cancelled", "dead", "timed_out")


def _log(event: str, **fields: Any) -> None:
    log.info(
        "%s %s", event, " ".join(f"{k}={v}" for k, v in fields.items()),
        extra={"event": event, "fields": fields},
    )  # fmt: skip


class FixError(Exception):
    """A plain sentence for the owner."""


# --------------------------------------------------------------------------- keys and words


def finding_key(repo_id: str, doc: dict[str, Any]) -> str:
    evidence = (doc.get("evidence") or [{}])[0]
    raw = "|".join([repo_id, str(doc.get("title", "")), str(evidence.get("symbol") or "")])
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


# The static Supabase checks write deterministic titles; long rationales can be cut short
# before they name the check, so the title is the fallback.
_TITLE_KIND = (
    (re.compile(r"^Row-level security is off for "), "rls_disabled"),
    (re.compile(r"^A policy lets any user (change|add) rows in "), "policy_allows_all"),
    (re.compile(r"^Storage bucket '.*' looks public$"), "public_bucket"),
    (re.compile(r"service-role key is (exposed|committed)"), "service_role_in_client"),
)


def finding_kind(conn: Connection, finding_id: str) -> str | None:
    """The deterministic check that raised the finding, from its hypothesis record."""
    title = (
        conn.execute(
            sa.select(findings.c.doc["title"].astext).where(findings.c.id == finding_id)
        ).scalar_one_or_none()
        or ""
    )
    for pattern, kind in _TITLE_KIND:
        if pattern.search(title):
            return kind
    for (doc,) in conn.execute(
        sa.select(finding_records.c.doc)
        .where(finding_records.c.finding_id == finding_id)
        .where(finding_records.c.record_type == "hypothesis")
    ):
        if m := _KIND.search(str(doc.get("rationale", ""))):
            return m.group(1)
    return None


def evidence_state(status: str, outcome: str | None) -> str:
    if status == "refuted" or outcome == "refuted":
        return "refuted"
    if status in ("closed", "accepted_risk", "verified", "hardened"):
        return "closed"
    if outcome == "confirmed" and status in (
        "validated",
        "diagnosed",
        "patch_proposed",
        "patch_rejected",
    ):
        return "confirmed"
    return "unproven"


def plain_words(
    kind: str | None, doc: dict[str, Any], evidence: str = "unproven"
) -> dict[str, str]:
    subject = str((doc.get("evidence") or [{}])[0].get("symbol") or "").removeprefix("storage:")
    label, advice = {
        "rls_disabled": ("Row access", "Check row-level security and owner permissions."),
        "policy_allows_all": (
            "Write policy",
            "Check whether the policy limits changes to the row owner.",
        ),
        "public_bucket": (
            "Storage visibility",
            "Check whether this bucket is intended to be public.",
        ),
        "service_role_in_client": (
            "Possible privileged key",
            "Check the client bundle. Rotate the key if exposure is confirmed.",
        ),
    }.get(
        kind or "",
        ("Review finding", "Review the supporting records and validate the behavior in isolation."),
    )
    if evidence == "refuted":
        return {"what": "Not reproduced", "why": "The check did not confirm this issue."}
    if evidence == "closed":
        return {
            "what": "Historical finding",
            "why": "Review its disposition in the technical details.",
        }
    prefix = "Confirmed in testing" if evidence == "confirmed" else "Not proven"
    return {"what": f"{prefix} · {label}" + (f" · {subject}" if subject else ""), "why": advice}


def latest_validation_outcome() -> Any:
    return (
        sa.select(finding_records.c.doc["outcome"].astext)
        .where(
            finding_records.c.finding_id == findings.c.id,
            finding_records.c.record_type == "validation_result",
        )
        .order_by(finding_records.c.created_at.desc(), finding_records.c.id.desc())
        .limit(1)
        .scalar_subquery()
    )


def can_request(
    conn: Connection, project_id: str, repo_id: str, user_id: str, finding_id: str
) -> bool:
    return request_blocker(conn, project_id, repo_id, user_id, finding_id) is None


def request_blocker(
    conn: Connection, project_id: str, repo_id: str, user_id: str, finding_id: str
) -> str | None:
    """Manual requests belong to the original sandbox approval, never a replacement."""
    from backend.api.deps import org_role
    from backend.host import scope_problem
    from shared.scope import AuthorizedScope
    from shared.tenancy import MemberRole

    if get_settings().recommendation_only:
        return "recommendations_only"
    org = project_org(conn, project_id)
    if org_role(conn, user_id, org) is not MemberRole.owner:
        return "owner_required"
    row = conn.execute(
        sa.select(authorized_scopes.c.doc, assessments.c.id)
        .select_from(findings)
        .join(assessments, assessments.c.id == findings.c.assessment_id)
        .join(repositories, repositories.c.id == assessments.c.repo_id)
        .join(authorized_scopes, authorized_scopes.c.id == assessments.c.scope_id)
        .where(
            findings.c.id == finding_id,
            findings.c.project_id == project_id,
            assessments.c.project_id == project_id,
            repositories.c.id == repo_id,
            repositories.c.project_id == project_id,
            repositories.c.disconnected_at.is_(None),
            authorized_scopes.c.project_id == project_id,
            authorized_scopes.c.status == "active",
            authorized_scopes.c.expires_at > sa.func.now(),
        )
    ).first()
    if not row:
        return "scope_inactive"
    scope = AuthorizedScope.model_validate(row.doc)
    if scope_problem(scope, repo_id) or not scope.approved_by or not scope.approved_at:
        return "scope_inactive"
    if not any(t.repo_id == repo_id and t.kind == "sandbox_build" for t in scope.targets):
        return "sandbox_required"
    if org_role(conn, scope.approved_by, org) is not MemberRole.owner:
        return "approver_changed"
    decision = conn.scalar(
        sa.select(approvals.c.status)
        .where(
            approvals.c.project_id == project_id,
            approvals.c.subject_type == "scope",
            approvals.c.subject_id == scope.id,
        )
        .order_by(approvals.c.created_at.desc(), approvals.c.id.desc())
        .limit(1)
    )
    if decision != "approved":
        return "scope_inactive"
    if (
        conn.scalar(
            sa.select(approvals.c.id)
            .where(
                approvals.c.assessment_id == row.id,
                approvals.c.subject_type == "remediation",
                approvals.c.status != "approved",
            )
            .limit(1)
        )
        is not None
    ):
        return "remediation_unapproved"
    return None


def _check_request(
    conn: Connection, project_id: str, repo_id: str, user_id: str, finding_id: str
) -> None:
    if not can_request(conn, project_id, repo_id, user_id, finding_id):
        raise FixError(
            "Check owner access, repository connection, sandbox approval and deployment permissions."
        )
    problem = problem_for(conn, finding_id)
    if not problem or not problem["fixable"] or problem["finding_id"] != finding_id:
        raise FixError("This finding is no longer eligible. Review the latest completed check.")


# --------------------------------------------------------------------------- problems


def _fix_json(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "id": row["id"],
        "state": row["state"],
        "message": row["message"] or None,
        "proof": row["proof"],
        "files": row["files"],
        "branch": row["branch"],
        "pr_url": row["pr_url"],
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
    }


def _latest_fix(conn: Connection, repo_id: str, key: str, finding_id: str) -> dict[str, Any] | None:
    row = (
        conn.execute(
            sa.select(fix_requests)
            .where(fix_requests.c.repo_id == repo_id, fix_requests.c.finding_key == key)
            .where(fix_requests.c.finding_id == finding_id)
            .order_by(fix_requests.c.created_at.desc())
            .limit(1)
        )
        .mappings()
        .first()
    )
    if row and _abandoned(conn, row):
        # Report a stopped job without mutating anything on GET. The next POST
        # retires the old request under lock before queuing a replacement.
        return _fix_json({**row, "state": "failed", "message": ABANDONED})
    return _fix_json(row)


def problems(conn: Connection, project_id: str, repo_id: str | None = None) -> list[dict[str, Any]]:
    """One entry per problem (stable key) per repository, newest sighting first.

    ``state``: ``open`` (the newest finished check of the repository still finds it, or it has
    not been re-checked), ``fixed`` (a newer finished check no longer finds it)."""
    # Manual reviews describe a commit, not a deployed branch. For monitored reviews,
    # only accept the linked push on this repository's default branch.
    events = monitoring_events
    rr = reassessment_requests
    linked_push = (
        sa.select(events.c.id)
        .select_from(rr)
        .join(
            events,
            rr.c.doc["event_ids"].op("?")(events.c.id),
        )
        .where(
            rr.c.id == assessments.c.reassessment_request_id,
            rr.c.project_id == project_id,
            events.c.project_id == project_id,
            rr.c.repo_id == assessments.c.repo_id,
            events.c.repo_id == assessments.c.repo_id,
            rr.c.doc["head_sha"].astext == assessments.c.commit_sha,
            events.c.doc["commit_range"]["head_sha"].astext == assessments.c.commit_sha,
            events.c.doc["pr_number"].astext.is_(None),
            events.c.doc["ref"].astext.in_(
                (
                    repositories.c.default_branch,
                    sa.literal("refs/heads/") + repositories.c.default_branch,
                )
            ),
        )
        .correlate(assessments, repositories)
        .exists()
    )
    incomplete = (
        sa.select(agent_runs.c.id)
        .where(
            agent_runs.c.assessment_id == assessments.c.id,
            agent_runs.c.status.in_(("failed", "cancelled", "running", "queued")),
        )
        .exists()
    )
    # The AI reviewer can fail independently of the deterministic Supabase checks.
    # Keep positive observations from that run. Absence never clears prior evidence.
    blocking = (
        sa.select(agent_runs.c.id)
        .where(
            agent_runs.c.assessment_id == assessments.c.id,
            agent_runs.c.status != "succeeded",
            ~sa.and_(agent_runs.c.agent == "reviewer", agent_runs.c.status == "failed"),
        )
        .exists()
    )
    finished = sa.and_(
        assessments.c.state == "COMPLETED",
        assessments.c.doc["error"].astext.is_(None),
        ~assessments.c.cancel_requested,
    )
    eligible = (
        sa.select(
            assessments.c.id,
            assessments.c.repo_id,
            assessments.c.commit_sha,
            assessments.c.created_at,
            sa.and_(finished, ~incomplete).label("complete"),
            sa.and_(finished, ~blocking).label("static_available"),
        )
        .join(repositories, repositories.c.id == assessments.c.repo_id)
        .where(
            assessments.c.project_id == project_id,
            repositories.c.project_id == project_id,
            sa.or_(
                sa.and_(
                    assessments.c.trigger == "manual",
                    assessments.c.reassessment_request_id.is_(None),
                ),
                linked_push,
            ),
        )
    )
    if repo_id:
        eligible = eligible.where(assessments.c.repo_id == repo_id)
    reviews = eligible.cte("reviews")
    # Window includes reviews with zero findings. A later error never proves absence.
    window: dict[str, Any] = {
        "partition_by": reviews.c.repo_id,
        "order_by": (reviews.c.created_at.desc(), reviews.c.id.desc()),
    }
    ranked = sa.select(
        reviews,
        sa.func.first_value(reviews.c.id).over(**window).label("latest_id"),
        sa.func.first_value(reviews.c.commit_sha).over(**window).label("latest_sha"),
        sa.func.first_value(reviews.c.complete).over(**window).label("latest_complete"),
    ).cte("ranked")
    rows = conn.execute(
        sa.select(
            findings.c.id,
            findings.c.doc,
            findings.c.status,
            latest_validation_outcome().label("outcome"),
            ranked.c.repo_id,
            ranked.c.latest_id,
            ranked.c.latest_sha,
            ranked.c.latest_complete,
            ranked.c.complete,
            ranked.c.id.label("assessment_id"),
        )
        .join(ranked, ranked.c.id == findings.c.assessment_id)
        .where(
            findings.c.project_id == project_id,
            sa.or_(
                ranked.c.complete,
                sa.and_(
                    ranked.c.static_available,
                    findings.c.kind == "security",
                    findings.c.status == "hypothesis",
                ),
            ),
        )
        .order_by(
            ranked.c.created_at.desc(),
            ranked.c.id.desc(),
            findings.c.created_at.desc(),
            findings.c.id.desc(),
        )
    ).mappings()
    seen: set[tuple[str, str]] = set()
    out: list[dict[str, Any]] = []
    for r in rows:
        key = finding_key(r["repo_id"], r["doc"])
        if (r["repo_id"], key) in seen:
            continue
        kind = finding_kind(conn, r["id"])
        if not r["complete"] and (
            kind
            not in ("rls_disabled", "policy_allows_all", "public_bucket", "service_role_in_client")
            or r["outcome"] is not None
        ):
            continue
        seen.add((r["repo_id"], key))
        evidence = evidence_state(r["status"], r["outcome"])
        if evidence in ("refuted", "closed"):
            continue
        current = r["latest_id"] == r["assessment_id"]
        still = current or not r["latest_complete"]
        out.append(
            {
                "key": key,
                "finding_id": r["id"],
                "repo_id": r["repo_id"],
                "title": r["doc"].get("title"),
                "kind": kind,
                "severity": (r["doc"].get("severity") or {}).get("level"),
                "evidence_state": evidence,
                "incomplete_review": not r["latest_complete"],
                "previous_observation": not current,
                **plain_words(kind, r["doc"], evidence),
                "state": "open" if still else "fixed",
                "fixed_in": None
                if still
                else {"assessment_id": r["latest_id"], "commit_sha": r["latest_sha"]},
                "fixable": current
                and kind in FIXABLE
                and r["doc"].get("kind") == "security"
                and (
                    evidence == "confirmed"
                    or (r["status"] == "hypothesis" and r["outcome"] is None)
                ),
                "fix": _latest_fix(conn, r["repo_id"], key, r["id"]),
            }
        )
    out.sort(key=lambda p: (p["state"] != "open", not p["fixable"]))
    return out


def problem_for(conn: Connection, finding_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        sa.select(findings.c.project_id, assessments.c.repo_id)
        .join(assessments, assessments.c.id == findings.c.assessment_id)
        .where(findings.c.id == finding_id)
    ).first()
    if row is None:
        return None
    doc, status, outcome = conn.execute(
        sa.select(findings.c.doc, findings.c.status, latest_validation_outcome()).where(
            findings.c.id == finding_id
        )
    ).one()
    for item in problems(conn, row.project_id, row.repo_id):
        if item["finding_id"] == finding_id:
            return item
    # Never borrow a newer sighting's evidence or action for an older detail page.
    kind = finding_kind(conn, finding_id)
    evidence = evidence_state(status, outcome)
    return {
        "key": finding_key(row.repo_id, doc),
        "finding_id": finding_id,
        "repo_id": row.repo_id,
        "title": doc.get("title"),
        "kind": kind,
        "severity": (doc.get("severity") or {}).get("level"),
        "evidence_state": evidence,
        **plain_words(kind, doc, evidence),
        "state": "open",
        "fixed_in": None,
        "fixable": False,
        "fix": None,
    }


# --------------------------------------------------------------------------- Fix it


ABANDONED = "Ari stopped working on this fix before it finished. Retry the candidate test."


def _open_request(conn: Connection, repo_id: str, key: str) -> Any:
    return (
        conn.execute(
            sa.select(fix_requests)
            .where(fix_requests.c.repo_id == repo_id)
            .where(fix_requests.c.finding_key == key)
            .where(fix_requests.c.state != "failed")
            .with_for_update()
        )
        .mappings()
        .first()
    )


def _abandoned(conn: Connection, fix: Any) -> bool:
    """An in-progress request that can no longer finish: untouched past its job's deadline,
    or its newest job is over (retries exhausted, timed out, cancelled, worker crash)."""
    if fix["state"] not in OPEN_STATES:
        return False
    if fix["updated_at"] < utcnow() - timedelta(seconds=STALE_AFTER_S):
        return True
    status = conn.execute(
        sa.select(jobs_table.c.status)
        .where(jobs_table.c.kind == "fix_request")
        .where(jobs_table.c.payload["fix_id"].astext == fix["id"])
        .order_by(jobs_table.c.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    return status in _JOB_OVER


def request_fix(conn: Connection, finding_id: str, user_id: str) -> dict[str, Any]:
    row = (
        conn.execute(
            sa.select(findings.c.doc, findings.c.project_id, assessments.c.repo_id)
            .join(assessments, assessments.c.id == findings.c.assessment_id)
            .where(findings.c.id == finding_id)
        )
        .mappings()
        .first()
    )
    if row is None:
        raise FixError("That problem no longer exists.")
    kind = finding_kind(conn, finding_id)
    if kind not in FIXABLE:
        raise FixError("Ari can't write this fix itself yet. The details explain what to change.")
    _check_request(conn, row["project_id"], row["repo_id"], user_id, finding_id)
    key = finding_key(row["repo_id"], row["doc"])
    existing = _open_request(conn, row["repo_id"], key)
    if existing is not None and _abandoned(conn, existing):
        # The job gave up, timed out or its worker died: say so, and let the owner ask again.
        conn.execute(
            sa.update(fix_requests)
            .where(fix_requests.c.id == existing["id"], fix_requests.c.state == existing["state"])
            .values(state="failed", message=ABANDONED, updated_at=utcnow())
        )
        _log("fix.abandoned", fix_id=existing["id"], state=existing["state"])
        existing = _open_request(conn, row["repo_id"], key)
    if existing is not None and existing["finding_id"] != finding_id:
        if existing["state"] not in ("drafted", "proven") or existing["pr_url"]:
            raise FixError(
                "A previous review has a request for this item. Check that request before retrying."
            )
        # Retire only unpublished candidates. Preserve their evidence on the original
        # finding, and give the new review its own request and job identity.
        conn.execute(
            sa.update(fix_requests)
            .where(fix_requests.c.id == existing["id"])
            .values(
                state="failed",
                message="A newer review replaced this candidate before publication.",
                updated_at=utcnow(),
            )
        )
        existing = None
    if existing is not None and existing["state"] not in ("drafted", "proven"):
        # idempotent: a second click returns the request in progress or the PR it opened
        return _fix_json(existing)  # type: ignore[return-value]
    run = "0"
    if existing is not None:
        # Drafted or proven without a PR: the owner may have connected the App since. Run the
        # same request again; it keeps its key, so it still can only ever open one PR.
        fix_id = existing["id"]
        # The locked request serializes concurrent clicks. Distinct retries may
        # finish in one second, so wall-clock seconds cannot identify an attempt.
        run = str(ulid())
        conn.execute(
            sa.update(fix_requests)
            .where(fix_requests.c.id == fix_id)
            .values(
                state="queued",
                proof=sa.null(),
                files=sa.null(),
                branch=None,
                requested_by=user_id,
                message="Waiting for a worker.",
                updated_at=utcnow(),
            )
        )
    else:
        fix_id = f"fix_{ulid()}"
        # Two first clicks at once: the partial unique index lets one insert win; the other
        # waits for it to commit and returns the winner's request.
        inserted = conn.execute(
            pg_insert(fix_requests)
            .values(
                id=fix_id,
                project_id=row["project_id"],
                repo_id=row["repo_id"],
                finding_id=finding_id,
                finding_key=key,
                requested_by=user_id,
                message="Waiting for a worker.",
            )
            .on_conflict_do_nothing(
                index_elements=["repo_id", "finding_key"],
                index_where=sa.text("state <> 'failed'"),
            )
            .returning(fix_requests.c.id)
        ).first()
        if inserted is None:
            winner = _open_request(conn, row["repo_id"], key)
            if winner is None:  # pragma: no cover - the winner failed between the two statements
                raise FixError("Another Fix it request just ended. Press Fix it again.")
            if winner["finding_id"] != finding_id:
                raise FixError(
                    "A different review has a request for this item. Refresh the review."
                )
            return _fix_json(winner)  # type: ignore[return-value]
    jobs.enqueue(
        conn,
        "fix_request",
        {"fix_id": fix_id, "project_id": row["project_id"]},
        dedupe_key=f"fix-request:{fix_id}:{run}",
        priority=90,
        max_attempts=3,
        deadline_s=FIX_JOB_DEADLINE_S,
        project_id=row["project_id"],
    )
    audit.record(
        conn,
        org_id=project_org(conn, row["project_id"]),
        project_id=row["project_id"],
        actor_type=ActorType.user,
        actor_id=user_id,
        action="fix.requested",
        subject_type="finding",
        subject_id=finding_id,
        details={"fix_id": fix_id, "kind": kind},
    )
    _log("fix.requested", fix_id=fix_id, finding_id=finding_id, kind=kind)
    return _fix_json(
        conn.execute(sa.select(fix_requests).where(fix_requests.c.id == fix_id)).mappings().one()
    )  # type: ignore[return-value]


class _Superseded(Exception):
    """The request was marked failed (abandoned) while this run was still going."""


def _check_attempt(conn: Connection, ctx: JobContext | None) -> None:
    if ctx is None:
        return
    ctx.check_cancelled()
    job = ctx.job
    current = conn.execute(
        sa.select(jobs_table.c.lease_expires_at, jobs_table.c.deadline_at)
        .where(
            jobs_table.c.id == job.id,
            jobs_table.c.status == "running",
            jobs_table.c.lease_owner == ctx.owner,
            jobs_table.c.attempts == job.attempts,
            ~jobs_table.c.cancel_requested,
        )
        .with_for_update()
    ).first()
    # now() is frozen at transaction start, before a potentially long lock wait.
    now = conn.scalar(sa.select(sa.func.clock_timestamp()))
    if (
        current is None
        or current.lease_expires_at is None
        or current.lease_expires_at <= now
        or (current.deadline_at is not None and current.deadline_at <= now)
    ):
        raise JobCancelled("Repair job is no longer active")


def _set(
    fix_id: str, state: str, message: str, *, ctx: JobContext | None = None, **values: Any
) -> None:
    """Move the request on, unless it has already failed: a run that outlived its request
    (marked abandoned, then asked for again) must stop, not race the new one."""
    with transaction() as conn:
        _check_attempt(conn, ctx)
        moved = conn.execute(
            sa.update(fix_requests)
            .where(fix_requests.c.id == fix_id, fix_requests.c.state != "failed")
            .values(state=state, message=message[:1000], updated_at=utcnow(), **values)
        ).rowcount
    if not moved and state != "failed":
        raise _Superseded(fix_id)
    _log("fix.state", fix_id=fix_id, state=state)


def _archive_to(args: list[str], buf: Any, commit_sha: str) -> None:
    """Stream ``git archive`` into ``buf``, never more than ARCHIVE_LIMIT_BYTES."""
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    timer = threading.Timer(ARCHIVE_TIMEOUT_S, proc.kill)
    timer.start()
    size, too_big = 0, False
    try:
        assert proc.stdout is not None
        while chunk := proc.stdout.read(1 << 20):
            size += len(chunk)
            if size > ARCHIVE_LIMIT_BYTES:
                too_big = True
                proc.kill()
                break
            buf.write(chunk)
    finally:
        timer.cancel()
        if proc.stdout is not None:
            proc.stdout.close()
        code = proc.wait()
    if too_big:
        raise FixError(
            f"This repository is larger than the {ARCHIVE_LIMIT_BYTES // (1024 * 1024)} MB Ari "
            "reads to make a fix, so Ari did not try."
        )
    if code != 0:
        raise FixError(f"Ari could not read commit {commit_sha[:12]} of this repository.")


def _extract(repo_id: str, commit_sha: str, dest: Path) -> None:
    """The repository at ``commit_sha``, as files, from the operator's bindings."""
    from backend import checkouts

    try:
        checkouts.ensure_checkout(repo_id, commit_sha)
    except checkouts.CheckoutError as exc:
        raise FixError(f"Ari could not fetch commit {commit_sha[:12]} from GitHub: {exc}") from exc
    s = get_settings()
    bindings = s.repository_bindings_file
    entries = json.loads(bindings.read_text() or "[]") if bindings and bindings.is_file() else []
    entry = next((e for e in entries if e.get("repo_id") == repo_id), None)
    if entry is None:
        # Dev and test only, like the scan itself: the directory the scan read.
        target = os.environ.get("SECURITY_AGENTS_TARGET_DIR")
        if target and s.app_env in ("development", "test"):
            shutil.copytree(target, dest, dirs_exist_ok=True)
            return
        raise FixError("Ari has no copy of this repository to work from.")
    subdir = str(entry.get("subdir", "")).strip("/.")
    args = ["git", "-C", str(entry["local_path"]), "archive", "--format=tar", commit_sha]
    if subdir:
        args.append(subdir)
    with tempfile.TemporaryFile(prefix="ari-fix-archive-") as buf:
        _archive_to(args, buf, commit_sha)
        buf.seek(0)
        with tarfile.open(fileobj=buf) as archive:
            archive.extractall(dest, filter="data")
    if subdir:
        inner = dest / subdir
        for child in inner.iterdir():
            child.rename(dest / child.name)


# --------------------------------------------------------------------------- proof server
#
# Safety boundary in code (docs/15_SECURITY_BOUNDARIES.md): a repository's migrations are
# untrusted SQL. They run only on the isolated proof server, never on Ari's own server, as a
# throwaway login role that owns nothing but one throwaway database, with a wall-clock limit
# enforced from outside its session.

_GUARD_LOCK = threading.Lock()
_GUARD_CACHE: dict[tuple[str, ...], str] = {}


def _libpq(url: str, **values: Any) -> str:
    """A libpq/psycopg connection string for a SQLAlchemy-style URL."""
    from sqlalchemy.engine import make_url

    return (
        make_url(url).set(drivername="postgresql", **values).render_as_string(hide_password=False)
    )


def _connect(url: str, **values: Any) -> Any:
    import psycopg

    return psycopg.connect(
        _libpq(url, **values), autocommit=True, connect_timeout=PROOF_CONNECT_TIMEOUT_S
    )


def _hosts(url: str) -> list[str]:
    """Every host the URL can reach: the host part plus libpq's host/hostaddr query values."""
    from sqlalchemy.engine import make_url

    u = make_url(url)
    raw: list[str] = [u.host] if u.host else []
    for name in ("host", "hostaddr"):
        value = u.query.get(name)
        if value:
            raw += [value] if isinstance(value, str) else list(value)
    return [h.strip() for item in raw for h in item.split(",") if h.strip()]


def _local_reason(url: str) -> str | None:
    """Why the URL points at this machine (loopback or a unix socket), or None."""
    hosts = _hosts(url)
    if not hosts:
        return "it has no host, so it reaches a local unix socket"
    for host in hosts:
        h = host.strip("[]").lower()
        if h.startswith(("/", "@")):
            return "it reaches a local unix socket"
        if h == "localhost" or h.endswith(".localhost"):
            return "it points at this machine (localhost)"
        try:
            ip = ipaddress.ip_address(h)
        except ValueError:
            ip = None
        if ip is not None:
            if ip.is_loopback or ip.is_unspecified:
                return "it points at this machine (a loopback address)"
            continue
        try:
            infos = socket.getaddrinfo(h, None)
        except (OSError, UnicodeError):
            continue  # unresolvable: the connection will fail on its own
        for info in infos:
            addr = ipaddress.ip_address(str(info[4][0]).split("%", 1)[0])
            if addr.is_loopback or addr.is_unspecified:
                return f"{host} resolves to this machine"
    return None


def _server_identity(url: str) -> dict[str, Any]:
    """What identifies the Postgres server behind ``url``: its cluster system identifier, or,
    where that is not readable, the address, port and data directory it reports."""
    import psycopg

    out: dict[str, Any] = {"sysid": None, "addr": None, "port": None, "datadir": None}
    with _connect(url) as c:
        try:
            out["sysid"] = c.execute(
                "select system_identifier::text from pg_control_system()"
            ).fetchone()[0]
        except psycopg.Error:
            pass
        addr, port = c.execute("select inet_server_addr()::text, inet_server_port()").fetchone()
        out["addr"] = addr.split("/", 1)[0] if addr else None
        out["port"] = port
        try:
            out["datadir"] = c.execute("select current_setting('data_directory')").fetchone()[0]
        except psycopg.Error:
            pass
    return out


def _same_server(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Conservative: without both system identifiers, any matching address or data directory
    (on the same port) counts as the same server."""
    if a["sysid"] and b["sysid"]:
        return bool(a["sysid"] == b["sysid"])
    if a["port"] != b["port"]:
        return False
    if a["addr"] is None and b["addr"] is None:
        return True  # both unix sockets on the same port: this machine's one server
    if a["addr"] is not None and a["addr"] == b["addr"]:
        return True
    return bool(a["datadir"] and a["datadir"] == b["datadir"])


_SAME_SERVER = (
    "This Ari server is set up to test fixes on its own database server, which it refuses to "
    "do. An operator needs to point FIX_PROOF_DATABASE_URL at a separate server."
)


def _check_proof_server(proof: str, own: list[str], strict: bool) -> None:
    """Refuse a proof server that is Ari's own (any of ``own``) and, when ``strict``, one on
    this machine. A verdict, once reached, is cached for the process."""
    key = (proof, *own, str(strict))
    with _GUARD_LOCK:
        cached = _GUARD_CACHE.get(key)
    if cached is not None:
        if cached:
            raise FixError(cached)
        return
    verdict = ""
    if strict and (reason := _local_reason(proof)):
        verdict = (
            f"This Ari server refuses to test fixes on FIX_PROOF_DATABASE_URL because {reason}. "
            "An operator needs to point it at a separate database server."
        )
    if not verdict:
        try:
            mine = _server_identity(proof)
            if strict and (mine["addr"] is None or ipaddress.ip_address(mine["addr"]).is_loopback):
                verdict = (
                    "This Ari server refuses to test fixes on FIX_PROOF_DATABASE_URL because the "
                    "connection reaches a server on this machine. An operator needs to point it "
                    "at a separate database server."
                )
            elif any(_same_server(mine, _server_identity(url)) for url in own):
                verdict = _SAME_SERVER
        except Exception as exc:  # not cached: the server may be back on the next request
            log.warning("fix proof server check failed: %s", type(exc).__name__)
            raise FixError(
                "Ari could not check its isolated database for testing fixes. Retry the candidate test "
                "later."
            ) from exc
    with _GUARD_LOCK:
        _GUARD_CACHE[key] = verdict
    if verdict:
        raise FixError(verdict)


def _proof_db() -> str | None:
    """The admin URL of the isolated proof server, after the guard, or None when unset."""
    s = get_settings()
    if s.fix_proof_database_url is None:
        return None
    url = s.fix_proof_database_url.get_secret_value()
    if s.app_env in ("development", "test"):
        return url  # local stacks prove fixes on their own throwaway server
    own = [s.database_url] + ([s.migration_database_url] if s.migration_database_url else [])
    _check_proof_server(url, own, strict=True)
    return url


def _proof_names(now: float | None = None) -> tuple[str, str]:
    """(database, role): the creation time in hex, then randomness. The sweep reads the time."""
    suffix = f"{int(now if now is not None else time.time()):08x}_{secrets.token_hex(6)}"
    return f"ari_proof_{suffix}", f"ari_proof_r_{suffix}"


def _ensure_api_roles(c: Any) -> None:
    """Supabase's ``anon`` and ``authenticated`` exist cluster-wide, as plain NOLOGIN roles
    the proof role may SET ROLE to. An existing one with any power is refused, since the proof
    role could borrow it."""
    import psycopg
    from psycopg import sql

    for name in API_ROLES:
        row = c.execute(
            "select oid, rolsuper or rolcreaterole or rolcreatedb or rolbypassrls "
            "or rolreplication from pg_roles where rolname = %s",
            (name,),
        ).fetchone()
        if row is None:
            try:
                c.execute(sql.SQL("CREATE ROLE {} NOLOGIN NOINHERIT").format(sql.Identifier(name)))
            except (psycopg.errors.DuplicateObject, psycopg.errors.UniqueViolation):
                pass  # another worker made it first
            continue
        oid, powerful = row
        member_of = c.execute(
            "select count(*) from pg_auth_members where member = %s", (oid,)
        ).fetchone()[0]
        if powerful or member_of:
            raise FixError(
                f"The isolated database for testing fixes has a '{name}' role with extra "
                "powers, so Ari will not run your migrations there. An operator needs to use a "
                "clean Postgres server for FIX_PROOF_DATABASE_URL."
            )


class _Watchdog:
    """After ``limit_s``, terminate every session of the proof role or database, from a
    separate admin connection, until the proof returns. The proof's SQL cannot undo this."""

    def __init__(self, admin: str, role: str, database: str, limit_s: float) -> None:
        self.admin, self.role, self.database, self.limit_s = admin, role, database, limit_s
        self.fired = False
        self._stop = threading.Event()
        self._conn: Any = None
        self._thread = threading.Thread(target=self._run, name="fix-proof-watchdog", daemon=True)

    def __enter__(self) -> _Watchdog:
        self._conn = _connect(self.admin)  # opened before the proof starts, so it can't fail late
        self._thread.start()
        return self

    def _run(self) -> None:
        if self._stop.wait(self.limit_s):
            return
        self.fired = True
        _log("fix.proof_timeout", database=self.database, limit_s=self.limit_s)
        while not self._stop.is_set():
            try:
                self._conn.execute(
                    "select pg_terminate_backend(pid) from pg_stat_activity "
                    "where (usename = %s or datname = %s) and pid <> pg_backend_pid()",
                    (self.role, self.database),
                )
            except Exception:
                log.warning("fix proof watchdog could not terminate %s", self.database)
            self._stop.wait(0.5)

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=10)
        self._conn.close()


def _drop_proof(admin: str, database: str | None, role: str | None) -> None:
    from psycopg import sql

    try:
        with _connect(admin) as c:
            if database:
                c.execute(
                    sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                        sql.Identifier(database)
                    )
                )
            if role:
                c.execute(
                    "select pg_terminate_backend(pid) from pg_stat_activity where usename = %s",
                    (role,),
                )
                c.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))
    except Exception:
        # The maintenance sweep (sweep_proof_leftovers) removes what is left after an hour.
        log.warning("could not drop fix proof %s / %s", database, role, exc_info=True)


def _run_proof[T](admin: str, run: Callable[[str], T]) -> T:
    """Make a throwaway login role and database on the proof server, call ``run`` with the
    role's DSN under the wall-clock limit, and always drop both."""
    import psycopg
    from psycopg import sql
    from sqlalchemy.engine import make_url

    s = get_settings()
    limit_s = float(s.fix_proof_timeout_s)
    statement_ms = int(min(PROOF_TIMEOUT_MS, limit_s * 1000))
    database, role = _proof_names()
    password = secrets.token_urlsafe(24)
    made_role = made_db = False
    ident_role, ident_db = sql.Identifier(role), sql.Identifier(database)
    try:
        with _connect(admin) as c:
            _ensure_api_roles(c)
            c.execute(
                sql.SQL(
                    "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE "
                    "NOBYPASSRLS NOINHERIT NOREPLICATION CONNECTION LIMIT 2"
                ).format(ident_role, sql.Literal(password))
            )
            made_role = True
            for name, value in (
                ("statement_timeout", statement_ms),
                ("lock_timeout", statement_ms),
                ("idle_in_transaction_session_timeout", statement_ms),
            ):
                c.execute(
                    sql.SQL("ALTER ROLE {} SET {} = {}").format(
                        ident_role, sql.SQL(name), sql.Literal(value)
                    )
                )
            # SET ROLE anon / authenticated is how the proof observes the app's two API roles.
            c.execute(
                sql.SQL("GRANT {} TO {}").format(
                    sql.SQL(", ").join(sql.Identifier(r) for r in API_ROLES), ident_role
                )
            )
            c.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(ident_db, ident_role))
            made_db = True
            c.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(ident_db))
        with _connect(admin, database=database) as c:
            # Before PostgreSQL 15 the public schema belongs to the bootstrap superuser.
            c.execute(sql.SQL("ALTER SCHEMA public OWNER TO {}").format(ident_role))
        dsn = (
            make_url(admin)
            .set(drivername="postgresql", username=role, password=password, database=database)
            .update_query_dict(
                {
                    "options": f"-cstatement_timeout={statement_ms}",
                    "connect_timeout": str(PROOF_CONNECT_TIMEOUT_S),
                }
            )
            .render_as_string(hide_password=False)
        )
        _log("fix.proof_start", database=database, limit_s=limit_s)
        with _Watchdog(admin, role, database, limit_s) as dog:
            try:
                return run(dsn)
            except psycopg.Error as exc:
                if dog.fired:
                    raise FixError(
                        f"Your migrations took longer than {limit_s:g} seconds on a fresh "
                        "database, so Ari stopped them and did not open a pull request."
                    ) from exc
                first = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
                raise FixError(
                    f"Your migrations failed on a fresh database: {first[:300]}"
                ) from exc
    finally:
        _drop_proof(admin, database if made_db else None, role if made_role else None)


def sweep_proof_leftovers(
    s: Any = None, *, dry_run: bool = False, now: float | None = None
) -> dict[str, int]:
    """Drop proof databases and roles older than an hour that a crashed worker left behind.
    Only names this module makes (``ari_proof_<hex time>_<hex>``) are touched."""
    from psycopg import sql

    s = s or get_settings()
    if s.fix_proof_database_url is None:
        return {}
    admin = s.fix_proof_database_url.get_secret_value()
    cutoff = (now if now is not None else time.time()) - PROOF_LEFTOVER_AGE_S

    def old(name: str) -> bool:
        m = _PROOF_NAME.match(name)
        return bool(m) and int(m.group(2), 16) < cutoff  # type: ignore[union-attr]

    dropped = {"fix_proof_databases": 0, "fix_proof_roles": 0}
    with _connect(admin) as c:
        dbs = [
            r[0]
            for r in c.execute("select datname from pg_database where datname like 'ari_proof_%'")
            if old(r[0]) and not _PROOF_NAME.match(r[0]).group(1)  # type: ignore[union-attr]
        ]
        roles = [
            r[0]
            for r in c.execute("select rolname from pg_roles where rolname like 'ari_proof_r_%'")
            if old(r[0]) and _PROOF_NAME.match(r[0]).group(1)  # type: ignore[union-attr]
        ]
        for name in dbs:
            if not dry_run:
                c.execute(
                    sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
                )
            dropped["fix_proof_databases"] += 1
        for name in roles:
            if not dry_run:
                c.execute(
                    "select pg_terminate_backend(pid) from pg_stat_activity where usename = %s",
                    (name,),
                )
                c.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(name)))
            dropped["fix_proof_roles"] += 1
    if any(dropped.values()):
        _log("fix.proof_sweep", dry_run=dry_run, **dropped)
    return dropped


def _prove(root: Path, kind: str, table: str) -> tuple[Any, Any]:
    from security_agents.checks.supabase_fix import (
        NoFix,
        draft_policy_fix,
        draft_rls_fix,
        prove_policy_fix,
        prove_rls_fix,
    )

    fix = draft_rls_fix(root, table) if kind == "rls_disabled" else draft_policy_fix(root, table)
    if isinstance(fix, NoFix):
        raise FixError(f"Ari could not write this fix: {fix.reason}.")
    admin = _proof_db()
    if admin is None:
        return fix, None
    prove: Callable[[str, Path, Any], Any] = (
        prove_rls_fix if kind == "rls_disabled" else prove_policy_fix
    )
    return fix, _run_proof(admin, lambda dsn: prove(dsn, root, fix))


def _new_file_diff(files: dict[str, str]) -> bytes:
    out: list[str] = []
    for path, text in files.items():
        lines = text.splitlines()
        out += [
            f"diff --git a/{path} b/{path}",
            "new file mode 100644",
            "--- /dev/null",
            f"+++ b/{path}",
            f"@@ -0,0 +1,{len(lines)} @@",
            *[f"+{line}" for line in lines],
        ]
        if not text.endswith("\n"):
            out.append("\\ No newline at end of file")
    return ("\n".join(out) + "\n").encode()


def fix_branch(key: str, files: dict[str, str]) -> str:
    """The branch for one problem AND one exact set of proven files: a different fix for the
    same problem gets a different branch, never someone else's commits under the old name."""
    digest = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()[:10]
    return f"ari/fix-{key[:16]}-{digest}"


def _verify_branch(
    repo_dir: Path,
    remote: str,
    env: dict[str, str],
    branch: str,
    base_sha: str,
    files: dict[str, str],
) -> None:
    """Fail closed unless the branch on the remote is exactly the proven files on the
    assessed commit. ``push_patch`` reuses a branch that already exists, whoever pushed it."""
    from backend.checkouts import CheckoutError, _git

    ref = "refs/ari/fix-branch-check"
    _git(
        "-C", str(repo_dir), "fetch", "--quiet", "--no-tags", remote,
        f"+refs/heads/{branch}:{ref}", extra_env=env,
    )  # fmt: skip
    mismatch = FixError(
        f"Your repository already has a branch named {branch} with different changes, so Ari "
        "did not open a pull request. Review the existing branch before retrying."
    )
    try:
        changed = _git("-C", str(repo_dir), "diff", "--name-only", "--no-renames", base_sha, ref)
        if sorted(changed.splitlines()) != sorted(files):
            raise mismatch
        for path, text in files.items():
            blob = subprocess.run(
                ["git", "-C", str(repo_dir), "cat-file", "blob", f"{ref}:{path}"],
                capture_output=True,
                timeout=60,
            )
            if blob.returncode != 0 or blob.stdout != text.encode():
                raise mismatch
    except CheckoutError as exc:
        raise mismatch from exc


def _open_pr(repo: Any, commit_sha: str, branch: str, pr: Any, recheck: Callable[[], None]) -> str:
    from backend.checkouts import _locked, auth_env, fetch_commit
    from backend.connection_guard import github_write
    from backend.delivery import default_tip_state, push_patch
    from backend.github import GitHubApp

    s = get_settings()
    if s.security_workdir is None:
        raise FixError("This Ari server has no work folder for pull requests.")
    iid = int(repo["installation_id"])
    full_name = str(repo["full_name"])
    app = GitHubApp(settings=s)
    with github_write(str(repo["id"]), iid):
        token = app.installation_token(iid, write=True, repository=full_name.split("/", 1)[1])
    repo_dir = s.security_workdir / "repos" / f"{repo['id']}.git"
    message = f"{pr.title}\n\nOpened by Ari after the fix was proven on a throwaway database."

    with _locked(repo_dir):
        _, relation = default_tip_state(
            repo_dir,
            full_name,
            str(repo["default_branch"]),
            _new_file_diff(pr.files),
            token,
            base_sha=commit_sha,
            github_web_url=s.github_web_url,
        )
        if relation != "same":
            raise FixError(
                "The default branch changed. Review its latest commit before proposing changes."
            )
        fetch_commit(repo_dir, full_name, commit_sha, token, github_web_url=s.github_web_url)
        with github_write(str(repo["id"]), iid):
            recheck()
            push_patch(
                repo_dir, full_name, commit_sha, _new_file_diff(pr.files), token, message, branch,
                github_web_url=s.github_web_url,
            )  # fmt: skip
        remote = f"{s.github_web_url.rstrip('/')}/{full_name}.git"
        _verify_branch(repo_dir, remote, auth_env(token), branch, commit_sha, dict(pr.files))
    with github_write(str(repo["id"]), iid):
        recheck()
        return app.open_pull_request(
            iid,
            full_name,
            head=branch,
            base=str(repo["default_branch"]),
            title=pr.title[:120],
            body=pr.body,
        )


def run_fix(
    fix_id: str, *, last_attempt: bool = False, ctx: JobContext | None = None
) -> dict[str, Any]:
    """One attempt. ``last_attempt``: the queue will not retry, so a retryable failure ends
    the request as failed instead of leaving it waiting forever."""
    record_state = partial(_set, ctx=ctx)
    with transaction() as conn:
        _check_attempt(conn, ctx)
        fix = (
            conn.execute(sa.select(fix_requests).where(fix_requests.c.id == fix_id))
            .mappings()
            .first()
        )
        if fix is None or fix["state"] not in OPEN_STATES:
            return {"skipped": "already finished"}
        finding = (
            conn.execute(
                sa.select(findings.c.doc, assessments.c.commit_sha)
                .join(assessments, assessments.c.id == findings.c.assessment_id)
                .where(findings.c.id == fix["finding_id"])
            )
            .mappings()
            .one()
        )
        kind = finding_kind(conn, fix["finding_id"])
        repo = (
            conn.execute(sa.select(repositories).where(repositories.c.id == fix["repo_id"]))
            .mappings()
            .one()
        )
    table = str(((finding["doc"].get("evidence") or [{}])[0]).get("symbol") or "")
    table = table.removeprefix("public.")
    commit = str(finding["commit_sha"])
    branch = ""
    try:

        def recheck() -> None:
            with transaction() as current:
                _check_attempt(current, ctx)
                _check_request(
                    current,
                    fix["project_id"],
                    fix["repo_id"],
                    fix["requested_by"],
                    fix["finding_id"],
                )

        recheck()
        record_state(fix_id, "drafting", "Drafting a candidate from your migrations.")
        with tempfile.TemporaryDirectory(prefix="ari-fix-") as tmp:
            root = Path(tmp)
            _extract(fix["repo_id"], commit, root)
            if get_settings().fix_proof_database_url is not None:
                record_state(
                    fix_id,
                    "proving",
                    "Testing a candidate on isolated sample rows built from migrations.",
                )
            drafted, proof = _prove(root, str(kind), table)
        if proof is None:
            record_state(
                fix_id,
                "drafted",
                "Ari drafted a candidate but this server has no isolated database to test it on, so "
                "it did not open a pull request. Review and test the draft before use.",
                files={drafted.path: drafted.sql},
            )
            return {"state": "drafted"}
        proof_json = {
            "proven": proof.proven,
            "before": proof.before,
            "after": proof.after,
            "problems": proof.problems,
        }
        if not proof.proven:
            record_state(
                fix_id,
                "failed",
                "Ari's fix did not pass its own test, so no pull request was opened: "
                + "; ".join(proof.problems)[:600],
                proof=proof_json,
                files={drafted.path: drafted.sql},
            )
            return {"state": "failed"}
        from security_agents.checks.supabase_pr import render_fix_pr

        pr = render_fix_pr([(drafted, proof)], head_sha=commit)
        assert pr is not None
        branch = fix_branch(str(fix["finding_key"]), dict(pr.files))
        if repo["installation_id"] is None or repo["disconnected_at"] is not None:
            record_state(
                fix_id,
                "proven",
                "The candidate passed isolated tests. Connect the repository through the Ari GitHub App "
                "and retry to request a pull request.",
                proof=proof_json,
                files=pr.files,
            )
            return {"state": "proven"}
        record_state(
            fix_id,
            "opening_pr",
            "Opening the pull request.",
            proof=proof_json,
            files=pr.files,
            branch=branch,
        )
        recheck()
        url = _open_pr(repo, commit, branch, pr, recheck)
        record_state(
            fix_id,
            "pr_opened",
            "Pull request opened. Review the change and run another check after merging.",
            pr_url=url,
        )
    except JobCancelled:
        raise
    except _Superseded:
        _log("fix.superseded", fix_id=fix_id)
        return {"skipped": "superseded"}
    except FixError as exc:
        record_state(fix_id, "failed", str(exc))
        return {"state": "failed"}
    except httpx.HTTPError as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status is None or status >= 500 or status == 429:
            if last_attempt:
                record_state(
                    fix_id,
                    "failed",
                    "Ari could not confirm delivery after several tries. "
                    "Check GitHub for an existing pull request before retrying.",
                )
                raise  # the job ends dead; the request already says what happened
            record_state(fix_id, "queued", "GitHub did not answer. Ari will try again shortly.")
            raise  # the queue retries with backoff; branch and PR steps are idempotent
        record_state(
            fix_id,
            "failed",
            f"GitHub refused the pull request (HTTP {status}). Check the Ari GitHub App can write to this repository.",
        )
        return {"state": "failed"}
    except Exception as exc:
        from backend.checkouts import CheckoutError

        if isinstance(exc, CheckoutError):
            record_state(fix_id, "failed", f"Ari could not push the fix branch: {exc}")
            return {"state": "failed"}
        log.exception("fix %s failed", fix_id)
        record_state(
            fix_id,
            "failed",
            "Something went wrong on Ari's side while making this fix. Retry the candidate test.",
        )
        raise PermanentJobError(ErrorCode.INTERNAL, "fix failed") from exc
    with transaction() as conn:
        audit.record(
            conn,
            org_id=project_org(conn, fix["project_id"]),
            project_id=fix["project_id"],
            actor_type=ActorType.system,
            actor_id="fix-it",
            action="fix.pr_opened",
            subject_type="finding",
            subject_id=fix["finding_id"],
            details={"fix_id": fix_id, "url": url, "branch": branch},
        )
    return {"state": "pr_opened", "url": url}


@handler("fix_request")
def run_fix_request(ctx: JobContext) -> dict[str, Any]:
    job = ctx.job
    last = job.attempts - job.defer_count >= job.max_attempts
    return run_fix(job.payload["fix_id"], last_attempt=last, ctx=ctx)
