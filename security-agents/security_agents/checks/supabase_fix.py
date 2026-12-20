"""Fixes for `rls_disabled` exposures, and the executed check that proves one.

`draft_rls_fix` writes a new Supabase migration that turns on row-level security for one table
and adds owner-only policies. It only drafts a fix when the table has an obvious owner column
(`user_id uuid`, `owner_id uuid`, ...). Without one, turning RLS on with no policy would lock the
app out of its own table, so the choice is left to a person and the reason is returned.

`prove_rls_fix` applies the repository's migrations and then the fix to an empty Postgres
database with Supabase's `anon` / `authenticated` roles and `auth.uid()`, inserts one row for
each of two users, and records what each role can do before and after. A fix is proven only
when, after it, `anon` reads and changes nothing, each user reads and changes only their own
row, and before it `anon` could read both rows.

Running migrations executes repository SQL. The caller must point `prove_rls_fix` at a
throwaway database inside the assessment sandbox, never at a shared or customer database.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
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


def _advance_stamp(stamp: str) -> str:
    """Allocate a valid timestamp after a Supabase migration prefix."""
    if len(stamp) == 14:
        current = datetime.strptime(stamp, "%Y%m%d%H%M%S")
        next_time = current + timedelta(seconds=1)
    else:
        # A date followed by '_' sorts AFTER any 14 digits starting with that date.
        current = datetime.strptime(stamp[:8], "%Y%m%d")
        next_time = current + timedelta(days=1)
    return next_time.strftime("%Y%m%d%H%M%S")


def _next_migration_name(root: Path, table: str, action: str = "enable_rls") -> str | NoFix:
    folder = root / "supabase" / "migrations"
    names = [
        path.name
        for path in folder.glob("*")
        if path.suffix.lower() == ".sql" and re.match(r"[0-9]", path.name)
    ]
    latest = max(names, default="20250101000000")
    match = re.match(r"[0-9]+", latest)
    assert match
    version = match.group()
    try:
        stamp = _advance_stamp(version if len(version) >= 8 else "20250101000000")
    except (ValueError, OverflowError):
        return NoFix(table, "the latest migration has an unsupported date. Review the migration order")
    filename = f"{stamp}_ari_{action}_{table}.sql"
    if filename <= latest:
        return NoFix(table, "the proposed migration would run too early. Review the migration order")
    return f"supabase/migrations/{filename}"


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
    path = _next_migration_name(root, table)
    if isinstance(path, NoFix):
        return path
    return RlsFix(table=table, owner_column=owner, path=path, sql=sql)


# --------------------------------------------------------------------------- proof

# The parts of a Supabase database that policies rely on: the two API roles, default grants
# like a new Supabase project's, and auth.uid() reading the request's JWT subject.
SUPABASE_SHIM = """
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon nologin; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated nologin; end if;
end $$;
create schema if not exists auth;
create table if not exists auth.users (
  id uuid primary key, email text, raw_user_meta_data jsonb default '{}'::jsonb,
  created_at timestamptz default now()
);
create or replace function auth.uid() returns uuid language sql stable as
  $f$ select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $f$;
create or replace function auth.role() returns text language sql stable as
  $f$ select coalesce(nullif(current_setting('request.jwt.claim.role', true), ''), current_user) $f$;
create or replace function auth.jwt() returns jsonb language sql stable as
  $f$ select jsonb_build_object('sub', auth.uid(), 'role', auth.role()) $f$;
grant usage on schema auth to anon, authenticated;
grant execute on function auth.uid(), auth.role(), auth.jwt() to anon, authenticated;
-- Storage, as app migrations use it: buckets created by insert, policies on objects.
create schema if not exists storage;
create table if not exists storage.buckets (
  id text primary key, name text not null, owner uuid, public boolean default false,
  file_size_limit bigint, allowed_mime_types text[],
  created_at timestamptz default now(), updated_at timestamptz default now()
);
create table if not exists storage.objects (
  id uuid primary key default gen_random_uuid(), bucket_id text references storage.buckets (id),
  name text, owner uuid, metadata jsonb, created_at timestamptz default now(),
  updated_at timestamptz default now()
);
alter table storage.objects enable row level security;
create or replace function storage.foldername(name text) returns text[] language sql immutable as
  $f$ select (string_to_array(name, '/'))[1:array_length(string_to_array(name, '/'), 1) - 1] $f$;
