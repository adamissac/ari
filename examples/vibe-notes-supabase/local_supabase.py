"""A local stand-in for this app deployed with its Supabase project, for the demo and tests only.

Not product code and never exposed: both servers bind to 127.0.0.1. The "site" serves an
index.html and a JavaScript bundle that holds the project URL and public key the way a Vite build
inlines them, plus the owner's Ari verification file. The "Supabase project" answers the parts
of the REST (PostgREST), auth and storage APIs that Ari's live check uses, by running each request
on a real Postgres as the caller's role (anon or authenticated, with ``auth.uid()`` set from the
token), so row-level security decides every answer exactly as it would in Supabase.

Tokens are HS256 JWTs signed with a demo secret generated per run; nothing here is a real key.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import psycopg

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def sign(claims: dict[str, Any], secret: bytes) -> str:
    head = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    body = _b64(json.dumps(claims).encode())
    sig = hmac.new(secret, f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{_b64(sig)}"


def verify(token: str, secret: bytes) -> dict[str, Any] | None:
    try:
        head, body, sig = token.split(".")
    except ValueError:
        return None
    good = _b64(hmac.new(secret, f"{head}.{body}".encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(good, sig):
        return None
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


@dataclass
class Person:
    email: str
    password: str
    id: str = field(default_factory=lambda: str(uuid.uuid4()))


PEOPLE = [
    # The owner's own test account: the live check only ever signs in to an "ari-test" account.
    Person("maya.chen+ari-test@example.com", "demo-pass-1"),
    Person("omar.haddad@example.com", "demo-pass-2"),
    Person("lena.fischer@example.com", "demo-pass-3"),
]


def seed(dsn: str, app: Path) -> None:
    """The app's migrations on the shim, then three users with notes, profiles and an invoice."""
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "security-agents"))
    from security_agents.checks.supabase_fix import SUPABASE_SHIM
    from security_agents.checks.supabase_static import _sql_files, _walk

    files, _ = _walk(app)
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(SUPABASE_SHIM)
        conn.execute("grant usage on schema auth to anon, authenticated")
        for path in _sql_files(app, files):
            conn.execute(path.read_text(encoding="utf-8"))
        for i, p in enumerate(PEOPLE):
            conn.execute("insert into auth.users (id, email) values (%s, %s)", (p.id, p.email))
            conn.execute(
                "insert into public.profiles (id, display_name, email) values (%s, %s, %s)",
                (p.id, p.email.split("@")[0].replace(".", " ").title(), p.email),
            )
            for n in range(2):
                conn.execute(
                    "insert into public.notes (user_id, body) values (%s, %s)",
                    (p.id, f"private note {n + 1} of user {i + 1}"),
                )
            conn.execute(
                "insert into storage.objects (bucket_id, name, owner) values ('invoices', %s, %s)",
                (f"{p.id}/invoice-00{i + 1}.pdf", p.id),
            )


class Project:
    def __init__(self, dsn: str, secret: bytes) -> None:
        self.dsn, self.secret = dsn, secret
        self.lock = threading.Lock()
        self.anon_key = sign({"role": "anon", "iss": "supabase-demo"}, secret)

    @contextmanager
    def as_caller(self, headers: dict[str, str]) -> Iterator[psycopg.Cursor | None]:
        if verify(headers.get("apikey", ""), self.secret) is None:
            yield None
            return
        bearer = headers.get("authorization", "").removeprefix("Bearer ").strip()
        claims = verify(bearer, self.secret) or {}
        role = claims.get("role") if claims.get("role") in ("anon", "authenticated") else None
        if role is None:
            yield None
            return
        with self.lock, psycopg.connect(self.dsn) as conn, conn.cursor() as cur:
            cur.execute("select set_config('request.jwt.claim.sub', %s, true)", (claims.get("sub") or "",))
            cur.execute(f"set local role {role}")
            yield cur
            conn.commit()


def _where(params: dict[str, list[str]]) -> tuple[str, list[str]]:
    clauses, values = [], []
    for col, [cond] in params.items():
        if col in ("select", "limit", "order") or not _IDENT.match(col):
            continue
        op, _, value = cond.partition(".")
        if op not in ("eq", "neq"):
            continue
        clauses.append(f"{col}::text {'=' if op == 'eq' else '<>'} %s")
        values.append(value)
    return (" where " + " and ".join(clauses)) if clauses else "", values


