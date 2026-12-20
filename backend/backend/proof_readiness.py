"""Run python -m backend.proof_readiness on the worker before enabling repairs.

Use only a dedicated disposable PostgreSQL cluster. The worker creates the
standard API roles there if missing. No repository or customer data is used.
"""

from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy.engine import make_url

from backend import fixes
from backend.settings import get_settings


def verify() -> None:
    from security_agents.checks.supabase_fix import RlsFix, draft_rls_fix, prove_rls_fix

    settings = get_settings()
    admin = fixes._proof_db()
    if not admin:
        raise RuntimeError("Missing proof server")
    own = [settings.database_url]
    if settings.migration_database_url:
        own.append(settings.migration_database_url)
    # Even local rehearsals require a second cluster.
    fixes._check_proof_server(admin, own, strict=not settings.is_dev)
    with TemporaryDirectory() as directory:
        root = Path(directory)
        migrations = root / "supabase" / "migrations"
        migrations.mkdir(parents=True)
        (migrations / "20250301120000_notes.sql").write_text(
            "create table public.notes (id uuid primary key default gen_random_uuid(), "
            "user_id uuid not null references auth.users(id), body text);\n"
        )
        fix = draft_rls_fix(root, "public.notes")
        if not isinstance(fix, RlsFix):
            raise RuntimeError("Could not draft synthetic repair")

        def run(dsn: str) -> tuple[str, str]:
            url = make_url(dsn)
            if not url.database or not url.username:
                raise RuntimeError("Missing temporary database or role")
            if not prove_rls_fix(dsn, root, fix).proven:
                raise RuntimeError("Synthetic proof failed")
            return url.database, url.username

        database, role = fixes._run_proof(admin, run)
    with fixes._connect(admin) as conn:
        if conn.execute(
            "SELECT EXISTS (SELECT FROM pg_database WHERE datname = %s) "
            "OR EXISTS (SELECT FROM pg_roles WHERE rolname = %s)",
            (database, role),
        ).fetchone()[0]:
            raise RuntimeError("Proof cleanup incomplete")


def main() -> int:
    try:
        verify()
    except Exception as exc:
        print(
            f"Repair verification failed ({type(exc).__name__}). Check isolation, permissions and cleanup."
        )
        return 1
    print("Synthetic repair verified. Temporary database and login removed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
