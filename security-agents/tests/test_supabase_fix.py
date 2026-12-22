"""The row-level-security fix is drafted deterministically and proven by executing it on a real,
empty Postgres (embedded pgserver) with Supabase's roles. Only our own fixture SQL runs here."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from security_agents.checks.supabase_fix import (
    NoFix,
    PolicyFix,
    RlsFix,
    draft_policy_fix,
    draft_rls_fix,
    prove_policy_fix,
    prove_rls_fix,
)
from security_agents.checks.supabase_pr import render_fix_pr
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
        "anon_reads_owners": ["alice", "bob"],
        "anon_updates": 2,
        "anon_inserts": 2,
        "anon_deletes": 2,
        "alice_inserts_own_rows": 1,
        "alice_inserts_bobs_rows": 1,
        "alice_deletes_own_rows": 1,
        "alice_deletes_bobs_rows": 1,
        "bob_inserts_own_rows": 1,
        "bob_inserts_alices_rows": 1,
        "bob_deletes_own_rows": 1,
        "bob_deletes_alices_rows": 1,
        "alice_reads_owners": ["alice", "bob"],
        "alice_updates_bobs_rows": 1,
        "bob_reads_owners": ["alice", "bob"],
        "bob_updates_alices_rows": 1,
        "bob_updates_own_rows": 1,
        "alice_updates_own_rows": 1,
    }
    # Strangers lose access; the owner keeps reading and changing their own row.
    assert proof.after == {
        "anon_reads": 0,
        "anon_reads_owners": [],
        "anon_updates": 0,
        "anon_inserts": 0,
        "anon_deletes": 0,
        "alice_inserts_own_rows": 1,
        "alice_inserts_bobs_rows": 0,
        "alice_deletes_own_rows": 1,
        "alice_deletes_bobs_rows": 0,
        "bob_inserts_own_rows": 1,
        "bob_inserts_alices_rows": 0,
        "bob_deletes_own_rows": 1,
        "bob_deletes_alices_rows": 0,
        "alice_reads_owners": ["alice"],
        "alice_updates_bobs_rows": 0,
        "bob_reads_owners": ["bob"],
        "bob_updates_alices_rows": 0,
        "bob_updates_own_rows": 1,
        "alice_updates_own_rows": 1,
    }

    pr = render_fix_pr([(fix, proof)], head_sha="a" * 40)
    assert pr and "Rows visible to Bob by owner — Alice, Bob → Bob" in pr.body
    assert "| Visitor | 2 → 0 | 2 → 0 | 2 → 0 |" in pr.body
    assert "| Bob, own | 1 → 1 | 1 → 1 | 1 → 1 |" in pr.body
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
    assert "after the fix someone can still update another user's row" in proof.problems


LOVABLE = (
    "create table public.notes (\n"
    "  id uuid primary key default gen_random_uuid(),\n"
    "  user_id uuid not null references auth.users (id) on delete cascade,\n"
    "  body text not null,\n"
    "  pinned boolean not null,\n"
    "  created_at timestamptz not null default now()\n"
    ");\n"
    "insert into storage.buckets (id, name, public) values ('invoices', 'invoices', true);\n"
    'create policy "own files" on storage.objects for select\n'
    "  using (auth.uid()::text = (storage.foldername(name))[1]);\n"
)


def test_the_proof_runs_on_a_typical_app_builder_migration(tmp_path: Path, dsn: str) -> None:
    """Required columns, a storage bucket and a storage policy, as app builders write them."""
    root = _repo(tmp_path, {"20250301120000_init.sql": LOVABLE})
    fix = draft_rls_fix(root, "public.notes")
    assert isinstance(fix, RlsFix)
    proof = prove_rls_fix(dsn, root, fix)
    assert proof.problems == [] and proof.proven


PROFILES = (
    "create table public.profiles (\n"
    "  id uuid primary key references auth.users (id) on delete cascade,\n"
    "  display_name text,\n"
    "  is_admin boolean not null default false\n"
    ");\n"
    "alter table public.profiles enable row level security;\n"
    'create policy "read" on public.profiles for select using (true);\n'
    'create policy "Users can update profiles" on public.profiles for update using (true);\n'
)


def test_an_open_write_policy_gets_an_owner_only_fix_proven(tmp_path: Path, dsn: str) -> None:
    root = _repo(tmp_path, {"20250301120000_profiles.sql": PROFILES})
    fix = draft_policy_fix(root, "public.profiles")
    assert isinstance(fix, PolicyFix)
    assert fix.owner_column == "id" and fix.policies == ("Users can update profiles",)
    assert fix.path.endswith("_ari_owner_policies_profiles.sql")
    assert 'drop policy "Users can update profiles" on public.profiles;' in fix.sql
    assert "(select auth.uid()) = id" in fix.sql and '"read"' not in fix.sql
    proof = prove_policy_fix(dsn, root, fix)
    assert proof.problems == [] and proof.proven
    assert proof.before["anon_updates"] == 2 and proof.before["alice_updates_bobs_rows"] == 1
    assert proof.after["anon_updates"] == 0 and proof.after["alice_updates_bobs_rows"] == 0
    assert proof.after["alice_updates_own_rows"] == 1
    pr = render_fix_pr([(fix, proof)], head_sha="a" * 40)
    assert pr
    summary = pr.body.split("<details>")[0]
    assert "Shared reads remain" in summary
    assert "Rows visible to visitors by owner — Alice, Bob → Alice, Bob" in pr.body
    assert "**Still public.**" in summary and "personal fields" in summary
    assert "Only owners could edit their rows." in summary
    assert "shared lists" not in summary
    assert proof.after["anon_reads"] == 2  # the public read the app asked for is kept
    (root / fix.path).write_text(fix.sql, encoding="utf-8")
    assert [e.kind for e in scan(root).exposures] == []


def test_an_open_write_policy_without_an_owner_is_left_to_a_person(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        {
            "1.sql": "create table public.settings (key text primary key, value text);\n"
            "alter table public.settings enable row level security;\n"
            'create policy "edit" on public.settings for update using (true);\n'
        },
    )
    result = draft_policy_fix(root, "settings")
    assert isinstance(result, NoFix) and "a person must decide" in result.reason


@pytest.mark.parametrize(("command", "condition"), [("insert", "with check"), ("delete", "using")])
def test_single_action_preserves_other_restrictions(
    tmp_path: Path, dsn: str, command: str, condition: str
) -> None:
    sql = PROFILES.replace("for update using", f"for {command} {condition}")
    root = _repo(tmp_path, {"1.sql": sql})
    fix = draft_policy_fix(root, "profiles")
    assert isinstance(fix, PolicyFix)
    proof = prove_policy_fix(dsn, root, fix)
    assert proof.proven, proof.problems
    pr = render_fix_pr([(fix, proof)], head_sha="a" * 40)
    verb = "create" if command == "insert" else "delete"
    assert pr and f"Only owners could {verb} their rows." in pr.body
    assert "could edit" not in pr.body
    assert proof.before[f"anon_{command}s"] == 2
    assert proof.after[f"anon_{command}s"] == 0
    for user in ("alice", "bob"):
        assert proof.after[f"{user}_{command}s_own_rows"] == 1
        assert proof.after[f"{user}_updates_own_rows"] == 0
    with psycopg.connect(dsn) as conn:
        assert conn.execute("select count(*) from public.profiles").fetchone() == (2,)


@pytest.mark.parametrize("command", ["insert", "delete"])
def test_proof_rejects_lost_owner_access(tmp_path: Path, dsn: str, command: str) -> None:
    from dataclasses import replace

    root = _repo(tmp_path, {"1.sql": NOTES})
    fix = draft_rls_fix(root, "notes")
    assert isinstance(fix, RlsFix)
    broken = replace(fix, sql=fix.sql + f'drop policy "notes: owners {command}" on public.notes;')
    proof = prove_rls_fix(dsn, root, broken)
    assert not proof.proven
    assert f"bob: unexpected {command} access to their own row" in proof.problems


def test_shared_reads_are_distinct_from_public_reads(tmp_path: Path, dsn: str) -> None:
    sql = PROFILES.replace("for select using", "for select to authenticated using")
    root = _repo(tmp_path, {"1.sql": sql})
    fix = draft_policy_fix(root, "profiles")
    assert isinstance(fix, PolicyFix)
    proof = prove_policy_fix(dsn, root, fix)
    assert proof.proven, proof.problems
    pr = render_fix_pr([(fix, proof)], head_sha="a" * 40)
    assert pr and "Shared reads remain" in pr.body
    assert "Still public" not in pr.body and "personal fields" not in pr.body


@pytest.mark.parametrize(
    ("latest", "expected"),
    [
        ("20261231_more.sql", "20270101000000"),
        ("20240228235959_more.sql", "20240229000000"),
        ("20251231235959_more.sql", "20260101000000"),
        ("20251102123059_more.sql", "20251102123100"),
    ],
)
def test_draft_runs_last_across_calendar_boundaries(tmp_path: Path, latest: str, expected: str) -> None:
    root = _repo(tmp_path, {"20240101000000_init.sql": NOTES, latest: "-- later"})
    fix = draft_rls_fix(root, "notes")
    assert isinstance(fix, RlsFix)
    assert Path(fix.path).name.startswith(expected + "_")
    assert Path(fix.path).name > latest


def test_mixed_versions_on_same_day(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"20250301_init.sql": PROFILES, "20250301120000_more.sql": "-- later"})
    fix = draft_policy_fix(root, "profiles")
    assert isinstance(fix, PolicyFix)
    assert Path(fix.path).name.startswith("20250302000000_")


@pytest.mark.parametrize("name", ["20260230121212_bad.sql", "99991231235959_last.sql", "9_later.sql"])
def test_no_unsafe_order_guess(tmp_path: Path, name: str) -> None:
    root = _repo(tmp_path, {name: NOTES + PROFILES})
    assert isinstance(draft_rls_fix(root, "notes"), NoFix)
    assert isinstance(draft_policy_fix(root, "profiles"), NoFix)


@pytest.mark.parametrize(
    ("command", "condition"), [("insert", "with check"), ("update", "using"), ("delete", "using")]
)
def test_no_repair_can_grant_a_previously_denied_owner_action(
    tmp_path: Path, dsn: str, command: str, condition: str
) -> None:
    sql = PROFILES.replace("for update using", f"for {command} to anon {condition}")
    root = _repo(tmp_path, {"1.sql": sql})
    fix = draft_policy_fix(root, "profiles")
    assert isinstance(fix, PolicyFix)
    proof = prove_policy_fix(dsn, root, fix)
    assert proof.before[f"anon_{command}s"] == 2
    for user in ("alice", "bob"):
        assert proof.before[f"{user}_{command}s_own_rows"] == 0
        assert proof.after[f"{user}_{command}s_own_rows"] == 1
    assert not proof.proven
    assert any("new permission" in reason for reason in proof.problems)
    assert render_fix_pr([(fix, proof)], head_sha="a" * 40) is None


def test_previously_hidden_owner_rows_cannot_become_readable(tmp_path: Path, dsn: str) -> None:
    sql = (
        NOTES
        + """
        alter table public.notes enable row level security;
        create policy visitor on public.notes for select to anon using (true);
    """
    )
    root = _repo(tmp_path, {"1.sql": sql})
    fix = draft_rls_fix(root, "notes")
    assert isinstance(fix, RlsFix)
    proof = prove_rls_fix(dsn, root, fix)
    assert not proof.proven
    for user in ("alice", "bob"):
        assert proof.before[f"{user}_reads_owners"] == []
        assert proof.after[f"{user}_reads_owners"] == [user]
        assert f"{user}: the fix would grant a new permission to read their own row" in proof.problems


@pytest.mark.parametrize(
    "schema",
    [
        PROFILES,
        PROFILES.replace(
            "id uuid primary key", "id uuid primary key default gen_random_uuid(),\n  user_id uuid not null"
        ),
    ],
)
def test_owner_change_blocks_repair_even_when_ordinary_edits_pass(
    tmp_path: Path, dsn: str, schema: str
) -> None:
    from dataclasses import replace

    root = _repo(tmp_path, {"1.sql": schema})
    fix = draft_policy_fix(root, "profiles")
    assert isinstance(fix, PolicyFix)
    broken = replace(fix, sql=fix.sql.split("with check (")[0] + "with check (true);")
    proof = prove_policy_fix(dsn, root, broken)
    assert proof.after["alice_updates_own_rows"] == 1
    assert proof.after["alice_updates_bobs_rows"] == 0
    assert not proof.proven
    for user in ("alice", "bob"):
        assert f"{user}: an edit can transfer a row to another account" in proof.problems
    assert render_fix_pr([(broken, proof)], head_sha="a" * 40) is None
    with psycopg.connect(dsn) as conn:
        assert conn.execute(f"select count(distinct {fix.owner_column}) from public.profiles").fetchone() == (
            2,
        )


def test_trigger_preserving_owner_is_not_a_transfer(tmp_path: Path, dsn: str) -> None:
    from dataclasses import replace

    schema = (
        PROFILES
        + """
    create function public.keep_owner() returns trigger language plpgsql as $$
    begin
      new.id := old.id;
      return new;
    end;
    $$;
    create trigger keep_owner before update on public.profiles
      for each row execute function public.keep_owner();
    """
    )
    root = _repo(tmp_path, {"1.sql": schema})
    fix = draft_policy_fix(root, "profiles")
    assert isinstance(fix, PolicyFix)
    guarded = replace(fix, sql=fix.sql.split("with check (")[0] + "with check (true);")
    proof = prove_policy_fix(dsn, root, guarded)
    assert proof.proven, proof.problems


def test_same_visitor_count_cannot_hide_changed_owner(tmp_path: Path, dsn: str) -> None:
    from dataclasses import replace

    schema = PROFILES.replace("display_name text", "position serial").replace(
        "for select using (true)",
        "for select using (auth.uid() is not null or position = 1)",
    )
    root = _repo(tmp_path, {"1.sql": schema})
    fix = draft_policy_fix(root, "public.profiles")
    assert isinstance(fix, PolicyFix)
    changed = replace(
        fix,
        sql=fix.sql
        + '\nalter policy "read" on public.profiles using (auth.uid() is not null or position = 2);',
    )
    proof = prove_policy_fix(dsn, root, changed)
    assert proof.before["anon_reads"] == proof.after["anon_reads"] == 1
    assert not proof.proven
    assert proof.before["anon_reads_owners"] == ["alice"]
    assert proof.after["anon_reads_owners"] == ["bob"]
    assert render_fix_pr([(changed, proof)], head_sha="a" * 40) is None
