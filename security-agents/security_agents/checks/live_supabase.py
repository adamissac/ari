"""Outside-in check of a live Supabase app: what a stranger can actually read or change.

Reading the code says what *might* be open. This calls the deployed app the way anyone on the
internet can: it loads the site, takes the Supabase URL and public (anon) key from the JavaScript
the site ships, and asks Supabase's REST and storage endpoints for data as a stranger and, when
the owner gives Ari test accounts, as a signed-in user looking at other users' rows. It reports
row counts and redacted samples, never full values.

Boundaries, enforced here and not left to a prompt:

* **Owner-verified only.** :func:`verify_ownership` must find the project's token at
  ``<origin>/.well-known/ari-verification.txt``. Only a :class:`VerifiedSite` can be probed, and
  only one made by that function.
* **Only that site's own Supabase project.** The project URL comes from the site's own bundle;
  no other host is called. Scripts are loaded from the site's origin only.
* **HTTPS only**, except loopback when ``allow_loopback`` is set (tests and the local demo).
* **Bounded:** at most ``MAX_TABLES`` tables and ``SAMPLE_ROWS`` sample rows per question; row
  counts come from ``Content-Range`` with ``Prefer: count=exact``.
* **Writes are no-ops on one row.** A write is tried only on a row the same caller could already
  read, by setting one column to the value it already has, filtered to that row's key. If no row
  is visible, the write is reported as not tried. A trigger such as ``updated_at`` may still
  fire; that is the only change a probe can make.
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urljoin, urlparse

import httpx

MAX_TABLES = 20
SAMPLE_ROWS = 3
VERIFY_PATH = "/.well-known/ari-verification.txt"
OWNER_COLUMNS = ("user_id", "owner_id", "profile_id", "created_by", "author_id", "account_id")

_SCRIPT_SRC = re.compile(r"""<script[^>]+src=["']([^"']+)["']""", re.I)
_SUPABASE_URL = re.compile(r"""["'](https?://[a-z0-9.-]+(?::\d+)?)["']""", re.I)
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.(eyJ[A-Za-z0-9_-]{8,})\.[A-Za-z0-9_-]{8,}")
_PUBLISHABLE = re.compile(r"sb_publishable_[A-Za-z0-9_-]{10,}")
_FROM = re.compile(r"""\.from\(\s*["']([A-Za-z_][A-Za-z0-9_]{0,62})["']\s*\)""")
_STORAGE_FROM = re.compile(r"""\.storage\s*\.from\(\s*["']([A-Za-z0-9_.-]{1,63})["']\s*\)""")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class NotVerified(Exception):
    """The site did not prove the owner connected it to Ari; nothing is probed."""


@dataclass(frozen=True)
class VerifiedSite:
    origin: str
    _token: object = field(repr=False, compare=False)


_MINT = object()  # only verify_ownership holds it, so a VerifiedSite cannot be made elsewhere


def _check_origin(url: str, allow_loopback: bool) -> str:
    parts = urlparse(url)
    loopback = parts.hostname in ("127.0.0.1", "localhost", "::1")
    if parts.scheme != "https" and not (allow_loopback and loopback and parts.scheme == "http"):
        raise NotVerified(f"{url} is not https")
    if loopback and not allow_loopback:
        raise NotVerified("loopback targets are only allowed in tests and the local demo")
    return f"{parts.scheme}://{parts.netloc}"


def verify_ownership(
    client: httpx.Client, site_url: str, expected_token: str, *, allow_loopback: bool = False
) -> VerifiedSite:
    origin = _check_origin(site_url, allow_loopback)
    if len(expected_token) < 16:
        raise NotVerified("verification token too short")
    r = client.get(origin + VERIFY_PATH, follow_redirects=False)
    if r.status_code != 200 or r.text.strip() != expected_token:
        raise NotVerified(f"{origin}{VERIFY_PATH} does not hold this project's token")
    return VerifiedSite(origin, _MINT)


@dataclass(frozen=True)
class SupabaseConfig:
    url: str
    key: str
    key_role: str  # anon | publishable | service_role
    tables: tuple[str, ...]
    buckets: tuple[str, ...]


def _jwt_claims(token: str) -> dict[str, Any]:
    try:
        payload = token.split(".")[1]
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def discover(client: httpx.Client, site: VerifiedSite, *, allow_loopback: bool = False) -> SupabaseConfig:
    """Read the site's HTML and same-origin scripts for the Supabase URL, key, tables, buckets."""
    if site._token is not _MINT:
        raise NotVerified("not a verified site")
    html = client.get(site.origin + "/", follow_redirects=False).text
    sources = [html]
    for src in _SCRIPT_SRC.findall(html)[:20]:
        url = urljoin(site.origin + "/", src)
        if f"{urlparse(url).scheme}://{urlparse(url).netloc}" != site.origin:
            continue  # same-origin scripts only
        sources.append(client.get(url, follow_redirects=False).text)
    text = "\n".join(sources)
    keys = [(m.group(0), _jwt_claims(m.group(0)).get("role")) for m in _JWT.finditer(text)]
    keys += [(m.group(0), "publishable") for m in _PUBLISHABLE.finditer(text)]
    key, role = next(((k, r) for k, r in keys if r in ("anon", "publishable")), (None, None))
    if key is None:
        key, role = next(((k, r) for k, r in keys if r == "service_role"), (None, None))
    url = next(
        (
            u
            for u in _SUPABASE_URL.findall(text)
            if u.endswith(".supabase.co")
            or (allow_loopback and urlparse(u).hostname in ("127.0.0.1", "localhost"))
        ),
        None,
    )
    if key is None or url is None:
        raise LookupError("no Supabase URL and public key found in the site's JavaScript")
    _check_origin(url, allow_loopback)
    tables = tuple(dict.fromkeys(_FROM.findall(text)))
    buckets = tuple(dict.fromkeys(_STORAGE_FROM.findall(text)))
    tables = tuple(t for t in tables if t not in buckets)
    return SupabaseConfig(url.rstrip("/"), key, str(role), tables[:MAX_TABLES], buckets[:MAX_TABLES])


# --------------------------------------------------------------------------- redaction


def redact(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool | int | float):
        return "•" if not isinstance(value, bool) else str(value).lower()
    s = str(value)
    if _EMAIL.match(s):
        local, domain = s.split("@", 1)
        return f"{local[:1]}•••@{domain[:1]}•••"
    if re.fullmatch(r"[0-9a-f]{8}-[0-9a-f-]{27}", s, re.I):
        return s[:8] + "-…"
    return s[:2] + "…" if len(s) > 2 else "…"


# --------------------------------------------------------------------------- probing


@dataclass
class TableResult:
    table: str
    stranger_rows: int | None = None  # None: not readable / error
    stranger_sample: list[dict[str, str]] = field(default_factory=list)
    stranger_columns: list[str] = field(default_factory=list)
    stranger_write: str = "not tried"  # changed | blocked | not tried
    user_other_rows: int | None = None  # rows a test user sees that belong to someone else
    user_write_other: str = "not tried"
    note: str = ""


@dataclass
class BucketResult:
    bucket: str
    stranger_listed: int | None = None
    public: bool | None = None  # True: a listed file downloaded with no key at all


@dataclass
class LiveReport:
    site: str
    supabase_url: str
    key_role: str
    tables: list[TableResult] = field(default_factory=list)
    buckets: list[BucketResult] = field(default_factory=list)

    def headline(self) -> str:
        """One sentence for the top of the report; personal data outranks row count."""
        if self.key_role == "service_role":
            return "Your live site ships the service-role key: anyone can read and change everything."

        def has_email(t: TableResult) -> bool:
            return any("email" in c.lower() for c in t.stranger_columns)

        worst = max(
            (t for t in self.tables if t.stranger_rows),
            key=lambda t: (has_email(t), t.stranger_rows or 0),
            default=None,
        )
        public = [b for b in self.buckets if b.public]
        if worst is None and not public:
            return "From the outside, a stranger could not read any table or file we tried."
        if worst is None:
            return f"A stranger could download files from the {public[0].bucket} bucket on your live site."
        what = f"{worst.stranger_rows} users' emails" if has_email(worst) else f"{worst.stranger_rows} rows"
        return (
            f"A stranger could read {what} from public.{worst.table} on your live site, "
            "with only the key your site ships to every visitor."
        )


def _count(r: httpx.Response) -> int | None:
    total = r.headers.get("content-range", "").rpartition("/")[2]
    return int(total) if total.isdigit() else None


class _Caller:
    def __init__(self, client: httpx.Client, cfg: SupabaseConfig, bearer: str) -> None:
        self.c, self.cfg = client, cfg
        self.h = {"apikey": cfg.key, "Authorization": f"Bearer {bearer}"}

    def read(self, table: str) -> tuple[int | None, list[dict[str, Any]]]:
        r = self.c.get(
            f"{self.cfg.url}/rest/v1/{table}",
            params={"select": "*", "limit": str(SAMPLE_ROWS)},
            headers={**self.h, "Prefer": "count=exact"},
        )
        if r.status_code not in (200, 206):
            return None, []
        rows = r.json() if isinstance(r.json(), list) else []
        return (_count(r) if _count(r) is not None else len(rows)), rows

    def read_others(self, table: str, user_id: str) -> tuple[int | None, list[dict[str, Any]]]:
        """Rows this signed-in user can read that belong to someone else."""
        _, rows = self.read(table)
        if not rows:
            return 0, []
        owner = next((c for c in OWNER_COLUMNS if c in rows[0]), "id" if "id" in rows[0] else None)
        if owner is None:
            return None, []
        r = self.c.get(
            f"{self.cfg.url}/rest/v1/{table}",
            params={"select": "*", owner: f"neq.{user_id}", "limit": str(SAMPLE_ROWS)},
            headers={**self.h, "Prefer": "count=exact"},
        )
        if r.status_code not in (200, 206):
            return None, []
        others = r.json() if isinstance(r.json(), list) else []
        return (_count(r) if _count(r) is not None else len(others)), others

    def noop_write(self, table: str, row: dict[str, Any]) -> str:
        """Set one column of one visible row to the value it already has."""
        key = "id" if "id" in row else next(iter(row), None)
        column = next((c for c in OWNER_COLUMNS if c in row), None) or key
        if key is None or column is None or row.get(key) is None:
            return "not tried"
        r = self.c.patch(
            f"{self.cfg.url}/rest/v1/{table}",
            params={key: f"eq.{row[key]}"},
            json={column: row[column]},
            headers={**self.h, "Prefer": "return=representation"},
        )
        if r.status_code in (200, 201) and isinstance(r.json(), list) and len(r.json()) == 1:
            return "changed"
        return "blocked"


def sign_in(client: httpx.Client, cfg: SupabaseConfig, email: str, password: str) -> tuple[str, str]:
    """(access token, user id) for an owner-provided test account."""
    r = client.post(
        f"{cfg.url}/auth/v1/token",
        params={"grant_type": "password"},
        json={"email": email, "password": password},
        headers={"apikey": cfg.key},
    )
    r.raise_for_status()
    body = r.json()
    return body["access_token"], body["user"]["id"]


def _owner_of(row: dict[str, Any]) -> Any:
    for c in OWNER_COLUMNS:
        if c in row:
            return row[c]
    return row.get("id")


def probe(
    client: httpx.Client,
    site: VerifiedSite,
    cfg: SupabaseConfig,
    *,
    test_user: tuple[str, str] | None = None,
    extra_tables: Iterable[str] = (),
    progress: Callable[[str], None] = lambda _: None,
) -> LiveReport:
    if site._token is not _MINT:
        raise NotVerified("not a verified site")
    report = LiveReport(site.origin, cfg.url, cfg.key_role)
    stranger = _Caller(client, cfg, cfg.key)
    user = None
    user_id = None
    if test_user is not None:
        token, user_id = sign_in(client, cfg, *test_user)
        user = _Caller(client, cfg, token)
    tables = list(dict.fromkeys([*cfg.tables, *extra_tables]))[:MAX_TABLES]
    for table in tables:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", table):
            continue
        progress(f"table {table}")
        t = TableResult(table)
        count, rows = stranger.read(table)
        t.stranger_rows = count
        if rows:
            t.stranger_columns = sorted(rows[0])
            t.stranger_sample = [{k: redact(v) for k, v in r.items()} for r in rows]
            t.stranger_write = stranger.noop_write(table, rows[0])
        if user is not None:
            t.user_other_rows, others = user.read_others(table, user_id)
            if others:
                t.user_write_other = user.noop_write(table, others[0])
        report.tables.append(t)
    for bucket in cfg.buckets:
        progress(f"bucket {bucket}")
        b = BucketResult(bucket)
        r = client.post(
            f"{cfg.url}/storage/v1/object/list/{quote(bucket)}",
            json={"prefix": "", "limit": SAMPLE_ROWS},
            headers=stranger.h,
        )
        listed = r.json() if r.status_code == 200 and isinstance(r.json(), list) else None
        b.stranger_listed = None if listed is None else len(listed)
        named = [o["name"] for o in listed or [] if isinstance(o, dict) and o.get("name")]
        if named:  # a public bucket serves a listed file to anyone, with no key at all
            got = client.get(
                f"{cfg.url}/storage/v1/object/public/{quote(bucket)}/{quote(named[0])}",
                headers={"Range": "bytes=0-0"},
            )
            b.public = got.status_code in (200, 206)
        report.buckets.append(b)
    return report
