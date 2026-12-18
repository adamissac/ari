"""Live check of an owner-verified deployed site (the outside-in check), as a product feature.

Off unless the ``live_check`` feature flag is set. The flow:

1. The owner gives the deployed URL; Ari issues a token for it (:func:`set_site`).
2. The owner serves the token at ``/.well-known/ari-verification.txt`` and presses Verify
   (:func:`verify_site`). Until then nothing but that one file is ever fetched.
3. Optionally the owner registers a test account they created for Ari. Its email must contain
   ``ari-test`` (code-enforced; see ``live_supabase.is_test_account``) and the owner confirms it
   is not a real user. Only the email is kept; a password is given per run, kept encrypted on
   that run, and wiped when the worker reads it.
4. A run (:func:`request_run`) is a ``live_check`` job. The worker verifies the token again,
   then runs the check through ``guarded_client``: only the site's host and the Supabase host in
   its JavaScript, public addresses only, capped requests and response sizes.

The safety rules live in ``security_agents.checks.live_supabase``; this module adds the
product's own: owner-only actions, re-verification at run time, the per-project run limit,
encryption of the test password, and plain error messages.
"""

from __future__ import annotations

import logging
import re
import secrets
from datetime import timedelta
from typing import Any
from urllib.parse import urlparse

import httpx
import sqlalchemy as sa
from sqlalchemy import Connection

from backend import audit, jobs
from backend.db import findings, live_checks, live_sites, transaction
from backend.services import project_org
from backend.settings import Settings, get_settings
from backend.worker import JobContext, handler
from shared.audit import ActorType
from shared.base import utcnow
from shared.ids import ulid

log = logging.getLogger(__name__)

FLAG = "live_check"
RUNS_PER_HOUR = 6


class LiveCheckError(Exception):
    """A plain-language reason shown to the owner as is."""


def enabled(settings: Settings | None = None) -> bool:
    return (settings or get_settings()).feature_enabled(FLAG)


def allow_loopback(settings: Settings | None = None) -> bool:
    s = settings or get_settings()
    return s.live_check_allow_loopback and s.app_env in ("development", "test")


def _ls():  # imported lazily: the worker image carries security_agents, the API may not need it
    from security_agents.checks import live_supabase

    return live_supabase


# --------------------------------------------------------------------------- site and token


def normalize_site(url: str) -> tuple[str, str]:
    """(site_url, origin) for a URL the owner typed, or a plain reason it cannot be used."""
    raw = url.strip()
    if "://" not in raw:
        raw = "https://" + raw
    parts = urlparse(raw)
    if parts.username or parts.password:
        raise LiveCheckError("Leave the username and password out of the address.")
    host = (parts.hostname or "").lower()
    if not host or "." not in host and host != "localhost":
        raise LiveCheckError("Enter the full address of your live site, like https://myapp.com.")
    loopback = host in ("127.0.0.1", "localhost", "::1")
    if parts.scheme != "https" and not (loopback and parts.scheme == "http" and allow_loopback()):
        raise LiveCheckError("Ari only checks sites served over https.")
    if loopback and not allow_loopback():
        raise LiveCheckError("Ari cannot check a site on localhost. Enter your deployed address.")
    origin = f"{parts.scheme}://{parts.netloc.lower()}"
    return raw, origin


def new_token() -> str:
    return "ari-verify-" + secrets.token_hex(16)


def site_row(conn: Connection, project_id: str) -> dict[str, Any] | None:
    row = conn.execute(sa.select(live_sites).where(live_sites.c.project_id == project_id))
    found = row.mappings().first()
    return dict(found) if found else None


def set_site(conn: Connection, project_id: str, url: str, user_id: str) -> dict[str, Any]:
    site_url, origin = normalize_site(url)
    current = site_row(conn, project_id)
    if current is not None and current["origin"] == origin:
        conn.execute(
            sa.update(live_sites)
            .where(live_sites.c.project_id == project_id)
            .values(site_url=site_url)
        )
    elif current is not None:  # a new site needs a new token and a new verification
        conn.execute(
            sa.update(live_sites)
            .where(live_sites.c.project_id == project_id)
            .values(
                site_url=site_url,
                origin=origin,
                token=new_token(),
                verified_at=None,
                verified_by=None,
            )
        )
    else:
        conn.execute(
            sa.insert(live_sites).values(
                project_id=project_id, site_url=site_url, origin=origin, token=new_token()
            )
        )
    _audit(conn, project_id, user_id, "live_check.site_set", origin=origin)
    return site_row(conn, project_id)  # type: ignore[return-value]


