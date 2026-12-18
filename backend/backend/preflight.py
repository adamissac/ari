"""Deployment preflight: fail fast on bad configuration or unmigrated databases.

    hackatl-preflight             # config validation + migration status (exit 1 on error)
    hackatl-preflight --config    # configuration only (no DB required)

The API and worker entrypoints run the same checks before serving, so a staging
deploy with a missing secret or a skipped migration stops at boot instead of
degrading in production. In development/test nothing here blocks startup.
"""

from __future__ import annotations

import argparse
import logging
import os
from dataclasses import dataclass, field

import sqlalchemy as sa
from alembic.script import ScriptDirectory

from backend.migrate import alembic_config
from backend.settings import Settings, get_settings

log = logging.getLogger("backend.preflight")

# Credentials that appear in docker-compose.yml / .env.example. They are fine on a
# developer laptop; they must never authenticate a staging or production database.
_LOCAL_DB_CREDENTIALS = ("app-local-only", "app:app@", "app:replace-me@")


@dataclass
class PreflightResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def render(self) -> str:
        lines = [f"[ERROR] {e}" for e in self.errors]
        lines += [f"[WARN]  {w}" for w in self.warnings]
        lines.append("preflight: FAIL" if self.errors else "preflight: PASS")
        return "\n".join(lines)


def _secret_value(value: object) -> str:
    if value is None:
        return ""
    get = getattr(value, "get_secret_value", None)
    return get() if callable(get) else str(value)


def validate_config(s: Settings, *, worker: bool = False) -> PreflightResult:
    """Static configuration checks. Errors only outside development/test."""
    r = PreflightResult()
    if s.is_dev:
        return r

    env = s.app_env
    if s.auth_dev_login_enabled:
        r.errors.append(f"AUTH_DEV_LOGIN_ENABLED=true must never reach {env}")
    if s.security_sandbox == "local-dev":
        r.errors.append(f"SECURITY_SANDBOX=local-dev must never reach {env}")
    if any(cred in s.database_url for cred in _LOCAL_DB_CREDENTIALS):
        r.errors.append(f"DATABASE_URL still carries local-only credentials in {env}")
    if not s.database_url.startswith(("postgresql://", "postgresql+psycopg://")):
        r.errors.append("DATABASE_URL is not a PostgreSQL URL")

    if s.llm_provider == "open":
        from backend.llm_open import configured_chain

        try:
            chain = configured_chain(s)
        except ValueError as e:
            chain = []
            r.errors.append(str(e))
        if not chain:
            r.errors.append(f"LLM_PROVIDER=open needs GROQ_API_KEY or OPENROUTER_API_KEY in {env}")
        else:
            r.warnings.append(
                "LLM_PROVIDER=open: agents run on free open-weight models "
                f"({', '.join(e.label for e in chain)}), not Claude"
            )
    elif not _secret_value(s.anthropic_api_key):
        r.errors.append(f"ANTHROPIC_API_KEY is required in {env}")
    if not s.github_app_id or not (
        _secret_value(s.github_app_private_key) or _secret_value(s.github_app_private_key_path)
    ):
        r.errors.append(f"GitHub App credentials are required in {env} (APP_ID + private key)")
    if not _secret_value(s.github_webhook_secret):
        r.errors.append(f"GITHUB_WEBHOOK_SECRET is required in {env}")
    if not (s.github_oauth_client_id and _secret_value(s.github_oauth_client_secret)):
        r.errors.append(f"GitHub OAuth client id/secret are required in {env} (user sign-in)")

    if not s.artifact_store_uri:
        r.errors.append("ARTIFACT_STORE_URI is empty; artifacts would not persist")
    elif s.artifact_store_uri.startswith("file://") and env == "production":
        r.warnings.append(
            "ARTIFACT_STORE_URI is a local path in production; confirm it is a mounted volume"
        )

    if s.test_login_token_sha256:
        r.warnings.append(
            "TEST_LOGIN_TOKEN_SHA256 set: test-only sign-in is ON for "
            + (s.test_login_repos or "no repositories")
        )
    if not _secret_value(s.ops_token):
        r.warnings.append("OPS_TOKEN unset: /api/v1/ops/status stays disabled in this environment")
    if not _secret_value(s.alert_webhook_url):
        r.warnings.append("ALERT_WEBHOOK_URL unset: no critical-failure alerting")
    if not _secret_value(s.control_secret_key):
        r.warnings.append(
            "CONTROL_SECRET_KEY unset: Live Defense control-channel secrets are stored plaintext"
        )
    else:
        try:
            from cryptography.fernet import Fernet

            Fernet(s.control_secret_key.get_secret_value().encode())  # type: ignore[union-attr]
        except ValueError:
            r.errors.append("CONTROL_SECRET_KEY is not a valid Fernet key")
    for name in ("api_base_url", "frontend_origin"):
        if not getattr(s, name).startswith("https://"):
            r.warnings.append(f"{name.upper()} is not https ({getattr(s, name)})")

    if env == "staging":
        _staging_isolation(s, r)

    return r


