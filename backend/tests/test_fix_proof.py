""" "Fix it" proof isolation: the restricted proof role, the wall-clock watchdog, cleanup, the
proof-server guard, the archive size cap and the fix branch check.

Real PostgreSQL (the test server stands in for the isolated proof server, as in
test_fixes.py) and real git; nothing here is mocked except, where named, a DNS answer or a
server identity used to exercise one comparison rule."""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import time
from pathlib import Path

import conftest
import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from backend import fixes
from backend.settings import get_settings

SAMPLE = Path(__file__).resolve().parents[2] / "examples" / "vibe-notes-supabase"


@pytest.fixture(autouse=True)
def _fresh_guard_cache():
    fixes._GUARD_CACHE.clear()
    yield
    fixes._GUARD_CACHE.clear()


@pytest.fixture
def proof(settings_override) -> str:
    settings_override(fix_proof_database_url=conftest._ADMIN_URL, fix_proof_timeout_s="4")
    return str(conftest._ADMIN_URL)


def _leftovers(admin: str, database: str, role: str) -> tuple[bool, bool]:
    with fixes._connect(admin) as c:
        db = c.execute("select 1 from pg_database where datname = %s", (database,)).fetchone()
        r = c.execute("select 1 from pg_roles where rolname = %s", (role,)).fetchone()
    return db is not None, r is not None


def _record_names(monkeypatch) -> list[tuple[str, str]]:
    made: list[tuple[str, str]] = []
    original = fixes._proof_names

    def recording(now=None):
        names = original(now)
        made.append(names)
        return names

    monkeypatch.setattr(fixes, "_proof_names", recording)
    return made


# --------------------------------------------------------------------------- H1


def _admin_role() -> str:
    """The cluster admin's name: postgres locally, whatever TEST_DATABASE_URL uses in CI."""
    return str(conninfo_to_dict(fixes._libpq(str(conftest._ADMIN_URL))).get("user") or "postgres")


ESCALATIONS = {
    "alter_self_superuser": 'ALTER ROLE "{role}" SUPERUSER',
    "alter_self_createrole": 'ALTER ROLE "{role}" CREATEROLE',
    "alter_self_bypassrls": 'ALTER ROLE "{role}" BYPASSRLS',
    "alter_admin_password": "ALTER ROLE \"{admin}\" PASSWORD 'pwned'",
    "alter_anon_login": "ALTER ROLE anon LOGIN SUPERUSER",
    "create_role": "CREATE ROLE ari_evil LOGIN",
    "create_database": "CREATE DATABASE ari_evil",
    "copy_to_program": "COPY (select 1) TO PROGRAM 'id'",
    "copy_from_program": "COPY pg_temp_x FROM PROGRAM 'id'",
    "read_server_file": "select pg_read_file('/etc/passwd')",
    "session_authorization": 'SET SESSION AUTHORIZATION "{admin}"',
    "set_role_admin": 'SET ROLE "{admin}"',
    "untrusted_language": "CREATE EXTENSION plpython3u",
}


def test_proof_role_cannot_escalate_and_is_dropped(proof):
    seen: dict[str, str] = {}

    def attempt(dsn: str) -> dict[str, object]:
        info = conninfo_to_dict(dsn)
        seen.update(database=str(info["dbname"]), role=str(info["user"]))
        out: dict[str, object] = {}
        with psycopg.connect(dsn, autocommit=True) as c:
            out["who"] = c.execute(
                "select current_user, rolsuper, rolcreaterole, rolcreatedb, rolbypassrls, "
                "rolinherit from pg_roles where rolname = current_user"
            ).fetchone()
            out["timeout"] = c.execute("show statement_timeout").fetchone()[0]
            for name, stmt in ESCALATIONS.items():
                try:
                    c.execute(stmt.format(role=seen["role"], admin=_admin_role()))
                    out[name] = "ran"
                except psycopg.errors.InsufficientPrivilege:
                    out[name] = "denied"
                except psycopg.Error as exc:
                    out[name] = type(exc).__name__
        return out

    out = fixes._run_proof(proof, attempt)
    assert out.pop("who") == (seen["role"], False, False, False, False, False)
    assert out.pop("timeout") == "4s"
    assert seen["role"].startswith("ari_proof_r_") and seen["database"].startswith("ari_proof_")
    # Everything is refused for lack of privilege, except two that fail for another reason
    # first and are still never run: the table to COPY into does not exist, and an untrusted
    # language needs a superuser (or is not installed at all).
    assert out.pop("copy_from_program") in ("denied", "UndefinedTable")
    assert out.pop("untrusted_language") in ("denied", "FeatureNotSupported", "UndefinedFile")
    assert out == {name: "denied" for name in out}, out
    assert _leftovers(proof, seen["database"], seen["role"]) == (False, False)


