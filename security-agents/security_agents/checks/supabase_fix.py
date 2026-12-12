"""Fixes for `rls_disabled` exposures, and the executed check that proves one.

`draft_rls_fix` writes a new Supabase migration that turns on row-level security for one table
and adds owner-only policies. It only drafts a fix when the table has an obvious owner column
(`user_id uuid`, `owner_id uuid`, ...). Without one, turning RLS on with no policy would lock the
app out of its own table, so the choice is left to a person and the reason is returned.

`prove_rls_fix` applies the repository's migrations and then the fix to an empty Postgres
database with Supabase's `anon` / `authenticated` roles and `auth.uid()`, inserts one row for
each of two users, and records what each role can do before and after. A fix is proven only
when, after it, `anon` reads nothing, each user reads only their own row and cannot change the
other's, and before it `anon` could read both rows.

Running migrations executes repository SQL. The caller must point `prove_rls_fix` at a
throwaway database inside the assessment sandbox, never at a shared or customer database.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .supabase_static import _CREATE_TABLE, _sql_files, _strip_sql_comments, _table_name, _walk

OWNER_COLUMNS = ("user_id", "owner_id", "profile_id", "created_by", "author_id", "account_id")
_SAFE_IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


@dataclass(frozen=True)
class RlsFix:
    table: str
    owner_column: str
    path: str  # repository-relative path of the new migration
    sql: str


@dataclass(frozen=True)
class NoFix:
    table: str
    reason: str


def _table_columns(root: Path, table: str) -> dict[str, str]:
    """Column name -> its definition (type first) for `public.<table>`, from CREATE TABLE."""
    files, _ = _walk(root)
    for path in _sql_files(root, files):
        text = _strip_sql_comments(path.read_text(encoding="utf-8", errors="replace"))
        for m in _CREATE_TABLE.finditer(text):
            if _table_name(m.group(1), m.group(2)) != ("public", table):
                continue
            open_at = text.find("(", m.end())
            if open_at == -1:
                continue
            depth, i = 0, open_at
            while i < len(text):
                depth += {"(": 1, ")": -1}.get(text[i], 0)
                if depth == 0:
                    break
                i += 1
            body = text[open_at + 1 : i]
            columns: dict[str, str] = {}
            for part in re.split(r",(?![^()]*\))", body):
                words = part.strip().split()
                if len(words) >= 2 and words[0].lower() not in {
                    "constraint",
                    "primary",
                    "unique",
                    "foreign",
                    "check",
                    "exclude",
                }:
                    columns[words[0].strip('"').lower()] = " ".join(words[1:]).lower()
            return columns
    return {}


def _next_migration_name(root: Path, table: str) -> str:
    """A name that sorts after every existing migration (Supabase applies them by name)."""
    folder = root / "supabase" / "migrations"
    stamps = [
        int(m.group(1))
        for p in (folder.glob("*.sql") if folder.is_dir() else [])
        if (m := re.match(r"^(\d{8,14})", p.name))
    ]
    stamp = max(stamps, default=20250101000000)
    stamp = int(str(stamp).ljust(14, "0")) + 1
    return f"supabase/migrations/{stamp}_ari_enable_rls_{table}.sql"


def draft_rls_fix(root: Path, table: str) -> RlsFix | NoFix:
    table = table.removeprefix("public.")
    if not _SAFE_IDENT.match(table):
        return NoFix(table, "the table name needs quoting; a person should write this migration")
    columns = _table_columns(root, table)
    if not columns:
        return NoFix(table, f"could not find the CREATE TABLE statement for public.{table}")
    owner = next((c for c in OWNER_COLUMNS if columns.get(c, "").startswith("uuid")), None)
    if owner is None:
        return NoFix(
            table,
            f"public.{table} has no uuid owner column ({', '.join(OWNER_COLUMNS)}); turning on "
            "row-level security without a policy would stop the app reading it, so a person "
            "must decide who may see each row",
        )
    who = f"(select auth.uid()) = {owner}"
    sql = (
        f"-- Added by Ari: public.{table} had row-level security off, so anyone with the\n"
        f"-- project's public anon key could read and change every row.\n"
        f"-- Each signed-in user can now reach only rows whose {owner} is their own id.\n"
        f"alter table public.{table} enable row level security;\n\n"
        f'create policy "{table}: owners read" on public.{table}\n'
        f"  for select to authenticated using ({who});\n"
        f'create policy "{table}: owners insert" on public.{table}\n'
        f"  for insert to authenticated with check ({who});\n"
        f'create policy "{table}: owners update" on public.{table}\n'
        f"  for update to authenticated using ({who}) with check ({who});\n"
        f'create policy "{table}: owners delete" on public.{table}\n'
        f"  for delete to authenticated using ({who});\n"
    )
    return RlsFix(table=table, owner_column=owner, path=_next_migration_name(root, table), sql=sql)


# --------------------------------------------------------------------------- proof

# The parts of a Supabase database that policies rely on: the two API roles, default grants
# like a new Supabase project's, and auth.uid() reading the request's JWT subject.
SUPABASE_SHIM = """
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon nologin; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated nologin; end if;
end $$;
create schema if not exists auth;
create table if not exists auth.users (id uuid primary key);
create or replace function auth.uid() returns uuid language sql stable as
  $f$ select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $f$;
