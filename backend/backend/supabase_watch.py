"""Daily read-only check of a customer's Supabase project for exposure that changed outside
the code: a storage bucket made public in the dashboard, row-level security switched off on a
table, a new security-advisor warning. Code changes are covered by push re-checks; this covers
what a push never shows.

Off unless SUPABASE_WATCH_ENABLED is true. A project needs an active owner
grant, renewed under a row lock before each read. No credentials enter jobs.

The reader only issues GET requests. What it reports is an observation of the live project,
labelled as such; it is never turned into a confirmed finding without an executed check.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx
import sqlalchemy as sa
from sqlalchemy import Connection

from backend import audit, jobs, supabase_oauth, supabase_provider
from backend.db import supabase_grants, supabase_watches, transaction
from backend.services import project_org
from backend.settings import get_settings
from backend.worker import JobContext, PermanentJobError, handler
from shared.audit import ActorType
from shared.base import utcnow
from shared.errors import ErrorCode

log = logging.getLogger(__name__)

PROJECT_REF = re.compile(r"^[a-z0-9]{20}$")  # Supabase project refs are 20 lowercase chars
MANAGEMENT_API = "https://api.supabase.com"


# --------------------------------------------------------------------------- observation


@dataclass(frozen=True)
class Observation:
    """What one read of a Supabase project showed. Plain data, stored as JSON."""

    public_buckets: frozenset[str] = frozenset()
    rls_off_tables: frozenset[str] = frozenset()
    # Stable keys of security-advisor lints, e.g. "policy_exists_rls_disabled:public.notes".
    advisor_lints: frozenset[str] = frozenset()

    def to_json(self) -> dict[str, list[str]]:
        return {
            "public_buckets": sorted(self.public_buckets),
            "rls_off_tables": sorted(self.rls_off_tables),
            "advisor_lints": sorted(self.advisor_lints),
        }

    @classmethod
    def from_json(cls, data: dict[str, Any] | None) -> Observation | None:
        if not isinstance(data, dict):
            return None
        for key in ("public_buckets", "rls_off_tables", "advisor_lints"):
            items = data.get(key)
            if not isinstance(items, list) or not all(
                isinstance(x, str) and x.strip() for x in items
            ):
                return None
        return cls(
            public_buckets=frozenset(data.get("public_buckets", [])),
            rls_off_tables=frozenset(data.get("rls_off_tables", [])),
            advisor_lints=frozenset(data.get("advisor_lints", [])),
        )


@dataclass(frozen=True)
class Drift:
    kind: str  # bucket_made_public | rls_turned_off | new_advisor_lint
    subject: str
    message: str


_RLS_LINTS = {"rls_disabled_in_public", "policy_exists_rls_disabled"}


def diff(previous: Observation | None, current: Observation) -> list[Drift]:
    """New exposure in ``current``. The first check reports everything already exposed."""
    before = previous or Observation()
    first = previous is None
    out: list[Drift] = []
    for name in sorted(current.public_buckets - before.public_buckets):
        what = "is public" if first else "was made public"
        out.append(
            Drift(
                "bucket_made_public",
                name,
                f"Storage bucket {name} {what}: anyone with a file's URL can download it.",
            )
        )
    for table in sorted(current.rls_off_tables - before.rls_off_tables):
        what = "is off" if first else "was turned off"
        out.append(
            Drift(
                "rls_turned_off",
                table,
                f"Row-level security {what} for {table}: table permissions determine "
                "who can read or change rows. This check did not test access.",
            )
        )
    for lint in sorted(current.advisor_lints - before.advisor_lints):
        name, _, subject = lint.partition(":")
        if (
            name in _RLS_LINTS and subject in current.rls_off_tables
        ):  # already reported above in plainer words
            continue
        out.append(
            Drift("new_advisor_lint", lint, f"Supabase's security advisor now reports {lint}.")
        )
    return out


# --------------------------------------------------------------------------- reading


def cleared(previous: Observation | None, current: Observation) -> list[Drift]:
    """A missing warning is evidence of a change, not a verified repair."""
    if previous is None:
        return []
    changes = []
    for d in diff(current, previous):
        if d.kind == "bucket_made_public":
            message = f"{d.subject} is no longer listed as public. It may be private or removed."
        elif d.kind == "rls_turned_off":
            message = f"Supabase no longer flags missing row security on {d.subject}."
        else:
            message = f"Supabase no longer reports {d.subject}."
        changes.append(Drift("warning_cleared", d.subject, message))
    return changes


class SupabaseReader(Protocol):
    def read(self, project_ref: str) -> Observation: ...


class ManagementApiReader:
    """Reads a project through the Supabase Management API with a read-only token.

    GET requests only. Endpoints: ``/v1/projects/{ref}/storage/buckets`` and
    ``/v1/projects/{ref}/advisors/security``. Both must be re-checked against Supabase's
    current API reference before this is enabled for a customer.
    """

    def __init__(self, token: str, client: httpx.Client | None = None) -> None:
        self._client = client or httpx.Client(base_url=MANAGEMENT_API, timeout=20.0)
        self._headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}

    def close(self) -> None:
        self._client.close()

    def _get(self, path: str) -> Any:
        r = self._client.get(path, headers=self._headers)
        r.raise_for_status()
        return r.json()

    def read(self, project_ref: str) -> Observation:
        if not PROJECT_REF.match(project_ref):
            raise ValueError("not a Supabase project ref")
        buckets = self._get(f"/v1/projects/{project_ref}/storage/buckets")
        advisors = self._get(f"/v1/projects/{project_ref}/advisors/security")
        if (
            not isinstance(buckets, list)
            or not isinstance(advisors, dict)
            or not isinstance(advisors.get("lints"), list)
        ):
            raise ValueError("Incomplete Supabase responses")
        # Never replace the previous snapshot with a partial list of exposures.
        public: set[str] = set()
        for bucket in buckets:
            if not isinstance(bucket, dict) or not isinstance(bucket.get("public"), bool):
                raise ValueError("Invalid Supabase bucket visibility")
            if bucket["public"]:
                label = bucket.get("name") or bucket.get("id")
                if not isinstance(label, str) or not label.strip():
                    raise ValueError("Missing public bucket identity")
                public.add(label)

        rls_off: set[str] = set()
        keys: set[str] = set()
        for lint in advisors["lints"]:
            if not isinstance(lint, dict) or lint.get("level") not in ("ERROR", "WARN", "INFO"):
                raise ValueError("Invalid Supabase advisor severity")
            name = lint.get("name")
            if not isinstance(name, str) or not name.strip():
                raise ValueError("Missing Supabase advisor name")
            if lint["level"] == "INFO":
                continue
            meta = lint.get("metadata", {})
            if not isinstance(meta, dict):
                raise ValueError("Invalid Supabase advisor metadata")
            schema, table = meta.get("schema", ""), meta.get("name", "")
            if not isinstance(schema, str) or not isinstance(table, str):
                raise ValueError("Invalid Supabase advisor subject")
            if name in _RLS_LINTS:
                if not schema.strip() or not table.strip():
                    raise ValueError("Missing table identity for row-level security warning")
                rls_off.add(f"{schema}.{table}")
            subject = ".".join(part for part in (schema, table) if part)
            keys.add(f"{name}:{subject}")
        return Observation(frozenset(public), frozenset(rls_off), frozenset(keys))


# --------------------------------------------------------------------------- jobs


def _connection_id(generation: str | None) -> str:
    # The raw generation is also a credential filename. Keep it out of job metadata.
    return hashlib.sha256(generation.encode()).hexdigest() if generation else "unlinked"


def enqueue_check(conn: Connection, project_id: str, generation: str | None, now: datetime) -> bool:
    """Share a daily slot between consent and maintenance, scoped to this connection."""
    connection_id = _connection_id(generation)
    day = now.astimezone(UTC).date().isoformat()
    try:
        _, created = jobs.enqueue(
            conn,
            "supabase_watch",
            {"project_id": project_id, "connection_id": connection_id},
            dedupe_key=f"supabase-watch:{project_id}:{connection_id}:{day}",
            priority=150,
            max_attempts=3,
            project_id=project_id,
        )
    except jobs.QueueBackpressure:
        # Keep the grant. The next maintenance cycle can try this project again.
        log.info("Supabase check deferred for project %s because its queue is full", project_id)
        return False
    return created


def enqueue_daily(conn: Connection, now: datetime | None = None) -> int:
    """Queue each current connection at most once per UTC day."""
    if not get_settings().supabase_watch_enabled:
        return 0
    when = now or utcnow()
    watches = sa.select(supabase_watches.c.project_id, supabase_grants.c.generation).outerjoin(
        supabase_grants,
        sa.and_(
            supabase_grants.c.project_id == supabase_watches.c.project_id,
            supabase_grants.c.project_ref == supabase_watches.c.project_ref,
            supabase_grants.c.active,
        ),
    )
    return sum(
        enqueue_check(conn, pid, generation, when) for pid, generation in conn.execute(watches)
    )


def _set_status(conn: Connection, project_id: str, status: str, detail: str) -> None:
    conn.execute(
        sa.update(supabase_watches)
        .where(supabase_watches.c.project_id == project_id)
        .values(last_status=status, last_detail=detail[:500])
    )


def check_project(
    project_id: str, reader: SupabaseReader | None = None, *, connection_id: str | None = None
) -> dict[str, Any]:
    """One check. ``reader`` is injected by tests; otherwise it needs a granted credential."""
    if not get_settings().supabase_watch_enabled:
        return {"skipped": "SUPABASE_WATCH_ENABLED is off"}
    owned_reader = None
    with transaction() as conn:
        # Match disconnect's lock order. A queued job for an earlier connection
        # must never rotate the new grant, even when the project ref is unchanged.
        if connection_id is not None:
            generation = conn.scalar(
                sa.select(supabase_grants.c.generation)
                .where(supabase_grants.c.project_id == project_id, supabase_grants.c.active)
                .with_for_update()
            )
            if connection_id != _connection_id(generation):
                return {"skipped": "connection changed"}
        row = (
            conn.execute(
                sa.select(
                    supabase_watches.c.project_ref,
                    supabase_watches.c.created_at,
                    sa.func.clock_timestamp().label("started_at"),
                ).where(supabase_watches.c.project_id == project_id)
            )
            .mappings()
            .first()
        )
        if row is None:
            return {"skipped": "project has no Supabase watch"}
        if reader is None:
            try:
                token = supabase_oauth.credential(conn, project_id, row["project_ref"])
            except (supabase_provider.ProviderError, OSError) as exc:
                _set_status(conn, project_id, "read_failed", "Could not renew Supabase access")
                if isinstance(exc, supabase_provider.TemporaryError):
                    return {"error": "credential_unavailable", "retryable": True}
                return {"error": "credential_unavailable"}
            if token is None:
                _set_status(
                    conn, project_id, "no_read_access", "no read-only Supabase access granted"
                )
                return {"skipped": "no read-only Supabase access granted"}
            owned_reader = ManagementApiReader(token)
            reader = owned_reader
    # A consent change replaces the watch. Never attach an old response to a new grant.
    same_watch = sa.and_(
        supabase_watches.c.project_id == project_id,
        supabase_watches.c.project_ref == row["project_ref"],
        supabase_watches.c.created_at == row["created_at"],
    )
    failure: dict[str, Any] = {}
    try:
        current = reader.read(row["project_ref"])
    except Exception as exc:
        current = None
        failure["error"] = type(exc).__name__
        if isinstance(exc, httpx.TransportError) or (
            isinstance(exc, httpx.HTTPStatusError)
            and (exc.response.status_code in (408, 429) or exc.response.is_server_error)
        ):
            failure["retryable"] = True
    finally:
        if owned_reader is not None:
            owned_reader.close()

    # Never hold a watch lock over provider I/O. Use the database clock across
    # workers and compare against the latest committed evidence under the lock.
    with transaction() as conn:
        saved = conn.execute(
            sa.select(supabase_watches.c.observed_at, supabase_watches.c.observation)
            .where(same_watch)
            .with_for_update()
        ).first()
        if saved is None:
            return {"skipped": "connection changed"}
        if saved.observed_at is not None and saved.observed_at >= row["started_at"]:
            return {"skipped": "newer observation"}
        if current is None:
            _set_status(conn, project_id, "read_failed", "Supabase could not complete the read")
            log.warning("supabase watch read failed for %s: %s", project_id, failure.get("error"))
            return failure or {"error": "invalid_observation"}

        previous = Observation.from_json(saved.observation)
        drifts = diff(previous, current)
        resolved = cleared(previous, current)
        snapshot: dict[str, Any] = dict(current.to_json())
        # Keep one bounded change summary across quiet days, scoped to this watch.
        if previous is not None and (drifts or resolved):
            snapshot["last_change"] = {
                "at": row["started_at"].isoformat(timespec="seconds"),
                "added": len(drifts),
                "cleared": len(resolved),
                "new_subjects": [d.subject[:200] for d in drifts[:5]],
                "messages": [d.message[:500] for d in resolved[:5]],
            }
        elif previous is not None and "last_change" in saved.observation:
            snapshot["last_change"] = saved.observation["last_change"]
        changed = conn.execute(
            sa.update(supabase_watches)
            .where(same_watch)
            .values(
                observation=snapshot,
                observed_at=row["started_at"],
                last_status="checked",
                last_detail=f"{len(drifts)} new exposure(s)" if drifts else "no new exposure",
            )
        )
        if not changed.rowcount:
            return {"skipped": "connection changed"}
        if not drifts and not resolved:
            return {"drifts": [], "first_check": previous is None}
        org_id = project_org(conn, project_id)
        for d in drifts + resolved:
            audit.record(
                conn,
                org_id=org_id,
                project_id=project_id,
                actor_type=ActorType.system,
                actor_id="supabase-watch",
                action="supabase_watch.cleared"
                if d.kind == "warning_cleared"
                else "supabase_watch.exposure",
                subject_type="supabase_project",
                subject_id=row["project_ref"],
                details={
                    "kind": d.kind,
                    "subject": d.subject,
                    "message": d.message,
                    "first_check": previous is None,
                },
            )
    return {"drifts": [d.kind for d in drifts], "first_check": previous is None}


@handler("supabase_watch")
def run_supabase_watch(ctx: JobContext) -> dict[str, Any]:
    # Jobs created before connection IDs existed can only serve unlinked watches.
    result = check_project(
        ctx.job.payload["project_id"],
        connection_id=ctx.job.payload.get("connection_id", "unlinked"),
    )
    # Report failure after committing watch status. Never put provider URLs or
    # exception text into the worker's persisted traceback or alerts.
    if result.get("retryable"):
        raise ConnectionError("Supabase temporarily unavailable")
    if "error" in result:
        raise PermanentJobError(ErrorCode.SUBSYSTEM_UNAVAILABLE, "Supabase check failed")
    return result


__all__ = [
    "Drift",
    "ManagementApiReader",
    "Observation",
    "check_project",
    "diff",
    "enqueue_check",
    "enqueue_daily",
]