def check_token(origin: str, token: str) -> None:
    """Fetch the verification file through the egress guard; raise LiveCheckError if it fails."""
    ls = _ls()
    try:
        with ls.guarded_client(origin, allow_loopback=allow_loopback(), timeout=8) as client:
            ls.verify_ownership(client, origin, token, allow_loopback=allow_loopback())
    except ls.NotVerified as exc:
        raise LiveCheckError(
            f"{origin}{ls.VERIFY_PATH} did not contain this project's token. Check the file "
            "is deployed at exactly that path and holds only the token."
        ) from exc
    except ls.EgressDenied as exc:
        raise LiveCheckError(f"Ari will not contact this address: {exc}.") from exc
    except httpx.HTTPError as exc:
        raise LiveCheckError(
            f"Ari could not reach {origin} ({type(exc).__name__}). Is the site deployed?"
        ) from exc


def verify_site(project_id: str, user_id: str) -> dict[str, Any]:
    with transaction() as conn:
        site = site_row(conn, project_id)
    if site is None:
        raise LiveCheckError("Enter your live site's address first.")
    check_token(site["origin"], site["token"])  # outside the transaction: a network call
    with transaction() as conn:
        conn.execute(
            sa.update(live_sites)
            .where(live_sites.c.project_id == project_id)
            .where(live_sites.c.token == site["token"])
            .values(verified_at=utcnow(), verified_by=user_id)
        )
        _audit(conn, project_id, user_id, "live_check.site_verified", origin=site["origin"])
        return site_row(conn, project_id)  # type: ignore[return-value]


def set_test_account(
    conn: Connection, project_id: str, email: str | None, confirmed: bool, user_id: str
) -> dict[str, Any]:
    site = site_row(conn, project_id)
    if site is None:
        raise LiveCheckError("Enter and verify your live site first.")
    if email is not None:
        email = email.strip()
        if not _ls().is_test_account(email):
            raise LiveCheckError(
                "Use an account you made for Ari whose email has 'ari-test' before the @, "
                "like you+ari-test@yourapp.com. Ari never signs in as a real user."
            )
        if not confirmed:
            raise LiveCheckError("Confirm that this is a test account, not a real user.")
    conn.execute(
        sa.update(live_sites)
        .where(live_sites.c.project_id == project_id)
        .values(test_email=email, test_confirmed_by=user_id if email else None)
    )
    _audit(conn, project_id, user_id, "live_check.test_account", set=email is not None)
    return site_row(conn, project_id)  # type: ignore[return-value]


# --------------------------------------------------------------------------- test password


def _fernet():
    from cryptography.fernet import Fernet

    key = get_settings().control_secret_key
    if key is None:
        raise LiveCheckError(
            "This Ari server cannot store a test password safely (CONTROL_SECRET_KEY is not "
            "set). Run the check without the test account."
        )
    return Fernet(key.get_secret_value().encode())


def seal(password: str) -> bytes:
    return _fernet().encrypt(password.encode())


def unseal(blob: bytes) -> str:
    return _fernet().decrypt(blob).decode()


# --------------------------------------------------------------------------- runs


def request_run(
    conn: Connection,
    project_id: str,
    user_id: str,
    *,
    test_password: str | None,
    try_writes: bool,
) -> str:
    site = site_row(conn, project_id)
    if site is None or site["verified_at"] is None:
        raise LiveCheckError("Verify your live site before running the live check.")
    recent = conn.execute(
        sa.select(sa.func.count())
        .select_from(live_checks)
        .where(live_checks.c.project_id == project_id)
        .where(live_checks.c.created_at > utcnow() - timedelta(hours=1))
    ).scalar_one()
    if recent >= RUNS_PER_HOUR:
        raise LiveCheckError(f"At most {RUNS_PER_HOUR} live checks an hour. Try again later.")
    if test_password and not site["test_email"]:
        raise LiveCheckError("Add your test account before giving its password.")
    check_id = f"lck_{ulid()}"
    conn.execute(
        sa.insert(live_checks).values(
            id=check_id,
            project_id=project_id,
            requested_by=user_id,
            origin=site["origin"],
            try_writes=try_writes,
            test_email=site["test_email"] if test_password else None,
            test_secret=seal(test_password) if test_password else None,
        )
    )
    jobs.enqueue(
        conn,
        "live_check",
        {"check_id": check_id, "project_id": project_id},
        dedupe_key=f"live-check:{check_id}",
        priority=120,
        max_attempts=1,  # never retried: each run is one deliberate request by the owner
        project_id=project_id,
    )
    _audit(
        conn,
        project_id,
        user_id,
        "live_check.requested",
        check_id=check_id,
        origin=site["origin"],
        test_account=bool(test_password),
        try_writes=try_writes,
    )
    return check_id