grant usage on schema storage to anon, authenticated;
grant all on storage.buckets, storage.objects to anon, authenticated;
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
    _digest: str | None = field(default=None, init=False, repr=False)

    def _fingerprint(self, fix: RlsFix | PolicyFix) -> str:
        # Internal consistency check, not a signature or a repository attestation.
        payload = [type(fix).__name__, asdict(fix), self.table, self.before, self.after]
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(encoded).hexdigest()

    def _finish(self, fix: RlsFix | PolicyFix) -> None:
        self.proven = not self.problems and self.table == fix.table
        self._digest = self._fingerprint(fix) if self.proven else None

    def matches(self, fix: RlsFix | PolicyFix) -> bool:
        return self.proven and not self.problems and self._digest == self._fingerprint(fix)


@dataclass(frozen=True)
class _Fixture:
    alice: str
    bob: str
    insert_sql: str


def _observe(cur: Any, table: str, owner: str, fixture: _Fixture) -> dict[str, Any]:
    from psycopg.errors import InsufficientPrivilege

    def as_user(user: str | None) -> None:
        cur.execute("select set_config('request.jwt.claim.sub', %s, true)", (user or "",))
        cur.execute("set local role authenticated" if user else "set local role anon")

    def attempt(user: str | None, target: str, command: str) -> int:
        # Roll back row changes so each action starts with the same seeded rows.
        with cur.connection.transaction(force_rollback=True):
            if command == "insert":
                # Free the seeded key first, including for one-profile-per-user schemas.
                cur.execute(f"delete from public.{table} where {owner} = %s", (target,))
                if cur.rowcount != 1:
                    raise ValueError("expected one synthetic row per owner")
                sql = fixture.insert_sql
            elif command == "delete":
                sql = f"delete from public.{table} where {owner} = %s"
            else:
                sql = f"update public.{table} set {owner} = {owner} where {owner} = %s"
            as_user(user)
            try:
                cur.execute(sql, (target,))
            except InsufficientPrivilege:
                return 0
            return int(cur.rowcount)

    out: dict[str, Any] = {}
    labels = {fixture.alice: "alice", fixture.bob: "bob"}
    for name, user in (("anon", None), ("alice", fixture.alice), ("bob", fixture.bob)):
        with cur.connection.transaction(force_rollback=True):
            as_user(user)
            cur.execute(f"select {owner}::text from public.{table}")
            visible = sorted(labels.get(row[0], "other") for row in cur.fetchall())
            if user is None:
                out["anon_reads"] = len(visible)
            else:
                out[f"{name}_reads_owners"] = visible
        for command in ("insert", "update", "delete"):
            for target, person in labels.items():
                count = attempt(user, target, command)
                key = f"{name}_{command}s"
                if user is None:
                    out[key] = out.get(key, 0) + count
                else:
                    label = "own" if user == target else person + "s"
                    out[f"{key}_{label}_rows"] = count
    return out


_SAMPLES = (
    (("text", "varchar", "character varying", "citext"), "'sample'"),
    (("uuid",), "gen_random_uuid()"),
    (("int", "integer", "bigint", "smallint", "numeric", "decimal", "real", "double"), "0"),
    (("bool", "boolean"), "false"),
    (("timestamptz", "timestamp", "date"), "now()"),
    (("jsonb", "json"), "'{}'"),
)


def _sample_value(decl: str) -> str | None:
    """A SQL literal of the column's type for a test row, or None for types we cannot fill
    (enums, domains, arrays): the proof then says which column stopped it."""
    first = decl.split()[0].lower() if decl.split() else ""
    base = first.split("(")[0]
    for names, literal in _SAMPLES:
        if base in names:
            return literal
    return None


def _seed(cur: Any, root: Path, table: str, owner: str) -> _Fixture | str:
    """Supabase shim + the repository's migrations + one row per test user in ``table``.
    Returns the synthetic fixture, or the reason test rows could not be made."""
    alice, bob = str(uuid.uuid4()), str(uuid.uuid4())
    files, _ = _walk(root)
    cur.execute(SUPABASE_SHIM)
    for path in _sql_files(root, files):
        cur.execute(path.read_text(encoding="utf-8", errors="replace"))
    cur.execute("insert into auth.users (id) values (%s), (%s)", (alice, bob))
    columns = _table_columns(root, table)
    required = [
        c
        for c, d in columns.items()
        if c not in (owner, "id")
        and ("not null" in d or "primary key" in d)
        and "default" not in d
        and not d.startswith(("serial", "bigserial", "smallserial"))
        and "generated" not in d
    ]
    fillers = {c: _sample_value(columns[c]) for c in required}
    unknown = [c for c, v in fillers.items() if v is None]
    if unknown:
        return f"fixture rows need values for: {', '.join(unknown)}"
    cols, vals = [owner], ["%s"]
    if "id" in columns and owner != "id":
        cols.insert(0, "id")
        vals.insert(0, "gen_random_uuid()" if columns["id"].startswith("uuid") else "default")
    cols += required
    vals += [str(fillers[c]) for c in required]
    insert_sql = f"insert into public.{table} ({', '.join(cols)}) values ({', '.join(vals)})"
    for user in (alice, bob):
        cur.execute(insert_sql, (user,))
    return _Fixture(alice, bob, insert_sql)


