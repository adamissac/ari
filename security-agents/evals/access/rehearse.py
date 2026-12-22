"""Produce a real worker-shaped proof on a private temporary PostgreSQL server."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pgserver

from security_agents.checks.supabase_fix import RlsFix, draft_rls_fix, prove_rls_fix


def main():
    with TemporaryDirectory() as temp:
        root = Path(temp)
        folder = root / "supabase" / "migrations"
        folder.mkdir(parents=True)
        (folder / "20250301120000_notes.sql").write_text(
            "create table public.notes (id uuid primary key default gen_random_uuid(), "
            "user_id uuid not null references auth.users(id), body text);\n"
        )
        fix = draft_rls_fix(root, "public.notes")
        if not isinstance(fix, RlsFix):
            raise RuntimeError("No draft")
        data = root / "pg"
        data.mkdir()
        server = pgserver.get_server(str(data), cleanup_mode="stop")
        try:
            proof = prove_rls_fix(server.get_uri(), root, fix)
            print(
                json.dumps(
                    {k: getattr(proof, k) for k in ("proven", "before", "after", "problems")}, indent=2
                )
            )
            if not proof.proven:
                raise SystemExit(1)
        finally:
            server.cleanup()


if __name__ == "__main__":
    main()