def _staging_isolation(s: Settings, r: PreflightResult) -> None:
    """A staging pilot must not share production endpoints and must stay recommendation-only."""
    targets = {
        "API_BASE_URL": s.api_base_url,
        "FRONTEND_ORIGIN": s.frontend_origin,
        "DATABASE_URL": s.database_url,
        "MIGRATION_DATABASE_URL": s.migration_database_url or "",
    }
    for host in s.production_host_list():
        for name, value in targets.items():
            if host in value.lower():
                r.errors.append(f"{name} points at production host {host} in staging")
    if not s.recommendation_only:
        r.errors.append("PILOT_RECOMMENDATION_ONLY=false must never reach staging")
    if s.allow_auto_delivery:
        r.errors.append("ALLOW_AUTO_DELIVERY=true must never reach staging")
    if not _secret_value(s.ops_token):
        r.errors.append("OPS_TOKEN is required in staging (stuck-work monitoring)")


@dataclass
class MigrationStatus:
    current: list[str]
    expected: list[str]
    pending: list[str]

    @property
    def at_head(self) -> bool:
        return not self.pending and set(self.current) == set(self.expected)


def migration_status(conn: sa.Connection) -> MigrationStatus:
    scripts = ScriptDirectory.from_config(alembic_config())
    expected = list(scripts.get_heads())
    try:
        rows = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalars().all()
    except sa.exc.ProgrammingError:
        rows = []
    current = list(rows)
    pending = [h for h in expected if h not in current]
    return MigrationStatus(current=current, expected=expected, pending=pending)


def check_migrations() -> PreflightResult:
    """Compare alembic_version with the code's heads. Needs a reachable database."""
    r = PreflightResult()
    try:
        from backend.db import get_engine

        with get_engine().begin() as conn:
            status = migration_status(conn)
    except Exception as exc:
        r.errors.append(f"database unreachable for migration check: {type(exc).__name__}")
        return r
    if not status.current:
        r.errors.append(
            "database has no alembic_version: run `hackatl-migrate` before starting services"
        )
    elif status.pending:
        r.errors.append(
            f"database is behind code heads {status.expected} (at {status.current}): "
            "run `hackatl-migrate`"
        )
    return r


# Set by deploy/railway/start.sh once its own `hackatl-preflight` has reported. Every process
# it then starts (API, worker pool, each on-demand worker) runs the same checks, and before
# this each printed every warning to stderr again, which the platform shows at error level.
REPORTED_ENV = "PREFLIGHT_REPORTED"

# Set for a worker that re-executes itself (worker._restart) or is started by the worker
# pool. The migration check passed when the first process started; a newer deploy may have
# migrated the database since, and exiting on that would make the supervisor stop this
# container before its planned handoff.
RECYCLED_ENV = "WORKER_RECYCLED"


def _already_reported() -> bool:
    return bool(os.environ.get(REPORTED_ENV) or os.environ.get(RECYCLED_ENV))


def _report(result: PreflightResult, *, warnings: bool = True) -> None:
    """Warnings at warning level, once per boot; errors always, at error level."""
    if warnings and not _already_reported():
        for w in result.warnings:
            log.warning("preflight: %s", w)
    for e in result.errors:
        log.error("preflight: %s", e)


def run(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="hackatl-preflight")
    p.add_argument("--config", action="store_true", help="configuration checks only (no DB)")
    p.add_argument("--worker", action="store_true", help="include worker-only requirements")
    args = p.parse_args(argv)

    result = validate_config(get_settings(), worker=args.worker)
    if not args.config:
        mig = check_migrations()
        result.errors += mig.errors
        result.warnings += mig.warnings
    if logging.getLogger().handlers:  # an entrypoint configured logging: leveled records
        _report(result)
        print("preflight: FAIL" if result.errors else "preflight: PASS", flush=True)
    else:
        print(result.render())
    return 0 if result.ok else 1


def require_config(*, worker: bool = False) -> None:
    """Entrypoint guard: exit loudly when the environment is misconfigured."""
    result = validate_config(get_settings(), worker=worker)
    _report(result)
    if not result.ok:
        raise SystemExit("preflight configuration check failed")


def require_migrated() -> None:
    """Worker guard: refuse to claim jobs on a schema the code did not migrate."""
    result = check_migrations()
    _report(result)
    if not result.ok:
        raise SystemExit("preflight migration check failed")