grant usage on schema auth to anon, authenticated;
grant execute on function auth.uid() to anon, authenticated;
grant usage on schema public to anon, authenticated;
alter default privileges in schema public grant all on tables to anon, authenticated;
"""


@dataclass
class RlsProof:
    proven: bool
    table: str
    before: dict[str, Any] = field(default_factory=dict)
    after: dict[str, Any] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)


def _observe(cur: Any, table: str, owner: str, alice: str, bob: str) -> dict[str, Any]:
    def as_role(role: str, sub: str | None) -> None:
        cur.execute("reset role")
        cur.execute("select set_config('request.jwt.claim.sub', %s, false)", (sub or "",))
        cur.execute(f"set role {role}")

    out: dict[str, Any] = {}
    as_role("anon", None)
    cur.execute(f"select count(*) from public.{table}")
    out["anon_reads"] = cur.fetchone()[0]
    as_role("authenticated", alice)
    cur.execute(f"select {owner}::text from public.{table}")
    out["alice_reads_owners"] = sorted("alice" if r[0] == alice else "bob" for r in cur.fetchall())
    cur.execute(f"update public.{table} set {owner} = {owner} where {owner} = %s", (bob,))
    out["alice_updates_bobs_rows"] = cur.rowcount
    cur.execute("reset role")
    return out


def prove_rls_fix(dsn: str, root: Path, fix: RlsFix) -> RlsProof:
    """Apply migrations, then the fix, to an EMPTY throwaway database at `dsn` and record what
    `anon` and a signed-in user can do before and after. See the module docstring."""
    import psycopg

    proof = RlsProof(proven=False, table=fix.table)
    alice, bob = str(uuid.uuid4()), str(uuid.uuid4())
    files, _ = _walk(root)
    with psycopg.connect(dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(SUPABASE_SHIM)
        for path in _sql_files(root, files):
            cur.execute(path.read_text(encoding="utf-8", errors="replace"))
        cur.execute("insert into auth.users (id) values (%s), (%s)", (alice, bob))
        columns = _table_columns(root, fix.table)
        required = [
            c
            for c, d in columns.items()
            if c not in (fix.owner_column, "id")
            and ("not null" in d or "primary key" in d)
            and "default" not in d
            and not d.startswith(("serial", "bigserial", "smallserial"))
            and "generated" not in d
        ]
        if required:
            proof.problems.append(f"fixture rows need values for: {', '.join(required)}")
            return proof
        id_value = "gen_random_uuid()" if columns.get("id", "").startswith("uuid") else "default"
        cols = (["id"] if "id" in columns else []) + [fix.owner_column]
        vals = ([id_value] if "id" in columns else []) + ["%s"]
        for user in (alice, bob):
            cur.execute(
                f"insert into public.{fix.table} ({', '.join(cols)}) values ({', '.join(vals)})",
                (user,),
            )
        proof.before = _observe(cur, fix.table, fix.owner_column, alice, bob)
        cur.execute(fix.sql)
        proof.after = _observe(cur, fix.table, fix.owner_column, alice, bob)
    if proof.before.get("anon_reads", 0) < 2:
        proof.problems.append("before the fix anon could not read both rows: the exposure did not reproduce")
    if proof.after.get("anon_reads") != 0:
        proof.problems.append("after the fix anon can still read rows")
    if proof.after.get("alice_reads_owners") != ["alice"]:
        proof.problems.append("after the fix a user does not see exactly their own rows")
    if proof.after.get("alice_updates_bobs_rows") != 0:
        proof.problems.append("after the fix a user can change another user's rows")
    proof.proven = not proof.problems
    return proof
