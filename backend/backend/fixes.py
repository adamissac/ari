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
   operator provides only for this. The repository's SQL is never run on Ari's own database.
   Without it, the fix is drafted and shown, and no pull request is opened;
4. open one pull request through the GitHub App, on a branch named after the problem's key, so
   a retried job, a second click or a second request can only ever reuse that branch and PR.

Each step has a timeout; transient GitHub errors are retried by the queue; every other failure
ends the request with a sentence the owner can act on.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import uuid
from pathlib import Path
from typing import Any

import httpx
import sqlalchemy as sa
from sqlalchemy import Connection

from backend import audit, jobs, usage
from backend.db import (
    assessments,
    finding_records,
    findings,
    fix_requests,
    repositories,
    transaction,
)
from backend.services import project_org
from backend.settings import get_settings
from backend.worker import JobContext, PermanentJobError, handler
from shared.audit import ActorType
from shared.base import utcnow
from shared.errors import ErrorCode
from shared.ids import ulid

log = logging.getLogger(__name__)

FIXABLE = ("rls_disabled", "policy_allows_all")
_KIND = re.compile(r"static check \((\w+)\)")
PROOF_TIMEOUT_MS = 20_000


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


# What leaked and why it matters, in plain words, for the problems Ari checks for itself.
PLAIN: dict[str, tuple[str, str]] = {
    "rls_disabled": (
        "Anyone can read and change every row in {subject}.",
        "Your app ships its database key to every visitor's browser. With row-level security "
        "off, that key opens this whole table to anyone on the internet.",
    ),
    "policy_allows_all": (
        "Any signed-in user can change other people's rows in {subject}.",
        "A rule on this table says yes to everyone, so one user can edit or delete another "
        "user's data.",
    ),
    "public_bucket": (
        "Files in the {subject} storage bucket can be downloaded by anyone.",
        "A public bucket serves every file to whoever has or guesses the link, with no sign-in.",
    ),
    "service_role_in_client": (
        "Your app's master database key is sent to every visitor's browser.",
        "That key skips every security rule. Anyone who opens your site can read, change or "
        "delete all of your data.",
    ),
}


def plain_words(kind: str | None, doc: dict[str, Any]) -> dict[str, str]:
    evidence = (doc.get("evidence") or [{}])[0]
    subject = str(evidence.get("symbol") or "").removeprefix("storage:")
    if kind in PLAIN:
        what, why = PLAIN[kind]
        return {"what": what.format(subject=subject or "this table"), "why": why}
    return {
        "what": str(doc.get("title", "")),
        "why": "Ari found this by reading your code. Open the details to see where.",
    }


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


def _latest_fix(conn: Connection, repo_id: str, key: str) -> dict[str, Any] | None:
    row = (
        conn.execute(
            sa.select(fix_requests)
            .where(fix_requests.c.repo_id == repo_id, fix_requests.c.finding_key == key)
            .order_by(fix_requests.c.created_at.desc())
            .limit(1)
        )
        .mappings()
        .first()
    )
    return _fix_json(row)


