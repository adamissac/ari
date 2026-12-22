"""Outside-in live check: boundaries and what it reports, against an in-process fake project.

The fake answers the same REST and storage calls a Supabase project does, with simple row-level
rules switchable per test. The end-to-end run against real Postgres policies is in
backend/tests/test_vibe_demo.py.
"""

from __future__ import annotations

import base64
import json
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from security_agents.checks.live_supabase import (
    NotVerified,
    VerifiedSite,
    discover,
    probe,
    redact,
    verify_ownership,
)

SITE = "https://notes.example.com"
SB = "https://abcd1234.supabase.co"
TOKEN = "ari-verify-0123456789abcdef"


def _jwt(claims: dict) -> str:
    def enc(d: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()

    return f"{enc({'alg': 'HS256', 'typ': 'JWT'})}.{enc(claims)}.c2lnbmF0dXJlX29mX3Rlc3Q"


ANON = _jwt({"role": "anon", "iss": "supabase"})
SERVICE = _jwt({"role": "service_role", "iss": "supabase"})
ALICE, BOB = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
ALICE_TOKEN = _jwt({"role": "authenticated", "sub": ALICE})


class FakeProject:
    def __init__(self, *, key: str = ANON, rls: bool = False, bucket_public: bool = True) -> None:
        self.key, self.rls, self.bucket_public = key, rls, bucket_public
        self.rows = {
            "profiles": [
                {"id": ALICE, "email": "alice@example.com", "display_name": "Alice"},
                {"id": BOB, "email": "bob@example.com", "display_name": "Bob"},
            ],
            "notes": [{"id": i, "user_id": ALICE if i < 2 else BOB, "body": "secret"} for i in range(4)],
        }
        self.calls: list[httpx.Request] = []
        self.verification = TOKEN

    def visible(self, table: str, auth: str) -> list[dict]:
        rows = self.rows[table]
        if not self.rls:
            return rows
        if auth == ALICE_TOKEN:
            return [r for r in rows if r.get("user_id", r["id"]) == ALICE]
        return []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        url = urlparse(str(req.url))
        auth = req.headers.get("authorization", "").removeprefix("Bearer ")
        if req.headers["host"] == "notes.example.com":
            if url.path == "/.well-known/ari-verification.txt":
                return httpx.Response(200, text=self.verification)
            if url.path == "/":
                return httpx.Response(
                    200,
                    text='<script src="/assets/app.js"></script>'
                    '<script src="https://cdn.other.example/x.js"></script>',
                )
            if url.path == "/assets/app.js":
                return httpx.Response(
                    200,
                    text=f'const c=createClient("{SB}","{self.key}");'
                    'c.from("notes").select();c.from("profiles");c.storage.from("invoices")',
                )
            return httpx.Response(404)
        assert req.headers["host"] == "abcd1234.supabase.co", f"probe left the project: {req.url}"
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/auth/v1/token":
            return httpx.Response(200, json={"access_token": ALICE_TOKEN, "user": {"id": ALICE}})
        if url.path.startswith("/rest/v1/"):
            table = url.path.rsplit("/", 1)[1]
            rows = self.visible(table, auth)
            for col, cond in q.items():
                if col in ("select", "limit"):
                    continue
                op, _, val = cond.partition(".")
                rows = [r for r in rows if (str(r.get(col)) == val) == (op == "eq")]
            if req.method == "PATCH":
                return httpx.Response(200, json=rows)
            n = len(rows)
            return httpx.Response(
                200,
                json=rows[: int(q.get("limit", n))],
                headers={"content-range": f"0-{max(n - 1, 0)}/{n}"},
            )
        if url.path == "/storage/v1/object/list/invoices":
            return httpx.Response(200, json=[{"name": "alice/inv-1.pdf"}, {"name": "bob/inv-2.pdf"}])
        if url.path.startswith("/storage/v1/object/public/invoices/"):
            return httpx.Response(200 if self.bucket_public else 400, content=b"%")
        return httpx.Response(404)


def _client(fake: FakeProject) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(fake))


