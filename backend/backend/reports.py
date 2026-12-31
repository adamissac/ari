"""Shareable read-only "Security report" links.

An owner makes a link to send to a cofounder, client or investor: "Checked by Ari: 0 open
problems, 3 proven fixed". The safety rules are code, here:

- **The token is shown once.** 32 random bytes (``secrets.token_urlsafe``); only its SHA-256 is
  stored, so a database read never yields a working link.
- **Every link ends.** ``expires_at`` is required (1 to 365 days); an owner can revoke it early.
- **Unknown, revoked and expired look the same**: ``public_report`` returns ``None`` for all
  three, and the API answers one identical 404.
- **An allowlist, not a denylist.** ``public_report`` builds its answer field by field from
  named values: project name, repository names, last check time, open/fixed counts, and per
  problem the plain title, plain "why it matters" and state. Evidence, code, file paths,
  finding ids, user ids, emails and fix details are never read into it. Titles Ari did not
  write in plain words itself are scrubbed of paths and secrets before they leave.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection

from backend import audit, fixes
from backend.db import assessments, projects, report_links, repositories
from backend.redaction import redact_text
from backend.services import project_org
from shared.audit import ActorType
from shared.base import utcnow
from shared.ids import ulid

TOKEN_BYTES = 32
DEFAULT_DAYS = 30
MAX_DAYS = 365
MAX_ACTIVE_LINKS = 20

# The "why it matters" for problems Ari has no plain wording for. The console's version points
# at details the reader of a shared report cannot open.
PUBLIC_WHY = "Ari found this by reading the app's code, the way an attacker would."
_PATHLIKE = re.compile(
    r"(?:[\w.@~-]*/[\w./@~-]+)"  # anything with a slash: src/app/db.ts, /etc/passwd, a/b
    r"|(?:\b[\w-]+\.(?:py|ts|tsx|js|jsx|mjs|cjs|sql|json|ya?ml|toml|env|rb|go|rs|java|php|cs|"
    r"swift|kt|vue|svelte|html|sh|lock|cfg|ini|conf)\b)"
    r"|(?::\d+(?::\d+)?\b)"  # :12 or :12:4 line references
)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


class ReportLinkError(Exception):
    """A plain sentence for the owner."""


def new_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _state(row: Any, now: datetime) -> str:
    if row["revoked_at"] is not None:
        return "revoked"
    if row["expires_at"] <= now:
        return "expired"
    return "active"


def _link_json(row: Any, now: datetime) -> dict[str, Any]:
    return {
        "id": row["id"],
        "state": _state(row, now),
        "created_at": row["created_at"].isoformat(),
        "expires_at": row["expires_at"].isoformat(),
        "revoked_at": row["revoked_at"].isoformat() if row["revoked_at"] else None,
    }


def list_links(conn: Connection, project_id: str) -> list[dict[str, Any]]:
    now = utcnow()
    rows = (
        conn.execute(
            sa.select(report_links)
            .where(report_links.c.project_id == project_id)
            .order_by(report_links.c.created_at.desc(), report_links.c.id.desc())
        )
        .mappings()
        .all()
    )
    return [_link_json(r, now) for r in rows]


def create_link(
    conn: Connection, project_id: str, user_id: str, expires_in_days: int = DEFAULT_DAYS
) -> dict[str, Any]:
    """A new link. The returned ``token`` is the only copy anywhere."""
    if not 1 <= expires_in_days <= MAX_DAYS:
        raise ReportLinkError(f"A link can last from 1 to {MAX_DAYS} days.")
    now = utcnow()
    active = conn.execute(
        sa.select(sa.func.count())
        .select_from(report_links)
        .where(report_links.c.project_id == project_id)
        .where(report_links.c.revoked_at.is_(None))
        .where(report_links.c.expires_at > now)
    ).scalar_one()
    if active >= MAX_ACTIVE_LINKS:
        raise ReportLinkError(
            f"This project already has {MAX_ACTIVE_LINKS} working links. Turn one off first."
        )
    token = new_token()
    link_id = f"rpl_{ulid()}"
    row = (
        conn.execute(
            sa.insert(report_links)
            .values(
                id=link_id,
                project_id=project_id,
                token_hash=token_hash(token),
                created_by=user_id,
                created_at=now,
                expires_at=now + timedelta(days=expires_in_days),
            )
            .returning(*report_links.c)
        )
        .mappings()
        .one()
    )
    audit.record(
        conn,
        org_id=project_org(conn, project_id),
        project_id=project_id,
        actor_type=ActorType.user,
        actor_id=user_id,
        action="report_link.created",
        subject_type="report_link",
        subject_id=link_id,
        details={"expires_at": row["expires_at"].isoformat()},
    )
    return {**_link_json(row, now), "token": token}


def link_project(conn: Connection, link_id: str) -> str | None:
    return conn.execute(
        sa.select(report_links.c.project_id).where(report_links.c.id == link_id)
    ).scalar_one_or_none()


def revoke_link(conn: Connection, link_id: str, user_id: str) -> dict[str, Any]:
    """Turn a link off. Idempotent: revoking a revoked link changes nothing and audits nothing."""
    now = utcnow()
    row = (
        conn.execute(
            sa.update(report_links)
            .where(report_links.c.id == link_id, report_links.c.revoked_at.is_(None))
            .values(revoked_at=now)
            .returning(*report_links.c)
        )
        .mappings()
        .first()
    )
    if row is None:
        existing = (
            conn.execute(sa.select(report_links).where(report_links.c.id == link_id))
            .mappings()
            .one()
        )
        return _link_json(existing, now)
    audit.record(
        conn,
        org_id=project_org(conn, row["project_id"]),
        project_id=row["project_id"],
        actor_type=ActorType.user,
        actor_id=user_id,
        action="report_link.revoked",
        subject_type="report_link",
        subject_id=link_id,
        details={},
    )
    return _link_json(row, now)


def public_title(problem: dict[str, Any]) -> str:
    """The plain title. Ari's own wording passes as is; anything else is scrubbed."""
    text = str(problem.get("what") or "")
    if problem.get("kind") in fixes.PLAIN:
        return text[:300]
    text = _EMAIL.sub("[email]", redact_text(text))
    text = _PATHLIKE.sub("a file", text)
    return re.sub(r"\s+", " ", text).strip()[:300] or "A security problem"