def make_handler(
    project: Project, site_html: str, bundle: str, token: dict[str, str | None], control: bool = False
):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:  # quiet
            pass

        def _send(self, code: int, body: Any, headers: dict[str, str] | None = None) -> None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode() if not isinstance(body, str) else body.encode()
            self.send_response(code)
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _hdrs(self) -> dict[str, str]:
            return {k.lower(): v for k, v in self.headers.items()}

        def _body(self) -> Any:
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"null")

        # ---- site
        def _site(self) -> bool:
            path = urlparse(self.path).path
            if path == "/":
                self._send(200, site_html, {"Content-Type": "text/html"})
            elif path == "/assets/index-3f9a1c.js":
                self._send(200, bundle, {"Content-Type": "application/javascript"})
            elif path == "/.well-known/ari-verification.txt" and token["value"]:
                self._send(200, token["value"], {"Content-Type": "text/plain"})
            else:
                return False
            return True

        def do_GET(self) -> None:  # noqa: N802
            if self._site():
                return
            url = urlparse(self.path)
            params = parse_qs(url.query)
            m = re.match(r"^/rest/v1/([A-Za-z_][A-Za-z0-9_]*)$", url.path)
            if m:
                where, values = _where(params)
                limit = int(params.get("limit", ["1000"])[0])
                with project.as_caller(self._hdrs()) as cur:
                    if cur is None:
                        return self._send(401, {"message": "Invalid API key"})
                    try:
                        cur.execute(f"select count(*) from public.{m.group(1)}{where}", values)
                        total = cur.fetchone()[0]
                        cur.execute(f"select to_jsonb(t) from public.{m.group(1)} t{where} limit {limit}", values)
                        rows = [r[0] for r in cur.fetchall()]
                    except psycopg.errors.InsufficientPrivilege:
                        return self._send(401, {"message": "permission denied"})
                end = max(len(rows) - 1, 0)
                return self._send(200, rows, {"Content-Range": f"0-{end}/{total}"})
            m = re.match(r"^/storage/v1/object/public/([^/]+)/(.+)$", url.path)
            if m:
                with psycopg.connect(project.dsn) as conn:
                    public = conn.execute(
                        "select public from storage.buckets where id = %s", (unquote(m.group(1)),)
                    ).fetchone()
                    exists = conn.execute(
                        "select 1 from storage.objects where bucket_id = %s and name = %s",
                        (unquote(m.group(1)), unquote(m.group(2))),
                    ).fetchone()
                if public and public[0] and exists:
                    return self._send(200, b"%PDF-1.4 demo invoice", {"Content-Type": "application/pdf"})
                return self._send(400, {"error": "not_found", "message": "Object not found"})
            self._send(404, {"message": "not found"})

        def do_PUT(self) -> None:  # noqa: N802
            # Browser tests only: stands in for "the owner deployed the verification file".
            if not control or urlparse(self.path).path != "/__ari_demo/token":
                return self._send(404, {"message": "not found"})
            n = int(self.headers.get("Content-Length") or 0)
            token["value"] = self.rfile.read(n).decode().strip() or None
            return self._send(200, {"ok": True})

        def do_PATCH(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            m = re.match(r"^/rest/v1/([A-Za-z_][A-Za-z0-9_]*)$", url.path)
            body = self._body()
            if not m or not isinstance(body, dict) or not all(_IDENT.match(k) for k in body):
                return self._send(400, {"message": "bad request"})
            where, values = _where(parse_qs(url.query))
            if not where:
                return self._send(400, {"message": "UPDATE requires a WHERE clause"})
            sets = ", ".join(f"{k} = %s" for k in body)
            with project.as_caller(self._hdrs()) as cur:
                if cur is None:
                    return self._send(401, {"message": "Invalid API key"})
                try:
                    cur.execute(
                        f"update public.{m.group(1)} t set {sets}{where} returning to_jsonb(t)",
                        [*body.values(), *values],
                    )
                    rows = [r[0] for r in cur.fetchall()]
                except psycopg.errors.InsufficientPrivilege:
                    return self._send(401, {"message": "permission denied"})
            self._send(200, rows)

        def do_POST(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            if url.path == "/auth/v1/token":
                body = self._body() or {}
                person = next(
                    (p for p in PEOPLE if p.email == body.get("email") and p.password == body.get("password")),
                    None,
                )
                if person is None:
                    return self._send(400, {"error": "invalid_grant"})
                jwt = sign({"role": "authenticated", "sub": person.id}, project.secret)
                return self._send(200, {"access_token": jwt, "user": {"id": person.id, "email": person.email}})
            m = re.match(r"^/storage/v1/object/list/([^/]+)$", url.path)
            if m:
                with project.as_caller(self._hdrs()) as cur:
                    if cur is None:
                        return self._send(401, {"message": "Invalid API key"})
                    cur.execute(
                        "select name from storage.objects where bucket_id = %s order by name limit 100",
                        (unquote(m.group(1)),),
                    )
                    return self._send(200, [{"name": r[0]} for r in cur.fetchall()])
            self._send(404, {"message": "not found"})

    return Handler


@dataclass
class Running:
    site_url: str
    supabase_url: str
    token: str
    anon_key: str
    servers: list[ThreadingHTTPServer]
    served: dict[str, str | None]

    def serve_token(self, token: str | None) -> None:
        """What the site serves at /.well-known/ari-verification.txt (None: nothing, a 404)."""
        self.served["value"] = token

    def stop(self) -> None:
        for s in self.servers:
            s.shutdown()
            s.server_close()


def start(dsn: str, app: Path, *, control: bool = False) -> Running:
    """Seed the database, then serve the site and its Supabase project on two loopback ports."""
    seed(dsn, app)
    secret = secrets.token_bytes(32)
    project = Project(dsn, secret)
    token = "ari-verify-" + secrets.token_hex(16)
    served: dict[str, str | None] = {"value": token}
    api = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(project, "", "", served))
    supabase_url = f"http://127.0.0.1:{api.server_address[1]}"
    # What `vite build` leaves in the bundle: env values inlined as string literals.
    bundle = (
        f'const Bt="{supabase_url}",Ht="{project.anon_key}";'
        "const sb=createClient(Bt,Ht);"
        'sb.from("notes").select("*");sb.from("profiles").select("*");'
        'sb.storage.from("invoices").upload(p,f);'
    )
    html = '<!doctype html><html><head><script type="module" src="/assets/index-3f9a1c.js"></script></head><body><div id="root"></div></body></html>'
    site = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(project, html, bundle, served, control))
    for s in (api, site):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    return Running(f"http://127.0.0.1:{site.server_address[1]}", supabase_url, token, project.anon_key, [api, site], served)
