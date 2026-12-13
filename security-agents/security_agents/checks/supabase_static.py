"""Deterministic exposure checks for Supabase apps (the usual Lovable / Bolt / Cursor export).

These apps are a browser bundle that talks to Supabase directly with the public `anon` key, so
the database's row-level security (RLS) is the only thing between a visitor and every row. They
have no server routes Ari can start, so the seven agents skip them; these checks read the
repository instead and need no running app.

Everything here is static and read-only. Each result is a *flagged* weakness with the file and
line that shows it, never a confirmed exploit: nothing was executed against a database.
A secret's value is never copied into a result.

Checks:
- `rls_disabled`        a table created in the `public` schema without `enable row level security`
                        (or with it disabled again later);
- `policy_allows_all`   a policy whose `using` / `with check` is `true` for writes;
- `view_bypasses_rls`   a `public` view without `security_invoker`, which reads as its owner;
- `service_role_in_client`  the `service_role` key named in a browser-exposed variable, or a
                        service-role JWT committed in a file;
- `secret_in_client_env`    a secret-looking variable with a browser prefix (`VITE_`,
                        `NEXT_PUBLIC_`, `EXPO_PUBLIC_`, `REACT_APP_`), which bundlers inline;
- `public_bucket`       a storage bucket created public (often fine for avatars; needs a look).
"""

from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

Kind = Literal[
    "rls_disabled",
    "policy_allows_all",
    "view_bypasses_rls",
    "service_role_in_client",
    "secret_in_client_env",
    "public_bucket",
]

MAX_FILES = 4000
MAX_BYTES = 512_000
_SKIP_DIRS = {
    ".git",
    "node_modules",
    "dist",
    "build",
    ".next",
    ".vercel",
    ".turbo",
    "coverage",
    ".venv",
    "venv",
    "__pycache__",
}
_CODE_EXT = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte", ".astro", ".html"}
_ENV_NAMES = re.compile(r"^\.env(\..+)?$")
# Variables a bundler inlines into browser code.
_PUBLIC_PREFIX = r"(?:VITE_|NEXT_PUBLIC_|EXPO_PUBLIC_|REACT_APP_|PUBLIC_|NUXT_PUBLIC_)"
_PUBLIC_VAR = re.compile(rf"\b({_PUBLIC_PREFIX}[A-Z0-9_]{{2,80}})\b")
_SECRETISH = re.compile(
    r"SERVICE_ROLE|SECRET|PRIVATE_KEY|PASSWORD|OPENAI_API_KEY|ANTHROPIC_API_KEY|"
    r"GEMINI_API_KEY|GROQ_API_KEY|STRIPE_SECRET|STRIPE_SK|RESEND_API_KEY|SENDGRID_API_KEY|"
    r"TWILIO_AUTH_TOKEN|DATABASE_URL|DB_URL|ADMIN_KEY"
)
# Names that end in KEY but are meant to be public.
_PUBLIC_OK = re.compile(r"ANON_KEY|PUBLISHABLE|PUBLIC_KEY|SITE_KEY|MEASUREMENT_ID|_URL$")
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.(eyJ[A-Za-z0-9_-]{8,})\.[A-Za-z0-9_-]{8,}")

_IDENT = r'(?:"[^"]+"|[A-Za-z_][A-Za-z0-9_$]*)'
_QUALIFIED = rf"({_IDENT})(?:\s*\.\s*({_IDENT}))?"
_CREATE_TABLE = re.compile(rf"\bcreate\s+(?:unlogged\s+)?table\s+(?:if\s+not\s+exists\s+)?{_QUALIFIED}", re.I)
_RLS = re.compile(
    rf"\balter\s+table\s+(?:if\s+exists\s+)?(?:only\s+)?{_QUALIFIED}\s+(enable|disable)\s+row\s+level\s+security",
    re.I,
)
_DROP_TABLE = re.compile(rf"\bdrop\s+table\s+(?:if\s+exists\s+)?{_QUALIFIED}", re.I)
_CREATE_VIEW = re.compile(
    rf"\bcreate\s+(?:or\s+replace\s+)?(?:materialized\s+)?view\s+(?:if\s+not\s+exists\s+)?{_QUALIFIED}([^;]*)",
    re.I,
)
_PRIVATE_BUCKET = re.compile(
    r"invoice|receipt|document|doc|private|upload|attachment|contract|statement|kyc|"
    r"passport|identity|medical|health|payslip|tax|backup|export",
    re.I,
)
_DROP_POLICY = re.compile(
    rf"\bdrop\s+policy\s+(?:if\s+exists\s+)?({_IDENT}|'[^']*')\s+on\s+{_QUALIFIED}",
    re.I,
)
_POLICY = re.compile(
    rf"\bcreate\s+policy\s+({_IDENT}|'[^']*')\s+on\s+{_QUALIFIED}([^;]*)",
    re.I,
)
_BUCKET_SQL = re.compile(r"\binsert\s+into\s+storage\s*\.\s*buckets\b([^;]*)", re.I)