def test_watchdog_kills_a_migration_that_lifts_its_own_timeout(proof, tmp_path, monkeypatch):
    made = _record_names(monkeypatch)
    root = tmp_path / "app"
    shutil.copytree(SAMPLE, root, ignore=shutil.ignore_patterns("DEMO_REPORT.md"))
    (root / "supabase" / "migrations" / "20250303000000_slow.sql").write_text(
        "set statement_timeout = 0;\nselect pg_sleep(60);\n", encoding="utf-8"
    )
    started = time.monotonic()
    with pytest.raises(fixes.FixError, match="took longer than 4 seconds"):
        fixes._prove(root, "rls_disabled", "notes")
    elapsed = time.monotonic() - started
    assert 3.5 <= elapsed < 15, elapsed
    [(database, role)] = made
    assert _leftovers(proof, database, role) == (False, False)
    with fixes._connect(proof) as c:
        assert c.execute(
            "select count(*) from pg_stat_activity where usename = %s", (role,)
        ).fetchone() == (0,)


def test_repository_migration_error_is_named_plainly(proof, tmp_path, monkeypatch):
    made = _record_names(monkeypatch)
    root = tmp_path / "app"
    shutil.copytree(SAMPLE, root, ignore=shutil.ignore_patterns("DEMO_REPORT.md"))
    (root / "supabase" / "migrations" / "20250303000000_broken.sql").write_text(
        "alter table public.no_such_table add column x int;\n", encoding="utf-8"
    )
    with pytest.raises(fixes.FixError) as err:
        fixes._prove(root, "rls_disabled", "notes")
    assert str(err.value).startswith("Your migrations failed on a fresh database: ")
    assert "no_such_table" in str(err.value) and "\n" not in str(err.value)
    [(database, role)] = made
    assert _leftovers(proof, database, role) == (False, False)


def test_powerful_existing_api_role_is_refused(proof):
    with fixes._connect(proof) as c:
        c.execute("ALTER ROLE authenticated CREATEDB")
    try:
        with pytest.raises(fixes.FixError, match="'authenticated' role with extra powers"):
            fixes._run_proof(proof, lambda dsn: pytest.fail("must not run"))
    finally:
        with fixes._connect(proof) as c:
            c.execute("ALTER ROLE authenticated NOCREATEDB")


def test_sweep_drops_only_old_proof_leftovers(proof):
    from backend import maintenance

    old_db, old_role = fixes._proof_names(now=time.time() - 2 * 3600)
    new_db, new_role = fixes._proof_names()
    with fixes._connect(proof) as c:
        for db, role in ((old_db, old_role), (new_db, new_role)):
            c.execute(f'CREATE ROLE "{role}" NOLOGIN')
            c.execute(f'CREATE DATABASE "{db}" OWNER "{role}"')
    try:
        dry = maintenance._sweep_fix_proofs(get_settings(), dry_run=True)
        assert dry == {"fix_proof_databases": 1, "fix_proof_roles": 1}
        assert _leftovers(proof, old_db, old_role) == (True, True)
        done = maintenance._sweep_fix_proofs(get_settings(), dry_run=False)
        assert done == {"fix_proof_databases": 1, "fix_proof_roles": 1}
        assert _leftovers(proof, old_db, old_role) == (False, False)
        assert _leftovers(proof, new_db, new_role) == (True, True)
    finally:
        fixes._drop_proof(proof, new_db, new_role)
        fixes._drop_proof(proof, old_db, old_role)


def test_sweep_is_off_without_a_proof_server(settings_override):
    from backend import maintenance

    settings_override(fix_proof_database_url="")
    assert maintenance._sweep_fix_proofs(get_settings(), dry_run=False) == {}


# --------------------------------------------------------------------------- H2


