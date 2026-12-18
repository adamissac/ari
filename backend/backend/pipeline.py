"""Worker job handlers: GitHub delivery -> monitoring event -> reassessment, assessment
runs (hosting the security-agents orchestrator), and RL recommendations."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import sqlalchemy as sa

from backend import audit, auto_commits, pr_replies
from backend.artifacts import ArtifactStore
from backend.db import (
    monitoring_events,
    reassessment_requests,
    repositories,
    snapshots,
    transaction,
    webhook_deliveries,
)
from backend.host import AssessmentHost, HostError
from backend.integrations import load_factory
from backend.llm import LLMError
from backend.quota import check_project_quota, skipped_reason
from backend.services import (
    active_scope_for_repo,
    create_assessment,
    monitoring_assessment_state,
    project_org,
    project_settings,
    verified_finding_paths,
)
from backend.settings import get_settings
from backend.worker import JobCancelled, JobContext, PermanentJobError, handler
from monitoring.api import Action, Ignored, correlate, decide, normalize_github
from shared.assessment import TERMINAL_STATES, AssessmentState, AssessmentTrigger
from shared.audit import ActorType
from shared.base import utcnow
from shared.errors import ErrorCode
from shared.ids import IdPrefix, new_id
from shared.monitoring import (
    CommitRange,
    EventSource,
    EventStatus,
    EventType,
    MonitoringEvent,
    ReassessmentRequest,
    ReassessmentScope,
    ReassessmentStatus,
)

log = logging.getLogger("backend.pipeline")


# ----------------------------------------------------------- GitHub deliveries


def _impact_provider() -> tuple[Any | None, str | None]:
    loaded = load_factory(get_settings().code_intelligence_factory)
    if loaded.obj is None or not hasattr(loaded.obj, "affected_by_diff"):
        return None, loaded.reason or "code_intelligence service lacks affected_by_diff"
    return loaded.obj, None


@handler("process_github_delivery")
def process_github_delivery(ctx: JobContext) -> dict[str, Any]:
    delivery_id = ctx.job.payload["delivery_id"]
    store = ArtifactStore()
    with transaction() as conn:
        d = (
            conn.execute(
                sa.select(webhook_deliveries).where(webhook_deliveries.c.delivery_id == delivery_id)
            )
            .mappings()
            .first()
        )
        if d is None:
            raise PermanentJobError(ErrorCode.NOT_FOUND, f"delivery {delivery_id} not found")
        dedupe = f"github:delivery:{delivery_id}"
        done = conn.execute(
            sa.select(monitoring_events.c.id, monitoring_events.c.status).where(
                monitoring_events.c.dedupe_key == dedupe
            )
        ).first()
        if done is not None and done.status in (
            EventStatus.processed.value,
            EventStatus.ignored.value,
        ):
            return {"monitoring_event_id": done.id, "idempotent_replay": True}
        _, raw = store.get(conn, d["payload_artifact_id"])
    payload = json.loads(raw)
    if d["event_name"] in ("installation", "installation_repositories", "repository"):
        from backend.installations import apply_lifecycle
        from backend.recipes import enqueue_for_installation

        with transaction() as conn:
            applied = apply_lifecycle(conn, d["event_name"], payload)
            queued = enqueue_for_installation(conn, d["event_name"], payload, delivery_id)
        return {"build_recipes_for": queued, "lifecycle": applied}
    if d["event_name"] in pr_replies.EVENTS:
        with transaction() as conn:
            return pr_replies.enqueue_for_comment(conn, d["event_name"], payload)
    change = normalize_github(d["event_name"], payload)
    if isinstance(change, Ignored):
        return {"ignored": change.reason}

    with transaction() as conn:
        repo = (
            conn.execute(
                sa.select(repositories)
                .where(repositories.c.full_name == change.repo_full_name)
                # A name can have parked history rows; the live one receives the event.
                .order_by(
                    repositories.c.disconnected_at.is_not(None), repositories.c.created_at.desc()
                )
            )
            .mappings()
            .first()
        )
    if repo is None:
        return {"ignored": f"repository {change.repo_full_name} is not connected"}

    if not repo["automatic_assessments"]:
        return {"ignored": "repository automatic assessments disabled"}
    with transaction() as conn:
        reason = auto_commits.reviewer_ignore_reason(conn, repo, payload, change)
        if reason:
            actor = (change.pr_author if change.event == "pull_request" else change.sender) or ""
            auto_commits._record_schedule_ignore(conn, repo, d, change, reason, actor)
            return {"ignored": reason}
    if auto_commits.per_commit_enabled():
        with transaction() as conn:
            return auto_commits.schedule(conn, repo, d, payload, change)

    paths_complete = change.paths_complete
    changed_paths = list(change.changed_paths)
    notes = list(change.notes)
    if not paths_complete and change.base_sha and repo["installation_id"]:
        try:
            from backend.github import GitHubApp

            changed_paths, paths_complete = GitHubApp().compare_paths(
                repo["installation_id"], repo["full_name"], change.base_sha, change.head_sha
            )
            notes.append("changed paths fetched via GitHub compare API")
        except Exception as exc:  # degrade to full reassessment, never guess
            notes.append(
                f"compare API unavailable ({type(exc).__name__}); treating path list as incomplete"
            )
    if changed_paths != list(change.changed_paths):
        from dataclasses import replace

        change = replace(change, changed_paths=tuple(changed_paths), paths_complete=paths_complete)

    ctx.check_cancelled()
    provider, why = _impact_provider()
    impact, degraded = correlate(repo["id"], change, provider)
    for n in (why if provider is None else None, degraded):
        if n:
            notes.append(n)

    with transaction() as conn:
        project_id = repo["project_id"]
        policy = project_settings(conn, project_id).monitoring_policy
        scope = active_scope_for_repo(conn, project_id, repo["id"])
        open_, since = monitoring_assessment_state(conn, repo["id"])
        decision = decide(
            impact,
            policy=policy,
            paths_complete=paths_complete,
            has_active_scope=scope is not None,
            verified_finding_paths=verified_finding_paths(conn, project_id),
            seconds_since_last_monitoring_assessment=since,
            open_monitoring_assessment=open_,
        )
        now = utcnow()
        quota = (
            check_project_quota(conn, project_id, now)
            if decision.action is Action.assess and scope is not None
            else None
        )
        reason = skipped_reason(quota) if quota is not None else decision.reason
        request_status = None
        if quota is not None:
            request_status = ReassessmentStatus.skipped
        elif decision.action is not Action.record_only:
            request_status = {
                Action.assess: ReassessmentStatus.started,
                Action.blocked_no_scope: ReassessmentStatus.blocked_no_scope,
                Action.coalesced: ReassessmentStatus.coalesced,
            }[decision.action]
        event = MonitoringEvent(
            id=new_id(IdPrefix.evt),
            project_id=project_id,
            repo_id=repo["id"],
            source=EventSource.github,
            type=EventType(change.event),
            occurred_at=change.occurred_at,
            received_at=d["received_at"],
            dedupe_key=dedupe,
            payload_artifact_id=d["payload_artifact_id"],
            commit_range=CommitRange(base_sha=change.base_sha, head_sha=change.head_sha),
            ref=change.ref,
            pr_number=change.pr_number,
            simulated=bool(ctx.job.payload.get("simulated", False)),
            status=EventStatus.ignored
            if quota is not None or decision.action is Action.record_only
            else EventStatus.processed,
            status_reason=(reason + ("; " + "; ".join(notes) if notes else ""))[:500],
            impact=impact,
        )
        inserted = conn.execute(
            sa.dialects.postgresql.insert(monitoring_events)
            .values(
                id=event.id,
                project_id=project_id,
                repo_id=repo["id"],
                dedupe_key=dedupe,
                status=event.status.value,
                doc=event.model_dump(mode="json"),
            )
            .on_conflict_do_nothing(index_elements=[monitoring_events.c.dedupe_key])
            .returning(monitoring_events.c.id)
        ).scalar()
        if inserted is None:
            return {"idempotent_replay": True}
        result: dict[str, Any] = {
            "monitoring_event_id": event.id,
            "decision": "skipped" if quota is not None else decision.action.value,
            "reason": reason,
        }
        if decision.action is not Action.record_only:
            assert request_status is not None
            rrq = ReassessmentRequest(
                id=new_id(IdPrefix.rrq),
                project_id=project_id,
                repo_id=repo["id"],
                event_ids=[event.id],
                scope=decision.scope or ReassessmentScope.targeted,
                head_sha=change.head_sha,
                targets=list(decision.targets or decision.regression_finding_ids),
                status=request_status,
                reason=reason,
                created_at=now,
            )
            if decision.action is Action.assess and scope is not None and quota is None:
                asm, _ = create_assessment(
                    conn,
                    project_id=project_id,
                    repo_id=repo["id"],
                    scope_id=scope.id,
                    commit_sha=change.head_sha,
                    trigger=AssessmentTrigger.monitoring,
                    budget=None,
                    created_by=None,
                    reassessment_request_id=rrq.id,
                )
                rrq = rrq.model_copy(update={"assessment_id": asm.id})
                result["assessment_id"] = asm.id
            conn.execute(
                sa.insert(reassessment_requests).values(
                    id=rrq.id,
                    project_id=project_id,
                    repo_id=repo["id"],
                    status=rrq.status.value,
                    doc=rrq.model_dump(mode="json"),
                )
            )
            result["reassessment_request_id"] = rrq.id
        audit.record(
            conn,
            org_id=project_org(conn, project_id),
            project_id=project_id,
            actor_type=ActorType.github,
            actor_id=change.sender or "github",
            action="monitoring.event_processed",
            subject_type="monitoring_event",
            subject_id=event.id,
            details={
                "delivery_id": delivery_id,
                "decision": result["decision"],
                "head_sha": change.head_sha,
                "impact_resolution": impact.resolution.value,
                "sensitive_paths": list(decision.sensitive_paths[:50]),
            },
        )
    return result


def start_coalesced_followup(conn: Any, repo_id: str) -> str | None:
    """A monitoring assessment just ended: start the newest push that was coalesced behind it.

    Coalescing only defers a push while a monitoring run is in flight; without this the
    deferred push was never assessed. Older coalesced requests are superseded by the newest
    (it contains them). Scope and quota are checked again; returns the new assessment id.
    """
    rows = (
        conn.execute(
            sa.select(reassessment_requests.c.id, reassessment_requests.c.doc)
            .where(
                reassessment_requests.c.repo_id == repo_id,
                reassessment_requests.c.status == ReassessmentStatus.coalesced.value,
            )
            .order_by(reassessment_requests.c.doc["created_at"].astext.desc())
            .with_for_update()
        )
        .mappings()
        .all()
    )
    if not rows:
        return None
    newest = ReassessmentRequest.model_validate(rows[0]["doc"])
    project_id = newest.project_id
    scope = active_scope_for_repo(conn, project_id, repo_id)
    quota = check_project_quota(conn, project_id, utcnow()) if scope is not None else None
    asm_id = None
    if scope is None:
        status, reason = (
            ReassessmentStatus.blocked_no_scope,
            "waiting for repository scope approval",
        )
    elif quota is not None:
        status, reason = ReassessmentStatus.skipped, skipped_reason(quota)
    else:
        asm, _ = create_assessment(
            conn, project_id=project_id, repo_id=repo_id, scope_id=scope.id,
            commit_sha=newest.head_sha, trigger=AssessmentTrigger.monitoring, budget=None,
            created_by=None, reassessment_request_id=newest.id,
        )  # fmt: skip
        status, reason, asm_id = (
            ReassessmentStatus.started,
            "started after the running assessment ended",
            asm.id,
        )
    updated = newest.model_copy(
        update={"status": status, "reason": reason, "assessment_id": asm_id}
    )
    conn.execute(
        sa.update(reassessment_requests)
        .where(reassessment_requests.c.id == newest.id)
        .values(status=status.value, doc=updated.model_dump(mode="json"))
    )
    for row in rows[1:]:  # superseded: the newest head contains these commits
        doc = {**row["doc"], "status": ReassessmentStatus.skipped.value,
               "reason": f"superseded by {newest.head_sha[:12]}"}  # fmt: skip
        conn.execute(
            sa.update(reassessment_requests)
            .where(reassessment_requests.c.id == row["id"])
            .values(status=ReassessmentStatus.skipped.value, doc=doc)
        )
    return asm_id


# ------------------------------------------------------------------ assessments


_ORCHESTRATORS: dict[str, Any] = {}


def _orchestrator() -> Any:
    """One orchestrator object per worker process and factory spec (successful loads only).

    The orchestrator is a long-lived service; keeping it lets an implementation that
    pauses in AWAITING_APPROVAL resume in the same process. Durable resume across
    workers/restarts must come from the orchestrator rebuilding from host records.
    """
    spec = get_settings().orchestrator_factory
    cached = _ORCHESTRATORS.get(spec)
    if cached is not None:
        return cached
    loaded = load_factory(spec)
    if loaded.obj is not None:
        _ORCHESTRATORS[spec] = loaded
    return loaded


def _catalog_code(exc: BaseException) -> ErrorCode:
    """The shared ErrorCode carried by an exception (``exc.code``), else INTERNAL."""
    raw = getattr(exc, "code", None)
    value = getattr(raw, "value", raw)
    if not isinstance(value, str):
        return ErrorCode.INTERNAL
    try:
        return ErrorCode(value)
    except ValueError:
        return ErrorCode.INTERNAL


@handler("run_assessment")
def run_assessment(ctx: JobContext) -> dict[str, Any]:
    asm_id = ctx.job.payload["assessment_id"]
    host = AssessmentHost(asm_id, job_ctx=ctx)
    a = host.assessment
    if a.state in TERMINAL_STATES:
        return {"state": a.state.value, "noop": True}
    try:
        host.check_cancelled()
        resuming = a.state is not AssessmentState.CREATED
        if not resuming and a.trigger is AssessmentTrigger.monitoring:
            with transaction() as conn:
                automatic = conn.execute(
                    sa.select(repositories.c.automatic_assessments).where(
                        repositories.c.id == host.repo_id
                    )
                ).scalar_one()
            if not automatic:
                host.terminate(
                    AssessmentState.CANCELLED,
                    ErrorCode.CANCELLED,
                    "automatic assessments switched off before this run started",
                )
                return {"state": AssessmentState.CANCELLED.value}
        if not resuming:
            host.transition(AssessmentState.SCOPE_CHECK, "checking authorized scope")
            host.require_active_scope()
        # A repository connected through the GitHub App is fetched at the exact commit
        # and bound for the reviewer, code intelligence and the agents (no-op otherwise).
        from backend.checkouts import ensure_checkout

        ensure_checkout(host.repo_id, a.commit_sha)
        # Usage meter: count this check's lines once, now the source is here (never raises).
        from backend.usage import measure_check

        measure_check(asm_id)
        loaded = _orchestrator()
        if loaded.obj is None:
            host.terminate(
                AssessmentState.FAILED,
                ErrorCode.SUBSYSTEM_UNAVAILABLE,
                f"security-agents orchestrator unavailable: {loaded.reason}",
            )
            return {"state": "FAILED", "reason": loaded.reason}
        if loaded.obj.run(host) == "claimed_elsewhere":
            # Another worker resumed this run in-process and still drives it.
            return {"state": host.assessment.state.value, "noop": True}
    except (HostError, LLMError) as exc:
        state = {
            ErrorCode.CANCELLED: AssessmentState.CANCELLED,
            ErrorCode.BUDGET_EXHAUSTED: AssessmentState.BUDGET_EXHAUSTED,
        }.get(exc.code, AssessmentState.FAILED)
        if host.assessment.state not in TERMINAL_STATES:
            host.terminate(state, exc.code, str(exc))
        return {"state": host.assessment.state.value, "error_code": exc.code.value}
    except JobCancelled:
        if host.assessment.state not in TERMINAL_STATES:
            host.terminate(AssessmentState.CANCELLED, ErrorCode.CANCELLED, "job cancelled")
        raise
    except Exception as exc:
        # Agent work is not blindly re-run (side effects already recorded); fail visibly.
        # Keep a subsystem's own catalog error code (e.g. security_agents PlatformError).
        code = _catalog_code(exc)
        if code is ErrorCode.INTERNAL:
            log.exception("orchestrator crashed for %s", asm_id)
        state = {
            ErrorCode.CANCELLED: AssessmentState.CANCELLED,
            ErrorCode.BUDGET_EXHAUSTED: AssessmentState.BUDGET_EXHAUSTED,
        }.get(code, AssessmentState.FAILED)
        if host.assessment.state not in TERMINAL_STATES:
            message = (
                str(exc)
                if code is not ErrorCode.INTERNAL
                else f"orchestrator error: {type(exc).__name__}: {exc}"
            )
            host.terminate(state, code, message)
        raise PermanentJobError(code, str(exc)) from exc
    final = host.assessment.state
    if final is AssessmentState.AWAITING_APPROVAL:
        from backend.delivery import auto_approve_pending

        with transaction() as conn:
            approved = auto_approve_pending(conn, asm_id, host.project_id)
        if approved:
            # Continue here: this worker still holds the paused orchestrator in memory, so
            # Patch starts at once instead of a queued job re-pinning the snapshot (~100 s).
            # The queued resume then finds the checkpoint claimed and does nothing.
            return run_assessment(ctx)
    if final not in TERMINAL_STATES and final is not AssessmentState.AWAITING_APPROVAL:
        host.terminate(
            AssessmentState.FAILED,
            ErrorCode.CONFLICT_STATE,
            f"orchestrator returned in non-terminal state {final.value}",
        )
    return {"state": host.assessment.state.value}


# --------------------------------------------------------------------------- RL

_ROUTE = re.compile(r"^(GET|POST|PUT|PATCH|DELETE) /\S*$")


@handler("index_snapshot")
def index_snapshot(ctx: JobContext) -> dict[str, Any]:
    """Delegate indexing to code_intelligence (Sarosh); persist its Snapshot verbatim.

    Expected interface: ``service.index_snapshot(snapshot: Snapshot, repo_full_name: str) -> Snapshot``.
    """
    from shared.intelligence import Snapshot, SnapshotStatus

    snap_id = ctx.job.payload["snapshot_id"]
    with transaction() as conn:
        row = conn.execute(sa.select(snapshots).where(snapshots.c.id == snap_id)).mappings().one()
        full_name = conn.execute(
            sa.select(repositories.c.full_name).where(repositories.c.id == row["repo_id"])
        ).scalar_one()
    snap = Snapshot.model_validate(row["doc"])
    loaded = load_factory(get_settings().code_intelligence_factory)
    if loaded.obj is None or not hasattr(loaded.obj, "index_snapshot"):
        reason = loaded.reason or "code_intelligence service lacks index_snapshot"
        failed = snap.model_copy(
            update={
                "status": SnapshotStatus.failed,
                "error_message": f"SUBSYSTEM_UNAVAILABLE: {reason}"[:500],
            }
        )
        with transaction() as conn:
            conn.execute(
                sa.update(snapshots)
                .where(snapshots.c.id == snap_id)
                .values(status=failed.status.value, doc=failed.model_dump(mode="json"))
            )
        return {"status": "failed", "reason": reason}
    result = Snapshot.model_validate(loaded.obj.index_snapshot(snap, full_name))
    if (
        result.id != snap.id
        or result.commit_sha != snap.commit_sha
        or result.repo_id != snap.repo_id
    ):
        raise PermanentJobError(
            ErrorCode.SCHEMA_INVALID, "indexer returned a snapshot for a different SHA/repo"
        )
    with transaction() as conn:
        conn.execute(
            sa.update(snapshots)
            .where(snapshots.c.id == snap_id)
            .values(
                status=result.status.value,
                index_version=result.index_version,
                doc=result.model_dump(mode="json"),
            )
        )
    return {"status": result.status.value}


@handler("register_verified_regression")
def register_verified_regression(ctx: JobContext) -> dict[str, str]:
    from backend.intelligence_jobs import persist_verified_regression

    return persist_verified_regression(ctx)