def _finish(
    check_id: str, state: str, *, report: dict[str, Any] | None = None, error: str = ""
) -> None:
    with transaction() as conn:
        conn.execute(
            sa.update(live_checks)
            .where(live_checks.c.id == check_id)
            .values(
                state=state,
                report=report,
                error=error[:500],
                finished_at=utcnow(),
                test_secret=None,
            )
        )


def _unexpected(check_id: str) -> dict[str, Any]:
    """End a run that hit an unforeseen error. Call only from inside an ``except`` block.

    The job runs once (max_attempts=1), so anything unforeseen (an InvalidToken after a
    CONTROL_SECRET_KEY rotation, a KeyError, a ValueError from a malformed response) must still
    finish the run; otherwise it stays "running" forever. The owner sees a plain sentence; the
    traceback goes to the (redacted) log only.
    """
    log.exception("live check %s failed unexpectedly", check_id)
    _finish(
        check_id,
        "failed",
        error="Ari hit an unexpected error and stopped this check. Try running it again.",
    )
    return {"failed": "unexpected"}


def run_check(check_id: str) -> dict[str, Any]:
    if not enabled():
        _finish(check_id, "failed", error="The live check is switched off on this server.")
        return {"skipped": "flag off"}
    with transaction() as conn:
        run = (
            conn.execute(
                sa.select(live_checks).where(live_checks.c.id == check_id).with_for_update()
            )
            .mappings()
            .first()
        )
        if run is None or run["state"] != "queued":
            return {"skipped": "not queued"}
        site = site_row(conn, run["project_id"])
        secret = run["test_secret"]
        # The password leaves the database now, whatever happens next.
        conn.execute(
            sa.update(live_checks)
            .where(live_checks.c.id == check_id)
            .values(state="running", test_secret=None)
        )
    if site is None or site["verified_at"] is None or site["origin"] != run["origin"]:
        _finish(
            check_id, "failed", error="The site changed or is no longer verified. Verify it again."
        )
        return {"failed": "not verified"}
    if run["test_email"] and secret is None:
        # Asked for with the test account, but the password was wiped before the run started
        # (maintenance clears ones older than 30 minutes). Never run as less than was asked.
        _finish(
            check_id,
            "failed",
            error="This check waited too long to start, so Ari deleted the test password. "
            "Run it again.",
        )
        return {"failed": "password expired"}
    ls = _ls()
    loop = allow_loopback()
    try:
        test_user = None
        if secret is not None and run["test_email"]:
            test_user = (run["test_email"], unseal(secret))
        with ls.guarded_client(site["origin"], allow_loopback=loop) as client:
            verified = ls.verify_ownership(
                client, site["origin"], site["token"], allow_loopback=loop
            )
            cfg = ls.discover(client, verified, allow_loopback=loop)
            report = ls.probe(
                client, verified, cfg, test_user=test_user, try_writes=bool(run["try_writes"])
            )
    except ls.NotVerified as exc:
        message = str(exc)
        if "token" in message:
            message = (
                "The verification file is no longer on your site, so Ari stopped. Put it back "
                "and verify again."
            )
        _finish(check_id, "failed", error=message)
        return {"failed": "not verified"}
    except LookupError as exc:
        if type(exc) is not LookupError:  # a KeyError/IndexError is a bug, not "no Supabase"
            return _unexpected(check_id)
        _finish(
            check_id,
            "failed",
            error="Ari found no Supabase address and public key in your site's JavaScript, so "
            "there was nothing to check from the outside.",
        )
        return {"failed": "no supabase"}
    except ls.EgressDenied as exc:
        _finish(check_id, "failed", error=f"Stopped by Ari's network limits: {exc}.")
        return {"failed": "egress"}
    except httpx.HTTPStatusError as exc:
        where = (
            "signing in with the test account" if "/auth/" in str(exc.request.url) else "a request"
        )
        _finish(
            check_id,
            "failed",
            error=f"Your project refused {where} (HTTP {exc.response.status_code}).",
        )
        return {"failed": "http status"}
    except httpx.HTTPError as exc:
        _finish(
            check_id, "failed", error=f"Your site or project did not answer ({type(exc).__name__})."
        )
        return {"failed": "network"}
    except Exception:
        return _unexpected(check_id)
    _finish(check_id, "completed", report=report.to_json())
    with transaction() as conn:
        audit.record(
            conn,
            org_id=project_org(conn, run["project_id"]),
            project_id=run["project_id"],
            actor_type=ActorType.system,
            actor_id="live-check",
            action="live_check.completed",
            subject_type="live_check",
            subject_id=check_id,
            details={"headline": report.headline()},
        )
    return {"completed": True}


