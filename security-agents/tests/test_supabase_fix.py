"""The row-level-security fix is drafted deterministically and proven by executing it on a real,
empty Postgres (embedded pgserver) with Supabase's roles. Only our own fixture SQL runs here."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from security_agents.checks.supabase_fix import NoFix, RlsFix, draft_rls_fix, prove_rls_fix
from security_agents.checks.supabase_static import scan

pgserver = pytest.importorskip("pgserver")
psycopg = pytest.importorskip("psycopg")


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    srv = pgserver.get_server(tmp_path_factory.mktemp("pg"), cleanup_mode="stop")
    yield srv
    srv.cleanup()


@pytest.fixture
def dsn(server) -> str:  # type: ignore[no-untyped-def]
    """A fresh, empty database per test: migrations and the fix run against nothing else."""
    name = f"rls_{uuid.uuid4().hex[:12]}"
    admin = server.get_uri()
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(f'create database "{name}"')
    return psycopg.conninfo.make_conninfo(admin, dbname=name)


def _repo(tmp_path: Path, migrations: dict[str, str]) -> Path:
    folder = tmp_path / "supabase" / "migrations"
    folder.mkdir(parents=True)
    for name, sql in migrations.items():
        (folder / name).write_text(sql, encoding="utf-8")
    (tmp_path / "package.json").write_text('{"dependencies": {"@supabase/supabase-js": "^2"}}')
    return tmp_path


NOTES = (
    "create table public.notes (\n"
    "  id uuid primary key default gen_random_uuid(),\n"
    "  user_id uuid not null references auth.users(id),\n"
    "  body text,\n"
    "  created_at timestamptz not null default now()\n"
    ");\n"
)


def test_the_drafted_fix_sorts_after_existing_migrations_and_names_the_owner_column(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"20250301120000_notes.sql": NOTES})
    fix = draft_rls_fix(root, "public.notes")
    assert isinstance(fix, RlsFix)
    assert fix.owner_column == "user_id"
    assert fix.path == "supabase/migrations/20250301120001_ari_enable_rls_notes.sql"
    assert "enable row level security" in fix.sql and "(select auth.uid()) = user_id" in fix.sql


def test_no_fix_is_drafted_without_an_owner_column(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"1_t.sql": "create table public.settings (id int primary key, value text);\n"})
    result = draft_rls_fix(root, "settings")
    assert isinstance(result, NoFix) and "a person must decide" in result.reason


def test_the_fix_is_proven_on_a_real_database(tmp_path: Path, dsn: str) -> None:
    root = _repo(tmp_path, {"20250301120000_notes.sql": NOTES})
    [exposure] = scan(root).exposures
    assert exposure.kind == "rls_disabled"
    fix = draft_rls_fix(root, exposure.subject)
    assert isinstance(fix, RlsFix)
    proof = prove_rls_fix(dsn, root, fix)
    assert proof.problems == [] and proof.proven
    assert proof.before == {
        "anon_reads": 2,
        "alice_reads_owners": ["alice", "bob"],
        "alice_updates_bobs_rows": 1,
    }
    assert proof.after == {"anon_reads": 0, "alice_reads_owners": ["alice"], "alice_updates_bobs_rows": 0}
    # The new migration really sorts last, so Supabase would apply it after the table exists.
    (root / fix.path).write_text(fix.sql, encoding="utf-8")
    assert scan(root).exposures == []


def test_a_wrong_fix_is_not_proven(tmp_path: Path, dsn: str) -> None:
    root = _repo(tmp_path, {"20250301120000_notes.sql": NOTES})
    fix = draft_rls_fix(root, "notes")
    assert isinstance(fix, RlsFix)
    # RLS on, but a policy that lets every signed-in user read and change every row.
    broken = RlsFix(
        table=fix.table,
        owner_column=fix.owner_column,
        path=fix.path,
        sql=(
            "alter table public.notes enable row level security;\n"
            'create policy "all" on public.notes for all to authenticated using (true) with check (true);\n'
        ),
    )
    proof = prove_rls_fix(dsn, root, broken)
    assert not proof.proven
    assert "after the fix a user does not see exactly their own rows" in proof.problems
    assert "after the fix a user can change another user's rows" in proof.problems