LOCAL_URLS = [
    "postgresql://u:p@127.0.0.1:5432/proof",
    "postgresql://u:p@127.0.0.1/proof",  # no port
    "postgresql://u:p@127.9.9.9:6543/proof",
    "postgresql://u:p@localhost/proof",
    "postgresql://u:p@LocalHost:5432/proof",
    "postgresql://u:p@db.localhost/proof",
    "postgresql://u:p@[::1]:5432/proof",
    "postgresql://u:p@0.0.0.0/proof",
    "postgresql://u:p@/proof",  # no host: the default unix socket
    "postgresql://u:p@/proof?host=/var/run/postgresql",
    "postgresql+psycopg://u:p@proof.example.test/proof?host=/tmp",
    "postgresql://u:p@proof.example.test/proof?hostaddr=127.0.0.1",
    "postgresql://u:p@proof.example.test,localhost/proof",
    "postgresql://u:p@alias-of-me.example.test:5432/proof",  # DNS alias of this machine
]


@pytest.mark.parametrize("url", LOCAL_URLS)
def test_guard_refuses_local_proof_urls_in_production(settings_override, monkeypatch, url):
    real = socket.getaddrinfo

    def fake_dns(host, *a, **k):
        if host == "alias-of-me.example.test":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]
        if host.endswith(".example.test"):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("203.0.113.7", 0))]
        return real(host, *a, **k)

    monkeypatch.setattr(socket, "getaddrinfo", fake_dns)
    monkeypatch.setattr(
        fixes, "_server_identity", lambda u: pytest.fail("refused before connecting")
    )
    settings_override(app_env="production", fix_proof_database_url=url)
    with pytest.raises(fixes.FixError, match="refuses"):
        fixes._proof_db()


def test_guard_compares_server_identity_not_url_text():
    """The same server under a different spelling (another database, a different socket path
    text) is still Ari's own server: compared by what the server reports, not the URL."""
    own = get_settings().database_url
    other_spelling = fixes._libpq(str(conftest._ADMIN_URL))  # same server, database "postgres"
    spellings = [other_spelling]
    socket_dir = str(conninfo_to_dict(other_spelling).get("host") or "")
    if socket_dir.startswith("/"):  # embedded server: also try the socket path with a slash
        with_slash = other_spelling.replace(
            socket_dir.replace("/", "%2F"), (socket_dir + "/").replace("/", "%2F")
        )
        assert with_slash != other_spelling
        spellings.append(with_slash)
    for url in spellings:
        fixes._GUARD_CACHE.clear()
        with pytest.raises(fixes.FixError, match="refuses"):
            fixes._check_proof_server(url, [own], strict=False)


def test_guard_checks_the_migration_url_and_caches(settings_override, monkeypatch):
    ids = {
        "postgresql://u:p@proof.example.test/p": {"sysid": "1", "addr": "203.0.113.7"},
        get_settings().database_url: {"sysid": "2", "addr": "203.0.113.8"},
        "postgresql://u:p@migrate.example.test/app": {"sysid": "1", "addr": "203.0.113.9"},
        "postgresql://u:p@other.example.test/app": {"sysid": "3", "addr": "203.0.113.10"},
    }
    calls: list[str] = []

    def identity(url: str) -> dict:
        calls.append(url)
        return {"port": 5432, "datadir": "/var/lib/postgresql/data", **ids[url]}

    monkeypatch.setattr(fixes, "_server_identity", identity)
    monkeypatch.setattr(fixes, "_local_reason", lambda url: None)
    proof_url = "postgresql://u:p@proof.example.test/p"
    settings_override(
        app_env="production",
        fix_proof_database_url=proof_url,
        migration_database_url="postgresql://u:p@migrate.example.test/app",
    )
    with pytest.raises(fixes.FixError, match="its own database server, which it refuses"):
        fixes._proof_db()
    first = len(calls)
    with pytest.raises(fixes.FixError, match="refuses"):
        fixes._proof_db()
    assert len(calls) == first  # cached for the process

    settings_override(migration_database_url="postgresql://u:p@other.example.test/app")
    assert fixes._proof_db() == proof_url
    first = len(calls)
    assert fixes._proof_db() == proof_url
    assert len(calls) == first


def test_same_server_rules_without_system_identifier():
    base = {"sysid": None, "addr": "10.0.0.5", "port": 5432, "datadir": "/data"}
    assert fixes._same_server(base, dict(base))
    assert fixes._same_server(base, {**base, "addr": "10.0.0.6"})  # same data dir and port
    assert not fixes._same_server(base, {**base, "addr": "10.0.0.6", "datadir": "/other"})
    assert not fixes._same_server(base, {**base, "port": 5433})
    sockets = {**base, "addr": None, "datadir": None}
    assert fixes._same_server(sockets, dict(sockets))
    assert not fixes._same_server({**base, "sysid": "1"}, {**base, "sysid": "2"})
    assert fixes._same_server({**base, "sysid": "1"}, {**base, "sysid": "1", "addr": "x"})