def _check_owner_changes(cur: Any, proof: RlsProof, owner: str, fixture: _Fixture) -> None:
    """An owner-only edit must also check the new owner, not just the original row."""
    from psycopg.errors import InsufficientPrivilege

    for name, source, target in (
        ("alice", fixture.alice, fixture.bob),
        ("bob", fixture.bob, fixture.alice),
    ):
        if not proof.after[f"{name}_updates_own_rows"]:
            continue
        with cur.connection.transaction(force_rollback=True):
            # A unique owner column would otherwise mask an unsafe update policy.
            cur.execute(f"delete from public.{proof.table} where {owner} = %s", (target,))
            if cur.rowcount != 1:
                raise ValueError("expected one synthetic row per owner")
            cur.execute("select set_config('request.jwt.claim.sub', %s, true)", (source,))
            cur.execute("set local role authenticated")
            try:
                cur.execute(
                    f"update public.{proof.table} set {owner} = %s where {owner} = %s",
                    (target, source),
                )
            except InsufficientPrivilege:
                continue
            # An update trigger can restore the original owner even when rowcount is one.
            # Inspect as the fixture owner so a changed row cannot hide behind RLS.
            cur.execute("reset role")
            cur.execute(
                f"select count(*) filter (where {owner} = %s), count(*) filter (where {owner} = %s) "
                f"from public.{proof.table}",
                (source, target),
            )
            remaining, transferred = cur.fetchone()
            if transferred:
                proof.problems.append(f"{name}: an edit can transfer a row to another account")
            elif remaining != 1:
                proof.problems.append(f"{name}: the original owner lost their row during an edit")


def prove_rls_fix(dsn: str, root: Path, fix: RlsFix) -> RlsProof:
    """Apply migrations, then the fix, to an EMPTY throwaway database at `dsn` and record what
    `anon` and both signed-in users can do before and after. See the module docstring."""
    import psycopg

    proof = RlsProof(proven=False, table=fix.table)
    with psycopg.connect(dsn, autocommit=True) as conn, conn.cursor() as cur:
        seeded = _seed(cur, root, fix.table, fix.owner_column)
        if isinstance(seeded, str):
            proof.problems.append(seeded)
            return proof
        proof.before = _observe(cur, fix.table, fix.owner_column, seeded)
        cur.execute(fix.sql)
        proof.after = _observe(cur, fix.table, fix.owner_column, seeded)
        _check_owner_changes(cur, proof, fix.owner_column, seeded)
    if proof.before.get("anon_reads", 0) < 2:
        proof.problems.append("before the fix anon could not read both rows: the exposure did not reproduce")
    if proof.after.get("anon_reads") != 0:
        proof.problems.append("after the fix anon can still read rows")
    for user in ("alice", "bob"):
        key = f"{user}_reads_owners"
        if user in proof.after[key] and user not in proof.before[key]:
            proof.problems.append(f"{user}: the fix would grant a new permission to read their own row")
    if proof.after.get("alice_reads_owners") != ["alice"]:
        proof.problems.append("after the fix a user does not see exactly their own rows")
    if proof.after.get("bob_reads_owners") != ["bob"]:
        proof.problems.append("after the fix the second user does not see exactly their own rows")
    _check_writes(proof)
    proof._finish(fix)
    return proof


def _check_writes(proof: RlsProof, commands: tuple[str, ...] = ("all",)) -> None:
    for command in ("insert", "update", "delete"):
        required = "all" in commands or command in commands
        denied = (f"anon_{command}s", f"alice_{command}s_bobs_rows", f"bob_{command}s_alices_rows")
        if required and not any(proof.before[key] for key in denied):
            proof.problems.append(f"could not reproduce unauthorized {command} before the fix")
        if any(proof.after[key] for key in denied):
            proof.problems.append(f"after the fix someone can still {command} another user's row")
        for user in ("alice", "bob"):
            key = f"{user}_{command}s_own_rows"
            expected = 1 if required else proof.before[key]
            if proof.after[key] > proof.before[key]:
                proof.problems.append(
                    f"{user}: the fix would grant a new permission to {command} their own row"
                )
            elif proof.after[key] != expected:
                proof.problems.append(f"{user}: unexpected {command} access to their own row")