def test_unverified_site_is_refused_and_nothing_else_is_called() -> None:
    fake = FakeProject()
    fake.verification = "someone-elses-token-0000"
    with _client(fake) as c, pytest.raises(NotVerified):
        verify_ownership(c, SITE, TOKEN)
    assert [r.url.path for r in fake.calls] == ["/.well-known/ari-verification.txt"]


@pytest.mark.parametrize(
    ("url", "loopback"),
    [("http://notes.example.com", False), ("http://127.0.0.1:8080", False), ("ftp://x.example", True)],
)
def test_only_https_and_flagged_loopback(url: str, loopback: bool) -> None:
    fake = FakeProject()
    with _client(fake) as c, pytest.raises(NotVerified):
        verify_ownership(c, url, TOKEN, allow_loopback=loopback)
    assert fake.calls == []


def test_short_token_and_hand_made_site_are_refused() -> None:
    with _client(FakeProject()) as c:
        with pytest.raises(NotVerified):
            verify_ownership(c, SITE, "short")
        with pytest.raises(NotVerified):
            discover(c, VerifiedSite(SITE, object()))


def test_discovery_reads_only_same_origin_scripts() -> None:
    fake = FakeProject()
    with _client(fake) as c:
        cfg = discover(c, verify_ownership(c, SITE, TOKEN))
    assert (cfg.url, cfg.key_role) == (SB, "anon")
    assert cfg.tables == ("notes", "profiles") and cfg.buckets == ("invoices",)
    assert all(r.url.host != "cdn.other.example" for r in fake.calls)


def test_stranger_reads_are_counted_and_redacted() -> None:
    fake = FakeProject()
    with _client(fake) as c:
        site = verify_ownership(c, SITE, TOKEN)
        rep = probe(c, site, discover(c, site), test_user=("alice+ari-test@example.com", "pw"))
    by = {t.table: t for t in rep.tables}
    assert by["notes"].stranger_rows == 4 and by["profiles"].stranger_rows == 2
    assert by["notes"].stranger_write == "changed"
    assert by["notes"].user_other_rows == 2 and by["notes"].user_write_other == "changed"
    assert rep.headline().startswith("A stranger could read 2 users' emails from public.profiles")
    dumped = json.dumps([t.stranger_sample for t in rep.tables])
    assert "alice@example.com" not in dumped and "secret" not in dumped and "Alice" not in dumped
    assert rep.buckets[0].stranger_listed == 2 and rep.buckets[0].public is True


def test_noop_write_sends_the_value_the_row_already_has() -> None:
    fake = FakeProject()
    with _client(fake) as c:
        site = verify_ownership(c, SITE, TOKEN)
        probe(c, site, discover(c, site))
    patches = [r for r in fake.calls if r.method == "PATCH"]
    assert patches, "expected one no-op write per readable table"
    for p in patches:
        assert "eq." in p.url.query.decode()  # always filtered to one row
    body = json.loads(next(p for p in patches if "/notes" in p.url.path).content)
    assert body == {"user_id": ALICE}


def test_locked_down_project_reports_nothing_exposed() -> None:
    fake = FakeProject(rls=True, bucket_public=False)
    with _client(fake) as c:
        site = verify_ownership(c, SITE, TOKEN)
        rep = probe(c, site, discover(c, site), test_user=("alice+ari-test@example.com", "pw"))
    for t in rep.tables:
        assert t.stranger_rows == 0 and t.stranger_write == "not tried"
        assert t.user_other_rows == 0
    assert rep.buckets[0].public is False


def test_shipped_service_role_key_is_the_headline() -> None:
    fake = FakeProject(key=SERVICE)
    with _client(fake) as c:
        site = verify_ownership(c, SITE, TOKEN)
        cfg = discover(c, site)
        assert cfg.key_role == "service_role"
        assert "service-role key" in probe(c, site, cfg).headline()


def test_redact() -> None:
    assert redact("maya@example.com") == "m•••@e•••"
    assert redact(ALICE) == "11111111-…"
    assert redact("hello") == "he…" and redact(42) == "•" and redact(None) == "null"


# --------------------------------------------------------------------------- egress guard
import ipaddress  # noqa: E402

from security_agents.checks import live_supabase as ls  # noqa: E402