def test_unreachable_proof_server_is_not_cached(monkeypatch):
    def down(url):
        raise psycopg.OperationalError("connection refused")

    monkeypatch.setattr(fixes, "_server_identity", down)
    with pytest.raises(fixes.FixError, match="could not check"):
        fixes._check_proof_server("postgresql://u:p@proof.example.test/p", ["x"], strict=False)
    assert fixes._GUARD_CACHE == {}


# --------------------------------------------------------------------------- L6


def _git(*args: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def _repo(path: Path, files: dict[str, bytes]) -> str:
    path.mkdir(parents=True)
    _git("init", "-q", "-b", "main", cwd=path)
    for name, data in files.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_bytes(data)
    _git("add", "-A", cwd=path)
    _git("-c", "user.name=t", "-c", "user.email=t@example.test", "commit", "-qm", "base", cwd=path)
    return _git("rev-parse", "HEAD", cwd=path)


def test_extract_streams_and_caps_the_archive(settings_override, monkeypatch, tmp_path):
    from backend import checkouts

    src = tmp_path / "src"
    sha = _repo(src, {"small.sql": b"select 1;\n", "big.bin": bytes(range(256)) * 64})
    bindings = tmp_path / "bindings.json"
    bindings.write_text(json.dumps([{"repo_id": "repo_x", "local_path": str(src)}]))
    settings_override(repository_bindings_file=str(bindings))
    monkeypatch.setattr(checkouts, "ensure_checkout", lambda *a, **k: None)

    out = tmp_path / "ok"
    out.mkdir()
    fixes._extract("repo_x", sha, out)
    assert (out / "small.sql").read_bytes() == b"select 1;\n"

    monkeypatch.setattr(fixes, "ARCHIVE_LIMIT_BYTES", 4096)
    capped = tmp_path / "capped"
    capped.mkdir()
    with pytest.raises(fixes.FixError, match="larger than"):
        fixes._extract("repo_x", sha, capped)
    assert list(capped.iterdir()) == []


# --------------------------------------------------------------------------- M2


def test_fix_branch_names_the_exact_files():
    a = fixes.fix_branch("k" * 32, {"m.sql": "one"})
    assert a.startswith("ari/fix-" + "k" * 16 + "-")
    assert a == fixes.fix_branch("k" * 32, {"m.sql": "one"})
    assert a != fixes.fix_branch("k" * 32, {"m.sql": "two"})


def test_existing_branch_with_other_changes_fails_closed(tmp_path):
    files = {"supabase/migrations/20250401_fix.sql": "alter table t enable row level security;\n"}
    work = tmp_path / "work"
    base = _repo(work, {"README.md": b"app\n"})
    remote = tmp_path / "remote.git"
    _git("clone", "-q", "--bare", str(work), str(remote), cwd=tmp_path)
    mirror = tmp_path / "mirror.git"
    _git("clone", "-q", "--bare", str(remote), str(mirror), cwd=tmp_path)

    def push_branch(branch: str, content: dict[str, str]) -> None:
        _git("checkout", "-q", "-B", branch, base, cwd=work)
        for name, text in content.items():
            (work / name).parent.mkdir(parents=True, exist_ok=True)
            (work / name).write_text(text)
        _git("add", "-A", cwd=work)
        _git(
            "-c", "user.name=t", "-c", "user.email=t@example.test", "commit", "-qm", "x",
            cwd=work,
        )  # fmt: skip
        _git("push", "-q", "-f", str(remote), f"HEAD:refs/heads/{branch}", cwd=work)

    good = fixes.fix_branch("a" * 32, files)
    push_branch(good, files)
    fixes._verify_branch(mirror, str(remote), {}, good, base, files)  # exactly the proof

    path = next(iter(files))
    for name, content in {
        "different": {path: "alter table t disable row level security;\n"},
        "extra": {**files, "evil.sql": "grant all on t to anon;\n"},
    }.items():
        branch = f"ari/fix-squatted-{name}"
        push_branch(branch, content)
        with pytest.raises(fixes.FixError, match="already has a branch named"):
            fixes._verify_branch(mirror, str(remote), {}, branch, base, files)
