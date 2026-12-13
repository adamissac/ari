"""Daily read-only check of a customer's Supabase project for exposure that changed outside
the code: a storage bucket made public in the dashboard, row-level security switched off on a
table, a new security-advisor warning. Code changes are covered by push re-checks; this covers
what a push never shows.

Off unless ``SUPABASE_WATCH_ENABLED`` is true. Even then a project is checked only when it has a
``supabase_watches`` row **and** :func:`read_credential` returns a read-only credential for it.
No credential source exists yet (customers cannot grant one), so today every check ends with
status ``no_read_access`` and nothing is fetched. The design for the grant is in
docs/planning/ONGOING_SCANNING.md.

The reader only issues GET requests. What it reports is an observation of the live project,
labelled as such; it is never turned into a confirmed finding without an executed check.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

import httpx
import sqlalchemy as sa
from sqlalchemy import Connection

from backend import audit, jobs
from backend.db import supabase_watches, transaction
from backend.services import project_org
from backend.settings import get_settings
from backend.worker import JobContext, handler
from shared.audit import ActorType
from shared.base import utcnow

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
        if not data:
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
                f"Row-level security {what} for {table}: anyone with the app's public key "
                "can read and change every row.",
            )
        )
    known = {d.subject for d in out}
    for lint in sorted(current.advisor_lints - before.advisor_lints):
        subject = lint.split(":", 1)[-1]
        if subject in known:  # already reported above in plainer words
            continue
        out.append(
            Drift("new_advisor_lint", lint, f"Supabase's security advisor now reports {lint}.")
        )
    return out


# --------------------------------------------------------------------------- reading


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

    def _get(self, path: str) -> Any:
        r = self._client.get(path, headers=self._headers)
        r.raise_for_status()
        return r.json()

    def read(self, project_ref: str) -> Observation:
        if not PROJECT_REF.match(project_ref):
            raise ValueError("not a Supabase project ref")
        buckets = self._get(f"/v1/projects/{project_ref}/storage/buckets")
        advisors = self._get(f"/v1/projects/{project_ref}/advisors/security")
        public = frozenset(
            str(b.get("name") or b.get("id"))
            for b in buckets
            if isinstance(b, dict) and b.get("public") is True
        )
        lints = advisors.get("lints", []) if isinstance(advisors, dict) else []
        rls_off: set[str] = set()
        keys: set[str] = set()
        for lint in lints:
            if not isinstance(lint, dict) or lint.get("level") not in ("ERROR", "WARN"):
                continue
            meta = lint.get("metadata") or {}
            subject = f"{meta.get('schema', '')}.{meta.get('name', '')}".strip(".")
            name = str(lint.get("name", ""))
            keys.add(f"{name}:{subject}")
            if name in ("rls_disabled_in_public", "policy_exists_rls_disabled") and subject:
                rls_off.add(subject)
        return Observation(public, frozenset(rls_off), frozenset(keys))


def read_credential(project_id: str) -> str | None:
    """The customer's read-only Supabase credential for this project, if they granted one.

    Not built: there is no way for a customer to grant read access yet, so this always
    returns None. See docs/planning/ONGOING_SCANNING.md for the OAuth design.
    """
    return None


# --------------------------------------------------------------------------- jobs


def enqueue_daily(conn: Connection, now: datetime | None = None) -> int:
    """Queue today's check for every watched project; at most one per project per day."""
    if not get_settings().supabase_watch_enabled:
        return 0
    day = (now or utcnow()).date().isoformat()
    queued = 0
    for (project_id,) in conn.execute(sa.select(supabase_watches.c.project_id)).all():
        _, created = jobs.enqueue(
            conn,
            "supabase_watch",
            {"project_id": project_id},
            dedupe_key=f"supabase-watch:{project_id}:{day}",
            priority=150,
            max_attempts=3,
            project_id=project_id,
        )
        queued += int(created)
    return queued


def _set_status(conn: Connection, project_id: str, status: str, detail: str) -> None:
    conn.execute(
        sa.update(supabase_watches)
        .where(supabase_watches.c.project_id == project_id)
        .values(last_status=status, last_detail=detail[:500])
    )


def check_project(project_id: str, reader: SupabaseReader | None = None) -> dict[str, Any]:
    """One check. ``reader`` is injected by tests; otherwise it needs a granted credential."""
    if not get_settings().supabase_watch_enabled:
        return {"skipped": "SUPABASE_WATCH_ENABLED is off"}
    with transaction() as conn:
        row = (
            conn.execute(
                sa.select(supabase_watches).where(supabase_watches.c.project_id == project_id)
            )
            .mappings()
            .first()
        )
        if row is None:
            return {"skipped": "project has no Supabase watch"}
        if reader is None:
            token = read_credential(project_id)
            if token is None:
                _set_status(
                    conn, project_id, "no_read_access", "no read-only Supabase access granted"
                )
                return {"skipped": "no read-only Supabase access granted"}
            reader = ManagementApiReader(token)
    try:
        current = reader.read(row["project_ref"])
    except Exception as exc:  # recorded, not raised: a failed read must not hide old results
        with transaction() as conn:
            _set_status(conn, project_id, "read_failed", f"{type(exc).__name__}: {exc}")
        log.warning("supabase watch read failed for %s: %s", project_id, type(exc).__name__)
        return {"error": type(exc).__name__}
    previous = Observation.from_json(row["observation"])
    drifts = diff(previous, current)
    with transaction() as conn:
        conn.execute(
            sa.update(supabase_watches)
            .where(supabase_watches.c.project_id == project_id)
            .values(
                observation=current.to_json(),
                observed_at=utcnow(),
                last_status="checked",
                last_detail=f"{len(drifts)} new exposure(s)" if drifts else "no new exposure",
            )
        )
        org_id = project_org(conn, project_id)
        for d in drifts:
            audit.record(
                conn,
                org_id=org_id,
                project_id=project_id,
                actor_type=ActorType.system,
                actor_id="supabase-watch",
                action="supabase_watch.exposure",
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
    return check_project(ctx.job.payload["project_id"])


__all__ = [
    "Drift",
    "ManagementApiReader",
    "Observation",
    "check_project",
    "diff",
    "enqueue_daily",
    "read_credential",
]