@dataclass(frozen=True)
class Exposure:
    kind: Kind
    cwe: str
    check_category: str
    confidence: Literal["low", "medium", "high"]
    path: str
    line: int
    end_line: int
    subject: str
    title: str
    explanation: str
    fix: str


@dataclass
class ScanResult:
    is_supabase_app: bool
    files_scanned: int = 0
    exposures: list[Exposure] = field(default_factory=list)
    truncated: bool = False


# --------------------------------------------------------------------------- helpers


def _strip_sql_comments(sql: str) -> str:
    """Blank out `--` and `/* */` comments, keeping offsets (and so line numbers) stable."""

    def blank(m: re.Match[str]) -> str:
        return re.sub(r"[^\n]", " ", m.group(0))

    sql = re.sub(r"/\*.*?\*/", blank, sql, flags=re.S)
    return re.sub(r"--[^\n]*", blank, sql)


def _unquote(name: str | None) -> str:
    return (name or "").strip().strip('"').lower()


def _table_name(first: str, second: str | None) -> tuple[str, str]:
    """(schema, table); an unqualified name is in `public`, Supabase's default search path."""
    return (_unquote(first), _unquote(second)) if second else ("public", _unquote(first))


def _line_at(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _statement_end(text: str, start: int) -> int:
    end = text.find(";", start)
    return _line_at(text, end if end != -1 else len(text) - 1)


def _walk(root: Path) -> tuple[list[Path], bool]:
    out: list[Path] = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if any(part in _SKIP_DIRS for part in rel.parts[:-1]) or not path.is_file():
            continue
        if path.is_symlink():  # never follow a link out of the checkout
            continue
        out.append(path)
        if len(out) >= MAX_FILES:
            return out, True
    return out, False


def _read(path: Path) -> str | None:
    try:
        if path.stat().st_size > MAX_BYTES:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _jwt_role(token_payload: str) -> str | None:
    try:
        padded = token_payload + "=" * (-len(token_payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(padded))
    except (ValueError, json.JSONDecodeError):
        return None
    role = claims.get("role") if isinstance(claims, dict) else None
    return role if isinstance(role, str) else None


def is_supabase_app(root: Path) -> bool:
    if (root / "supabase" / "config.toml").is_file() or (root / "supabase" / "migrations").is_dir():
        return True
    for pkg in [root / "package.json", *root.glob("*/package.json")]:
        text = _read(pkg) or ""
        if "@supabase/supabase-js" in text or "@supabase/ssr" in text:
            return True
    return False


# --------------------------------------------------------------------------- SQL checks


def _sql_files(root: Path, files: list[Path]) -> list[Path]:
    """Migrations in apply order (timestamped names sort chronologically), then other SQL.
    Seed data is not schema."""
    sql = [p for p in files if p.suffix.lower() == ".sql" and p.name.lower() != "seed.sql"]
    migrations = sorted(p for p in sql if "migrations" in p.relative_to(root).parts)
    return migrations + sorted(p for p in sql if p not in migrations)


def _scan_sql(root: Path, sql_files: list[Path]) -> list[Exposure]:
    # (schema, table) -> (path, line, end_line) of its create, and whether RLS is on now
    created: dict[tuple[str, str], tuple[str, int, int]] = {}
    rls: dict[tuple[str, str], bool] = {}
    disabled_at: dict[tuple[str, str], tuple[str, int, int]] = {}
    # (schema, table, policy name) -> its exposure, while that always-true policy still stands
    open_policies: dict[tuple[str, str, str], Exposure] = {}
    out: list[Exposure] = []
    for path in sql_files:
        raw = _read(path)
        if raw is None:
            continue
        rel = path.relative_to(root).as_posix()
        text = _strip_sql_comments(raw)
        events: list[tuple[int, str, re.Match[str]]] = []
        for kind, rx in (("create", _CREATE_TABLE), ("rls", _RLS), ("drop", _DROP_TABLE)):
            events += [(m.start(), kind, m) for m in rx.finditer(text)]
        for start, kind, m in sorted(events, key=lambda e: e[0]):
            key = _table_name(m.group(1), m.group(2))
            if kind == "create":
                created.setdefault(key, (rel, _line_at(text, start), _statement_end(text, start)))
                rls.setdefault(key, False)
            elif kind == "drop":
                created.pop(key, None)
                rls.pop(key, None)
                disabled_at.pop(key, None)
            else:
                on = m.group(3).lower() == "enable"
                rls[key] = on
                if on:
                    disabled_at.pop(key, None)
                else:
                    disabled_at[key] = (rel, _line_at(text, start), _line_at(text, m.end()))

        for m in _CREATE_VIEW.finditer(text):
            schema, view = _table_name(m.group(1), m.group(2))
            if schema != "public":
                continue
            if re.search(r"security_invoker\s*=\s*(true|on|1)", m.group(3), re.I):
                continue
            line = _line_at(text, m.start())
            out.append(
                Exposure(
                    kind="view_bypasses_rls",
                    cwe="CWE-863",
                    check_category="access_control.ownership",
                    confidence="medium",
                    path=rel,
                    line=line,
                    end_line=_statement_end(text, m.start()),
                    subject=f"public.{view}",
                    title=f"View public.{view} reads its tables without your row-level security",
                    explanation=(
                        f"Views in Postgres run with their owner's rights unless they set "
                        f"security_invoker. Anyone with your public key may be able to read "
                        f"through public.{view} rows that row-level security hides on the tables."
                    ),
                    fix=f"Recreate it with `create view public.{view} with (security_invoker = true) as ...`, "
                    "or move it out of the public schema.",
                )
            )

        # Creates and drops in statement order: a later migration that drops or replaces an
        # always-true policy (for example Ari's own fix) clears it.
        events = sorted(
            [(m.start(), "create", m) for m in _POLICY.finditer(text)]
            + [(m.start(), "drop", m) for m in _DROP_POLICY.finditer(text)],
            key=lambda e: e[0],
        )
        for _, what, m in events:
            schema, table = _table_name(m.group(2), m.group(3))
            key = (schema, table, m.group(1).strip('"').strip("'"))
            if what == "drop":
                open_policies.pop(key, None)
                continue
            open_policies.pop(key, None)
            body = m.group(4)
            command = re.search(r"\bfor\s+(all|select|insert|update|delete)\b", body, re.I)
            cmd = command.group(1).lower() if command else "all"
            if cmd == "select":
                continue  # public read can be intended (a product list); RLS-off covers the rest
            if not re.search(r"\b(using|with\s+check)\s*\(\s*true\s*\)", body, re.I):
                continue
            if re.search(r"\bto\s+service_role\b", body, re.I):
                continue
            line = _line_at(text, m.start())
            open_policies[key] = Exposure(
                kind="policy_allows_all",
                cwe="CWE-863",
                check_category="access_control.ownership",
                confidence="high" if re.search(r"\bto\s+(anon|public)\b", body, re.I) else "medium",
                path=rel,
                line=line,
                end_line=_statement_end(text, m.start()),
                subject=f"{schema}.{table}",
                title=f"A policy lets any user {'change' if cmd != 'insert' else 'add'} rows in {schema}.{table}",
                explanation=(
                    f"The policy's condition is `true`, so it allows {cmd.upper()} on every row "
                    f"of {schema}.{table} for anyone it applies to, not only the row's owner."
                ),
                fix="Compare the row's owner column with the signed-in user, for example "
                "`using (auth.uid() = user_id) with check (auth.uid() = user_id)`.",
            )

        for m in _BUCKET_SQL.finditer(text):
            if not re.search(r"\btrue\b", m.group(1), re.I):
                continue
            ids = re.findall(r"'([^']{1,63})'", m.group(1))
            bucket = ids[0] if ids else "a bucket"
            line = _line_at(text, m.start())
            private_name = bool(_PRIVATE_BUCKET.search(bucket))
            out.append(
                Exposure(
                    kind="public_bucket",
                    cwe="CWE-552",
                    check_category="access_control.authentication",
                    # Public can be intended (avatars, product images); a name that says the
                    # files are private makes it likelier a mistake.
                    confidence="medium" if private_name else "low",
                    path=rel,
                    line=line,
                    end_line=_statement_end(text, m.start()),
                    subject=f"storage:{bucket}",
                    title=f"Storage bucket '{bucket}' looks public",
                    explanation=(
                        "Files in a public bucket can be downloaded by anyone who has or guesses "
                        "the link, without signing in. That suits avatars or product images, "
                        "not invoices or uploads."
                    ),
                    fix="If the files are private, create the bucket with public = false and "
                    "serve them through signed URLs.",
                )
            )

    out += open_policies.values()
    for key, on in sorted(rls.items()):
        schema, table = key
        if on or schema != "public" or key not in created:
            continue
        where = disabled_at.get(key) or created[key]
        out.append(
            Exposure(
                kind="rls_disabled",
                cwe="CWE-862",
                check_category="access_control.authentication",
                confidence="high",
                path=where[0],
                line=where[1],
                end_line=max(where[1], where[2]),
                subject=f"public.{table}",
                title=f"Row-level security is off for public.{table}",
                explanation=(
                    f"Your app's public key ships in the browser. With row-level security off, "
                    f"anyone who copies that key can read, change or delete every row in "
                    f"public.{table}, without signing in."
                ),
                fix=f"Add a migration with `alter table public.{table} enable row level security;` "
                "and a policy that lets each user reach only their own rows.",
            )
        )
    return out


# --------------------------------------------------------------------------- client checks


def _is_server_path(rel: str) -> bool:
    parts = rel.split("/")
    return (
        parts[0] in {"supabase", "server", "api", "backend", "functions", "scripts"}
        or "server" in parts[:-1]
        or rel.endswith((".server.ts", ".server.js"))
    )


def _scan_client(root: Path, files: list[Path]) -> list[Exposure]:
    out: list[Exposure] = []
    seen: set[tuple[str, str]] = set()
    for path in files:
        rel = path.relative_to(root).as_posix()
        is_env = bool(_ENV_NAMES.match(path.name)) and not path.name.endswith(".example")
        is_code = path.suffix.lower() in _CODE_EXT and not _is_server_path(rel)
        if not (is_env or is_code):
            continue
        text = _read(path)
        if text is None:
            continue
        for i, line in enumerate(text.splitlines(), start=1):
            for m in _PUBLIC_VAR.finditer(line):
                name = m.group(1)
                if not _SECRETISH.search(name) or _PUBLIC_OK.search(name):
                    continue
                if (name, "var") in seen:
                    continue
                seen.add((name, "var"))
                service = "SERVICE_ROLE" in name
                out.append(
                    Exposure(
                        kind="service_role_in_client" if service else "secret_in_client_env",
                        cwe="CWE-522",
                        check_category="access_control.role",
                        confidence="high",
                        path=rel,
                        line=i,
                        end_line=i,
                        subject=name,
                        title=(
                            f"The Supabase service-role key is exposed to the browser as {name}"
                            if service
                            else f"{name} is a secret, but its prefix puts it in the browser bundle"
                        ),
                        explanation=(
                            "The service-role key skips row-level security entirely. Anyone who "
                            "opens your site can read it from the JavaScript and use it to read or "
                            "change any data in your project."
                            if service
                            else f"Build tools copy every {name.split('_')[0]}_ variable into the "
                            "JavaScript sent to visitors, so anyone can read this value and use "
                            "it, including to run up your bill with the provider."
                        ),
                        fix=(
                            "Rotate the key in Supabase now, remove it from client code, and do "
                            "privileged work in an Edge Function or server route instead."
                            if service
                            else "Rotate the key, rename the variable without the public prefix, "
                            "and call the provider from an Edge Function or server route."
                        ),
                    )
                )
            for m in _JWT.finditer(line):
                if _jwt_role(m.group(1)) != "service_role" or (rel, "jwt") in seen:
                    continue
                seen.add((rel, "jwt"))
                out.append(
                    Exposure(
                        kind="service_role_in_client",
                        cwe="CWE-798",
                        check_category="access_control.role",
                        confidence="high",
                        path=rel,
                        line=i,
                        end_line=i,
                        subject="service_role JWT",
                        title=f"A Supabase service-role key is committed in {rel}",
                        explanation=(
                            "This key skips row-level security entirely, and anyone with access "
                            "to the repository or the built site can copy it."
                        ),
                        fix="Rotate the service-role key in Supabase now, delete it from the "
                        "repository, and keep it only in server-side secrets.",
                    )
                )
    return out


# --------------------------------------------------------------------------- entry point


def scan(root: Path) -> ScanResult:
    """Scan a checked-out repository. Returns no exposures for a repo that is not a Supabase
    app, except committed service-role keys and browser-exposed secrets, which are reported for
    any JavaScript app."""
    root = root.resolve()
    files, truncated = _walk(root)
    supabase = is_supabase_app(root)
    result = ScanResult(is_supabase_app=supabase, files_scanned=len(files), truncated=truncated)
    if supabase:
        result.exposures += _scan_sql(root, _sql_files(root, files))
    result.exposures += _scan_client(root, files)
    order = {"high": 0, "medium": 1, "low": 2}
    result.exposures.sort(key=lambda e: (order[e.confidence], e.path, e.line))
    return result