def _guarded(monkeypatch, resolve: dict[str, str], **kw) -> tuple[httpx.Client, list[str]]:
    seen: list[str] = []

    def inner(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        return httpx.Response(200, content=b"ok")

    monkeypatch.setattr(
        ls, "_addresses", lambda host: [ipaddress.ip_address(resolve[host])] if host in resolve else []
    )
    transport = ls.GuardedTransport(["notes.example.com"], inner=httpx.MockTransport(inner), **kw)
    return httpx.Client(transport=transport), seen


def test_guard_only_reaches_the_allowed_hosts(monkeypatch) -> None:
    c, seen = _guarded(monkeypatch, {"notes.example.com": "93.184.216.34", "evil.example": "93.184.216.35"})
    assert c.get("https://notes.example.com/").status_code == 200
    with pytest.raises(ls.EgressDenied):
        c.get("https://evil.example/")
    with pytest.raises(ls.EgressDenied):
        c.get("http://notes.example.com/")  # not https
    c._transport.allow("https://abcd1234.supabase.co")  # type: ignore[attr-defined]
    monkeypatch.setattr(ls, "_addresses", lambda host: [ipaddress.ip_address("93.184.216.36")])
    assert c.get("https://abcd1234.supabase.co/rest/v1/x").status_code == 200
    assert seen == ["https://93.184.216.34/", "https://93.184.216.36/rest/v1/x"]


@pytest.mark.parametrize("address", ["10.0.0.5", "169.254.169.254", "127.0.0.1", "::1", "192.168.1.1"])
def test_guard_refuses_internal_addresses(monkeypatch, address: str) -> None:
    c, seen = _guarded(monkeypatch, {"notes.example.com": address})
    with pytest.raises(ls.EgressDenied):
        c.get("https://notes.example.com/")
    assert seen == []


def test_guard_allows_loopback_only_with_the_flag(monkeypatch) -> None:
    c, seen = _guarded(monkeypatch, {"notes.example.com": "127.0.0.1"}, allow_loopback=True)
    assert c.get("http://notes.example.com/").status_code == 200 and len(seen) == 1


def test_guard_caps_requests_and_response_size(monkeypatch) -> None:
    c, _ = _guarded(monkeypatch, {"notes.example.com": "93.184.216.34"}, max_requests=2)
    c.get("https://notes.example.com/a")
    c.get("https://notes.example.com/b")
    with pytest.raises(ls.EgressDenied, match="cap"):
        c.get("https://notes.example.com/c")
    monkeypatch.setattr(ls, "_addresses", lambda host: [ipaddress.ip_address("93.184.216.34")])
    big = ls.GuardedTransport(
        ["notes.example.com"],
        max_bytes=100,
        inner=httpx.MockTransport(lambda req: httpx.Response(200, content=b"x" * 500)),
    )
    with httpx.Client(transport=big) as c2, pytest.raises(ls.EgressDenied, match="bytes"):
        c2.get("https://notes.example.com/")


def test_discovery_opens_the_guard_to_the_project_host_only(monkeypatch) -> None:
    monkeypatch.setattr(ls, "_addresses", lambda host: [ipaddress.ip_address("93.184.216.34")])
    fake = FakeProject()
    transport = ls.GuardedTransport(["notes.example.com"], inner=httpx.MockTransport(fake))
    with httpx.Client(transport=transport) as c:
        site = verify_ownership(c, SITE, TOKEN)
        cfg = discover(c, site)
        assert transport.hosts == {"notes.example.com", "abcd1234.supabase.co"}
        probe(c, site, cfg)  # every call stays inside the two hosts


# --------------------------------------------------------------------------- test accounts, writes


@pytest.mark.parametrize(
    ("email", "ok"),
    [
        ("alice+ari-test@example.com", True),
        ("ari-test-1@myapp.io", True),
        ("alice@example.com", False),
        ("alice@ari-test.com", False),  # the mark must be in the local part
        ("ari-test", False),
    ],
)
def test_only_ari_test_accounts(email: str, ok: bool) -> None:
    assert ls.is_test_account(email) is ok


def test_a_real_user_account_is_never_signed_in_to() -> None:
    fake = FakeProject()
    with _client(fake) as c:
        site = verify_ownership(c, SITE, TOKEN)
        cfg = discover(c, site)
        with pytest.raises(NotVerified):
            probe(c, site, cfg, test_user=("alice@example.com", "pw"))
    assert not any(r.url.path == "/auth/v1/token" for r in fake.calls)


def test_writes_can_be_switched_off() -> None:
    fake = FakeProject()
    with _client(fake) as c:
        site = verify_ownership(c, SITE, TOKEN)
        rep = probe(
            c, site, discover(c, site), test_user=("alice+ari-test@example.com", "pw"), try_writes=False
        )
    assert not [r for r in fake.calls if r.method != "GET" and r.url.path.startswith("/rest/")]
    assert all(t.stranger_write == "not tried" and t.user_write_other == "not tried" for t in rep.tables)
    assert rep.to_json()["headline"] == rep.headline()


@pytest.mark.parametrize("address", ["93.184.216.34", "2606:4700:4700::1111"])
def test_guard_pins_checked_address_and_preserves_identity(monkeypatch, address: str) -> None:
    answers = iter([address, "127.0.0.1"])
    seen = []

    def send(request):
        seen.append(request)
        return httpx.Response(200, content=b"ok")

    monkeypatch.setattr(ls, "_addresses", lambda _: [ipaddress.ip_address(next(answers))])
    guard = ls.GuardedTransport(["notes.example.com"], inner=httpx.MockTransport(send))
    url = "https://notes.example.com:8443/a%20b?limit=2"
    with httpx.Client(transport=guard) as client:
        response = client.post(url, content=b"sample", headers={"Host": "wrong.example"})
        assert str(response.url) == url
        with pytest.raises(ls.EgressDenied):
            client.get(url)
    assert len(seen) == 1
    sent = seen[0]
    assert sent.url.host == address
    assert sent.url.port == 8443 and sent.url.raw_path == b"/a%20b?limit=2"
    assert sent.method == "POST" and sent.content == b"sample"
    assert sent.headers["host"] == "notes.example.com:8443"
    assert sent.extensions["sni_hostname"] == "notes.example.com"


def test_guard_destination_errors_do_not_identify_addresses(monkeypatch) -> None:
    client, seen = _guarded(monkeypatch, {})
    with client:
        for answers in ([], ["10.0.0.2"], ["93.184.216.34", "::1"], ["224.0.0.1"]):
            monkeypatch.setattr(ls, "_addresses", lambda _, a=answers: list(map(ipaddress.ip_address, a)))
            with pytest.raises(ls.EgressDenied) as err:
                client.get("https://notes.example.com/")
            assert str(err.value) == "Destination not allowed"
    assert not seen


def test_guard_isolates_tls_pools_by_hostname_and_closes_them(monkeypatch) -> None:
    calls = []
    closed = []

    class Pool(httpx.BaseTransport):
        def __init__(self, **kwargs):
            pass

        def handle_request(self, request):
            calls.append((self, request.url.host, request.extensions["sni_hostname"]))
            return httpx.Response(200, content=b"ok")

        def close(self):
            closed.append(self)

    monkeypatch.setattr(httpx, "HTTPTransport", Pool)
    monkeypatch.setattr(ls, "_addresses", lambda _: [ipaddress.ip_address("93.184.216.34")])
    with httpx.Client(transport=ls.GuardedTransport(["a.example", "b.example"])) as client:
        for host in ("a.example", "b.example", "a.example"):
            client.get(f"https://{host}/")
    first, second, third = calls
    assert first == third and first[0] is not second[0]
    assert first[1:] == ("93.184.216.34", "a.example")
    assert second[1:] == ("93.184.216.34", "b.example")
    assert closed == [first[0], second[0]]


def test_dns_failure_hides_resolver_details(monkeypatch) -> None:
    def unavailable(*args, **kwargs):
        raise ls.socket.gaierror("internal resolver message")

    monkeypatch.setattr(ls.socket, "getaddrinfo", unavailable)
    with pytest.raises(ls.EgressDenied, match=r"^Destination not allowed$"):
        ls._addresses("example.invalid")