def problems(conn: Connection, project_id: str, repo_id: str | None = None) -> list[dict[str, Any]]:
    """One entry per problem (stable key) per repository, newest sighting first.

    ``state``: ``open`` (the newest finished check of the repository still finds it, or it has
    not been re-checked), ``fixed`` (a newer finished check no longer finds it)."""
    q = (
        sa.select(
            findings.c.id,
            findings.c.doc,
            findings.c.status,
            assessments.c.repo_id,
            assessments.c.id.label("assessment_id"),
            assessments.c.commit_sha,
            assessments.c.created_at.label("assessed_at"),
        )
        .join(assessments, assessments.c.id == findings.c.assessment_id)
        .where(findings.c.project_id == project_id)
        .where(assessments.c.state == "COMPLETED")
        .order_by(assessments.c.created_at.desc())
    )
    if repo_id:
        q = q.where(assessments.c.repo_id == repo_id)
    rows = conn.execute(q).mappings().all()
    latest_check: dict[str, Any] = {}
    keys_in_latest: dict[str, set[str]] = {}
    for r in rows:
        latest_check.setdefault(r["repo_id"], r["assessment_id"])
    newest = {
        repo: conn.execute(
            sa.select(assessments.c.id, assessments.c.commit_sha, assessments.c.created_at)
            .where(assessments.c.repo_id == repo, assessments.c.state == "COMPLETED")
            .order_by(assessments.c.created_at.desc())
            .limit(1)
        ).first()
        for repo in latest_check
    }
    for r in rows:
        if newest[r["repo_id"]] is not None and r["assessment_id"] == newest[r["repo_id"]].id:
            keys_in_latest.setdefault(r["repo_id"], set()).add(finding_key(r["repo_id"], r["doc"]))
    seen: set[tuple[str, str]] = set()
    out: list[dict[str, Any]] = []
    for r in rows:
        key = finding_key(r["repo_id"], r["doc"])
        if (r["repo_id"], key) in seen or r["status"] in ("refuted", "accepted_risk", "closed"):
            continue
        seen.add((r["repo_id"], key))
        last = newest[r["repo_id"]]
        still = key in keys_in_latest.get(r["repo_id"], set())
        kind = finding_kind(conn, r["id"])
        out.append(
            {
                "key": key,
                "finding_id": r["id"],
                "repo_id": r["repo_id"],
                "title": r["doc"].get("title"),
                "kind": kind,
                "severity": (r["doc"].get("severity") or {}).get("level"),
                **plain_words(kind, r["doc"]),
                "state": "open" if still else "fixed",
                "fixed_in": None
                if still
                else {"assessment_id": last.id, "commit_sha": last.commit_sha},
                "fixable": kind in FIXABLE,
                "fix": _latest_fix(conn, r["repo_id"], key),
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
    doc = conn.execute(sa.select(findings.c.doc).where(findings.c.id == finding_id)).scalar_one()
    key = finding_key(row.repo_id, doc)
    return next(
        (p for p in problems(conn, row.project_id, row.repo_id) if p["key"] == key),
        {
            "key": key,
            "finding_id": finding_id,
            "repo_id": row.repo_id,
            "title": doc.get("title"),
            "kind": finding_kind(conn, finding_id),
            **plain_words(finding_kind(conn, finding_id), doc),
            "state": "open",
            "fixed_in": None,
            "fixable": finding_kind(conn, finding_id) in FIXABLE,
            "fix": _latest_fix(conn, row.repo_id, key),
        },
    )


# --------------------------------------------------------------------------- Fix it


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
    key = finding_key(row["repo_id"], row["doc"])
    existing = (
        conn.execute(
            sa.select(fix_requests)
            .where(fix_requests.c.repo_id == row["repo_id"])
            .where(fix_requests.c.finding_key == key)
            .where(fix_requests.c.state != "failed")
        )
        .mappings()
        .first()
    )
    if existing is not None and existing["state"] not in ("drafted", "proven"):
        # idempotent: a second click returns the request in progress or the PR it opened
        return _fix_json(existing)  # type: ignore[return-value]
    org_id = project_org(conn, row["project_id"])
    if existing is None:
        # A new fix uses the plan's allowance (enforced only with the usage_limits flag on).
        # Re-running a drafted or proven request is the same fix and is not counted again.
        usage.require_allowance(conn, org_id, "fix", repo_id=row["repo_id"])
    run = 0
    if existing is not None:
        # Drafted or proven without a PR: the owner may have connected the App since. Run the
        # same request again; it keeps its key, so it still can only ever open one PR.
        fix_id = existing["id"]
        run = int(existing["updated_at"].timestamp())
        conn.execute(
            sa.update(fix_requests)
            .where(fix_requests.c.id == fix_id)
            .values(state="queued", message="Waiting for a worker.", updated_at=utcnow())
        )
    else:
        fix_id = f"fix_{ulid()}"
        conn.execute(
            sa.insert(fix_requests).values(
                id=fix_id,
                project_id=row["project_id"],
                repo_id=row["repo_id"],
                finding_id=finding_id,
                finding_key=key,
                requested_by=user_id,
                message="Waiting for a worker.",
            )
        )
    usage.record_fix(conn, fix_id=fix_id, project_id=row["project_id"], repo_id=row["repo_id"])
    jobs.enqueue(
        conn,
        "fix_request",
        {"fix_id": fix_id, "project_id": row["project_id"]},
        dedupe_key=f"fix-request:{fix_id}:{run}",
        priority=90,
        max_attempts=3,
        deadline_s=900,
        project_id=row["project_id"],
    )
    audit.record(
        conn,
        org_id=org_id,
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


def _set(fix_id: str, state: str, message: str, **values: Any) -> None:
    with transaction() as conn:
        conn.execute(
            sa.update(fix_requests)
            .where(fix_requests.c.id == fix_id)
            .values(state=state, message=message[:1000], updated_at=utcnow(), **values)
        )
    _log("fix.state", fix_id=fix_id, state=state)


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
    try:
        tar = subprocess.run(args, capture_output=True, check=True, timeout=60).stdout
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise FixError(f"Ari could not read commit {commit_sha[:12]} of this repository.") from exc
    with tarfile.open(fileobj=io.BytesIO(tar)) as archive:
        archive.extractall(dest, filter="data")
    if subdir:
        inner = dest / subdir
        for child in inner.iterdir():
            child.rename(dest / child.name)


def _proof_db() -> tuple[str, str] | None:
    """(admin URL, throwaway database name) on the isolated proof server, or None."""
    from sqlalchemy.engine import make_url

    s = get_settings()
    if s.fix_proof_database_url is None:
        return None
    url = s.fix_proof_database_url.get_secret_value()
    proof, own = make_url(url), make_url(s.database_url)
    same_server = (proof.host, proof.port) == (own.host, own.port)
    if same_server and s.app_env not in ("development", "test"):
        # Safety boundary in code: a repository's migrations never run on Ari's own server.
        raise FixError(
            "This Ari server is set up to test fixes on its own database, which it refuses to "
            "do. An operator needs to point FIX_PROOF_DATABASE_URL at a separate server."
        )
    return url, f"ari_proof_{uuid.uuid4().hex[:12]}"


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
    target = _proof_db()
    if target is None:
        return fix, None
    admin, name = target
    import psycopg
    from sqlalchemy.engine import make_url

    with psycopg.connect(
        make_url(admin).set(drivername="postgresql").render_as_string(hide_password=False),
        autocommit=True,
    ) as c:
        c.execute(f'CREATE DATABASE "{name}"')
    dsn = (
        make_url(admin)
        .set(drivername="postgresql", database=name)
        .update_query_dict({"options": f"-cstatement_timeout={PROOF_TIMEOUT_MS}"})
        .render_as_string(hide_password=False)
    )
    try:
        prove = prove_rls_fix if kind == "rls_disabled" else prove_policy_fix
        proof = prove(dsn, root, fix)
    finally:
        with psycopg.connect(
            make_url(admin).set(drivername="postgresql").render_as_string(hide_password=False),
            autocommit=True,
        ) as c:
            c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    return fix, proof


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


def _open_pr(repo: Any, commit_sha: str, branch: str, pr: Any) -> str:
    from backend.checkouts import _locked, fetch_commit
    from backend.connection_guard import github_write
    from backend.delivery import push_patch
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
        fetch_commit(repo_dir, full_name, commit_sha, token, github_web_url=s.github_web_url)
        with github_write(str(repo["id"]), iid):
            push_patch(
                repo_dir, full_name, commit_sha, _new_file_diff(pr.files), token, message, branch,
                github_web_url=s.github_web_url,
            )  # fmt: skip
    with github_write(str(repo["id"]), iid):
        return app.open_pull_request(
            iid,
            full_name,
            head=branch,
            base=str(repo["default_branch"]),
            title=pr.title[:120],
            body=pr.body,
        )


def run_fix(fix_id: str) -> dict[str, Any]:
    with transaction() as conn:
        fix = (
            conn.execute(sa.select(fix_requests).where(fix_requests.c.id == fix_id))
            .mappings()
            .first()
        )
        if fix is None or fix["state"] in ("pr_opened", "drafted", "failed"):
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
    branch = f"ari/fix-{fix['finding_key'][:16]}"
    try:
        _set(fix_id, "drafting", "Writing the fix from your migrations.")
        with tempfile.TemporaryDirectory(prefix="ari-fix-") as tmp:
            root = Path(tmp)
            _extract(fix["repo_id"], commit, root)
            _set(fix_id, "proving", "Testing the fix on a throwaway copy of your database.")
            drafted, proof = _prove(root, str(kind), table)
        if proof is None:
            _set(
                fix_id,
                "drafted",
                "Ari wrote the fix but this server has no isolated database to prove it on, so "
                "it did not open a pull request. You can copy the migration below.",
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
            _set(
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
        if repo["installation_id"] is None or repo["disconnected_at"] is not None:
            _set(
                fix_id,
                "proven",
                "The fix is proven. Connect the repository through the Ari GitHub App and press "
                "Fix it again to get it as a pull request, or copy the migration below.",
                proof=proof_json,
                files=pr.files,
            )
            return {"state": "proven"}
        _set(
            fix_id,
            "opening_pr",
            "Opening the pull request.",
            proof=proof_json,
            files=pr.files,
            branch=branch,
        )
        url = _open_pr(repo, commit, branch, pr)
    except FixError as exc:
        _set(fix_id, "failed", str(exc))
        return {"state": "failed"}
    except httpx.HTTPError as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status is None or status >= 500 or status == 429:
            _set(fix_id, "queued", "GitHub did not answer. Ari will try again shortly.")
            raise  # the queue retries with backoff; branch and PR steps are idempotent
        _set(
            fix_id,
            "failed",
            f"GitHub refused the pull request (HTTP {status}). Check the Ari GitHub App can write to this repository.",
        )
        return {"state": "failed"}
    except Exception as exc:
        from backend.checkouts import CheckoutError

        if isinstance(exc, CheckoutError):
            _set(fix_id, "failed", f"Ari could not push the fix branch: {exc}")
            return {"state": "failed"}
        log.exception("fix %s failed", fix_id)
        _set(
            fix_id,
            "failed",
            "Something went wrong on Ari's side while making this fix. Try Fix it again.",
        )
        raise PermanentJobError(ErrorCode.INTERNAL, "fix failed") from exc
    _set(
        fix_id,
        "pr_opened",
        "Pull request opened. Merge it, and Ari re-checks on the push.",
        pr_url=url,
    )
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
    return run_fix(ctx.job.payload["fix_id"])
