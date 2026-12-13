"""Static Supabase exposure checks on small repositories built the way AI app builders export them."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from security_agents.checks.supabase_static import is_supabase_app, scan


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return tmp_path


def _jwt(role: str) -> str:
    """A syntactically valid, unsigned test token; built here so no key-shaped literal is committed."""

    def part(obj: dict[str, str]) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")

    return f"{part({'alg': 'HS256', 'typ': 'JWT'})}.{part({'iss': 'supabase', 'role': role})}.c2lnbmF0dXJlLXRlc3Q"


PKG = json.dumps({"dependencies": {"@supabase/supabase-js": "^2.45.0", "react": "^18", "vite": "^5"}})


def _kinds(result) -> list[tuple[str, str]]:  # type: ignore[no-untyped-def]
    return [(e.kind, e.subject) for e in result.exposures]


def test_a_table_without_rls_is_flagged_and_one_with_rls_is_not(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        {
            "package.json": PKG,
            "supabase/migrations/20250101000000_init.sql": (
                "-- notes app\n"
                "create table public.notes (\n  id uuid primary key,\n  user_id uuid,\n  body text\n);\n"
                'create table if not exists "profiles" (id uuid primary key);\n'
                "alter table public.profiles enable row level security;\n"
                "create table auth_audit.log (id int);  -- not in public\n"
            ),
        },
    )
    result = scan(root)
    assert result.is_supabase_app
    assert _kinds(result) == [("rls_disabled", "public.notes")]
    [notes] = result.exposures
    assert (notes.path, notes.line, notes.end_line) == ("supabase/migrations/20250101000000_init.sql", 2, 6)
    assert notes.cwe == "CWE-862" and notes.confidence == "high"
    assert "without signing in" in notes.explanation


def test_rls_follows_migration_order_including_later_disable_and_drop(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        {
            "package.json": PKG,
            "supabase/migrations/20250101_a.sql": (
                "create table todos (id int);\nalter table todos enable row level security;\n"
                "create table scratch (id int);\n"
            ),
            "supabase/migrations/20250202_b.sql": (
                "alter table only public.todos disable row level security;\ndrop table scratch;\n"
            ),
        },
    )
    [todos] = scan(root).exposures
    assert (todos.kind, todos.subject) == ("rls_disabled", "public.todos")
    assert (todos.path, todos.line) == ("supabase/migrations/20250202_b.sql", 1)  # cites the disable


def test_commented_out_rls_does_not_count(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        {
            "supabase/config.toml": "[api]\n",
            "supabase/migrations/1_init.sql": (
                "create table orders (id int);\n"
                "-- alter table orders enable row level security;\n"
                "/* alter table orders enable row level security; */\n"
            ),
        },
    )
    assert _kinds(scan(root)) == [("rls_disabled", "public.orders")]


def test_write_policy_with_true_is_flagged_but_public_read_is_not(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        {
            "package.json": PKG,
            "supabase/migrations/1.sql": (
                "create table posts (id int, user_id uuid);\n"
                "alter table posts enable row level security;\n"
                'create policy "read all" on posts for select using (true);\n'
                'create policy "anyone edits" on public.posts for update to anon using (true);\n'
                'create policy "owner inserts" on posts for insert with check (auth.uid() = user_id);\n'
                'create policy "svc" on posts for all to service_role using (true);\n'
            ),
        },
    )
    [policy] = scan(root).exposures
    assert (policy.kind, policy.subject, policy.line) == ("policy_allows_all", "public.posts", 4)
    assert policy.confidence == "high"  # granted to anon


def test_public_view_without_security_invoker_is_flagged(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        {
            "package.json": PKG,
            "supabase/migrations/1.sql": (
                "create table t (id int);\nalter table t enable row level security;\n"
                "create view public.leaky as select * from t;\n"
                "create view safe with (security_invoker = true) as select * from t;\n"
                "create view private.internal as select * from t;\n"
            ),
        },
    )
    assert _kinds(scan(root)) == [("view_bypasses_rls", "public.leaky")]


def test_public_bucket_confidence_follows_its_name(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        {
            "package.json": PKG,
            "supabase/migrations/1.sql": (
                "insert into storage.buckets (id, name, public) values ('avatars', 'avatars', true);\n"
                "insert into storage.buckets (id, name, public) values ('invoices', 'invoices', true);\n"
                "insert into storage.buckets (id, name, public) values ('private', 'private', false);\n"
            ),
        },
    )
    got = sorted((e.subject, e.confidence) for e in scan(root).exposures)
    # Public avatars are often intended; public invoices are likely a mistake.
    assert got == [("storage:avatars", "low"), ("storage:invoices", "medium")]


def test_service_role_and_secrets_with_browser_prefixes_are_flagged(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        {
            "package.json": PKG,
            "src/lib/supabase.ts": (
                "import { createClient } from '@supabase/supabase-js'\n"
                "export const admin = createClient(import.meta.env.VITE_SUPABASE_URL,\n"
                "  import.meta.env.VITE_SUPABASE_SERVICE_ROLE_KEY)\n"
                "export const pub = import.meta.env.VITE_SUPABASE_ANON_KEY\n"
            ),
            "src/ai.ts": "const key = import.meta.env.VITE_OPENAI_API_KEY\n",
            "supabase/functions/admin/index.ts": "Deno.env.get('SUPABASE_SERVICE_ROLE_KEY')\n",
        },
    )
    got = {(e.kind, e.subject, e.path, e.line) for e in scan(root).exposures}
    assert got == {
        ("service_role_in_client", "VITE_SUPABASE_SERVICE_ROLE_KEY", "src/lib/supabase.ts", 3),
        ("secret_in_client_env", "VITE_OPENAI_API_KEY", "src/ai.ts", 1),
    }


def test_a_committed_service_role_jwt_is_flagged_without_copying_it(tmp_path: Path) -> None:
    secret, anon = _jwt("service_role"), _jwt("anon")
    root = _repo(
        tmp_path,
        {
            "package.json": PKG,
            ".env": f"SUPABASE_URL=https://x.supabase.co\nSUPABASE_KEY={secret}\n",
            ".env.example": f"SUPABASE_KEY={secret}\n",  # examples are documentation
            "src/client.ts": f"const anon = '{anon}'\n",  # the anon key is meant to be public
        },
    )
    [leak] = scan(root).exposures
    assert (leak.kind, leak.cwe, leak.path, leak.line) == ("service_role_in_client", "CWE-798", ".env", 2)
    assert secret not in json.dumps(leak.__dict__)


def test_build_output_and_dependencies_are_not_scanned(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        {
            "package.json": PKG,
            "node_modules/pkg/index.js": "process.env.NEXT_PUBLIC_STRIPE_SECRET_KEY\n",
            "dist/assets/index.js": "VITE_OPENAI_API_KEY\n",
        },
    )
    assert scan(root).exposures == []


def test_a_python_app_is_not_a_supabase_app(tmp_path: Path) -> None:
    root = _repo(
        tmp_path, {"app/main.py": "from fastapi import FastAPI\n", "schema.sql": "create table x (id int);\n"}
    )
    result = scan(root)
    assert not is_supabase_app(root) and not result.is_supabase_app
    assert result.exposures == []


@pytest.mark.parametrize("cwe", ["CWE-862", "CWE-863", "CWE-552", "CWE-522", "CWE-798"])
def test_every_cwe_used_is_accepted_by_the_hypothesis_contract(cwe: str) -> None:
    from standards.mapping import check_cwe

    entry = check_cwe(cwe)
    assert entry.status == "active" and entry.detail.get("kind", "").lower() == "weakness"


def test_a_later_migration_that_drops_an_open_policy_clears_it(tmp_path: Path) -> None:
    table = (
        "create table public.profiles (id uuid primary key);\n"
        "alter table public.profiles enable row level security;\n"
        'create policy "edit" on public.profiles for update using (true);\n'
    )
    fixed = _repo(
        tmp_path / "fixed",
        {
            "package.json": PKG,
            "supabase/migrations/1_init.sql": table,
            "supabase/migrations/2_fix.sql": 'drop policy "edit" on public.profiles;\n'
            'create policy "edit" on public.profiles for update using (auth.uid() = id);\n',
        },
    )
    assert scan(fixed).exposures == []
    reopened = _repo(
        tmp_path / "reopened",
        {
            "package.json": PKG,
            "supabase/migrations/1_init.sql": table,
            "supabase/migrations/2_fix.sql": 'drop policy if exists "edit" on public.profiles;\n'
            'create policy "edit" on public.profiles for update using (true);\n',
        },
    )
    [again] = scan(reopened).exposures
    assert again.kind == "policy_allows_all" and again.path == "supabase/migrations/2_fix.sql"