@handler("live_check")
def run_live_check(ctx: JobContext) -> dict[str, Any]:
    return run_check(ctx.job.payload["check_id"])


# --------------------------------------------------------------------------- reading


def _check_json(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "state": row["state"],
        "origin": row["origin"],
        "try_writes": row["try_writes"],
        "with_test_account": bool(row["test_email"]),
        "report": row["report"],
        "error": row["error"] or None,
        "created_at": row["created_at"].isoformat(),
        "finished_at": row["finished_at"].isoformat() if row["finished_at"] else None,
    }


def fix_links(
    conn: Connection, project_id: str, report: dict[str, Any] | None
) -> list[dict[str, str]]:
    """Findings that carry Ari's drafted fix for a table or bucket the live check saw exposed."""
    if not report:
        return []
    subjects = [f"public.{t['table']}" for t in report.get("tables", []) if t.get("stranger_rows")]
    subjects += [f"'{b['bucket']}'" for b in report.get("buckets", []) if b.get("public")]
    title = findings.c.doc["title"].astext
    links: list[dict[str, str]] = []
    for subject in subjects:
        rows = conn.execute(
            sa.select(findings.c.id, title.label("title"))
            .where(findings.c.project_id == project_id)
            .where(title.contains(subject))
            .order_by(findings.c.created_at.desc())
            .limit(20)
        ).all()
        whole = re.compile(re.escape(subject) + r"(?![A-Za-z0-9_])")
        row = next((r for r in rows if whole.search(r.title)), None)
        if row is not None:
            links.append({"subject": subject.strip("'"), "finding_id": row.id, "title": row.title})
    return links


def state(conn: Connection, project_id: str, *, owner: bool) -> dict[str, Any]:
    site = site_row(conn, project_id)
    rows = (
        conn.execute(
            sa.select(live_checks)
            .where(live_checks.c.project_id == project_id)
            .order_by(live_checks.c.created_at.desc())
            .limit(10)
        )
        .mappings()
        .all()
    )
    checks = [_check_json(r) for r in rows]
    latest = next((c for c in checks if c["state"] == "completed"), None)
    return {
        "enabled": True,
        "verify_path": "/.well-known/ari-verification.txt",
        "site": None
        if site is None
        else {
            "site_url": site["site_url"],
            "origin": site["origin"],
            "token": site["token"] if owner else None,
            "verified": site["verified_at"] is not None,
            "verified_at": site["verified_at"].isoformat() if site["verified_at"] else None,
            "test_email": site["test_email"],
        },
        "checks": checks,
        "fixes": fix_links(conn, project_id, latest["report"] if latest else None),
        "can_store_test_password": get_settings().control_secret_key is not None,
    }


def _audit(conn: Connection, project_id: str, user_id: str, action: str, **details: Any) -> None:
    audit.record(
        conn,
        org_id=project_org(conn, project_id),
        project_id=project_id,
        actor_type=ActorType.user,
        actor_id=user_id,
        action=action,
        subject_type="live_site",
        subject_id=project_id,
        details=details,
    )


__all__ = [
    "LiveCheckError",
    "enabled",
    "normalize_site",
    "request_run",
    "run_check",
    "set_site",
    "set_test_account",
    "state",
    "verify_site",
]