@dataclass(frozen=True)
class PolicyFix:
    table: str
    owner_column: str
    policies: tuple[str, ...]  # names of the always-true policies replaced
    path: str
    sql: str
    commands: tuple[str, ...] = ("update",)


def _owner_column(columns: dict[str, str]) -> str | None:
    owner = next((c for c in OWNER_COLUMNS if columns.get(c, "").startswith("uuid")), None)
    if owner is None and "references auth.users" in columns.get("id", "").replace('"', ""):
        return "id"  # a profiles-style table: the row's id is the user's id
    return owner


def draft_policy_fix(root: Path, table: str) -> PolicyFix | NoFix:
    """Replace every always-true INSERT/UPDATE/DELETE/ALL policy on ``table`` with one that
    compares the row's owner with the signed-in user. SELECT policies are left alone: a public
    read can be intended."""
    from .supabase_static import _POLICY

    table = table.removeprefix("public.")
    if not _SAFE_IDENT.match(table):
        return NoFix(table, "the table name needs quoting; a person should write this migration")
    columns = _table_columns(root, table)
    owner = _owner_column(columns)
    if owner is None:
        return NoFix(
            table,
            f"public.{table} has no uuid owner column ({', '.join(OWNER_COLUMNS)}, or an id that "
            "references auth.users); a person must decide who may change each row",
        )
    files, _ = _walk(root)
    found: list[tuple[str, str]] = []
    for path in _sql_files(root, files):
        text = _strip_sql_comments(path.read_text(encoding="utf-8", errors="replace"))
        for m in _POLICY.finditer(text):
            if _table_name(m.group(2), m.group(3)) != ("public", table):
                continue
            body = m.group(4)
            command = re.search(r"\bfor\s+(all|select|insert|update|delete)\b", body, re.I)
            cmd = command.group(1).lower() if command else "all"
            if cmd == "select" or not re.search(r"\b(using|with\s+check)\s*\(\s*true\s*\)", body, re.I):
                continue
            if re.search(r"\bto\s+service_role\b", body, re.I):
                continue
            found.append((m.group(1).strip('"').strip("'"), cmd))
    if not found:
        return NoFix(table, f"no always-true write policy found on public.{table}")
    who = f"(select auth.uid()) = {owner}"
    lines = [
        f"-- Added by Ari: these policies on public.{table} allowed the change for every row,",
        f"-- so any user could edit anyone's data. Each now applies only to rows whose {owner}",
        "-- is the signed-in user's id.",
    ]
    for name, cmd in found:
        quoted = name.replace('"', '""')
        lines.append(f'drop policy "{quoted}" on public.{table};')
        clause = {
            "insert": f"with check ({who})",
            "delete": f"using ({who})",
        }.get(cmd, f"using ({who}) with check ({who})")
        lines.append(f'create policy "{quoted}" on public.{table}\n  for {cmd} to authenticated {clause};')
    migration_path = _next_migration_name(root, table, "owner_policies")
    if isinstance(migration_path, NoFix):
        return migration_path
    return PolicyFix(
        table=table,
        owner_column=owner,
        policies=tuple(n for n, _ in found),
        commands=tuple(sorted({cmd for _, cmd in found})),
        path=migration_path,
        sql="\n".join(lines) + "\n",
    )


def prove_policy_fix(dsn: str, root: Path, fix: PolicyFix) -> RlsProof:
    """Like `prove_rls_fix`, for writes: before the fix a stranger or another user could change
    a row they do not own; after it nobody but the owner can, and the owner still can."""
    import psycopg

    proof = RlsProof(proven=False, table=fix.table)
    with psycopg.connect(dsn, autocommit=True) as conn, conn.cursor() as cur:
        seeded = _seed(cur, root, fix.table, fix.owner_column)
        if isinstance(seeded, str):
            proof.problems.append(seeded)
            return proof
        proof.before = _observe(cur, fix.table, fix.owner_column, seeded)
        cur.execute(fix.sql)
        proof.after = _observe(cur, fix.table, fix.owner_column, seeded)
        _check_owner_changes(cur, proof, fix.owner_column, seeded)
    for key in ("anon_reads", "alice_reads_owners", "bob_reads_owners"):
        if proof.before[key] != proof.after[key]:
            proof.problems.append(f"the write-only fix changed read access ({key})")
    _check_writes(proof, fix.commands)
    proof._finish(fix)
    return proof