def public_why(problem: dict[str, Any]) -> str:
    if problem.get("kind") in fixes.PLAIN:
        return str(problem.get("why") or "")[:600]
    return PUBLIC_WHY


def public_report(conn: Connection, token: str) -> dict[str, Any] | None:
    """The shared report, or None for an unknown, revoked or expired token (same answer)."""
    if not token or len(token) > 200:
        return None
    link = conn.execute(
        sa.select(report_links.c.project_id)
        .where(report_links.c.token_hash == token_hash(token))
        .where(report_links.c.revoked_at.is_(None))
        .where(report_links.c.expires_at > utcnow())
    ).first()
    if link is None:
        return None
    project_id = link.project_id
    name = conn.execute(
        sa.select(projects.c.name).where(projects.c.id == project_id)
    ).scalar_one_or_none()
    if name is None:
        return None
    repos = [
        str(n)
        for (n,) in conn.execute(
            sa.select(repositories.c.full_name)
            .where(repositories.c.project_id == project_id)
            .where(repositories.c.disconnected_at.is_(None))
            .order_by(repositories.c.created_at, repositories.c.id)
        )
    ]
    last = conn.execute(
        sa.select(sa.func.max(assessments.c.updated_at))
        .where(assessments.c.project_id == project_id)
        .where(assessments.c.state == "COMPLETED")
    ).scalar_one_or_none()
    items = [
        {"title": public_title(p), "why": public_why(p), "state": p["state"]}
        for p in fixes.problems(conn, project_id)
        if p["state"] in ("open", "fixed")
    ]
    return {
        "project_name": str(name),
        "repositories": repos,
        "last_checked_at": last.isoformat() if last else None,
        "open": sum(1 for p in items if p["state"] == "open"),
        "fixed": sum(1 for p in items if p["state"] == "fixed"),
        "problems": items,
    }
