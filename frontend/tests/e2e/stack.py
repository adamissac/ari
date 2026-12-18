"""Browser e2e stack: real FastAPI + PostgreSQL + worker + Next.js, then Playwright.

What is real: HTTP API, migrations, session cookies/CSRF, durable queue and worker,
pinned git checkout of the owned examples/payments-lite target, reviewer test
execution, local-dev sandbox checks, Patch/Verify, artifacts, SSE, the Next app.
What is scripted: model replies. The worker's single LLM gateway uses the same
TEST-ONLY transports as backend/tests/test_unified_assessment.py (Sai's reviewer
script + Alan's role scripts), so every agent run is persisted with
provider_mode="fake" and the UI must label it as not live. No API key is used.

Usage (from frontend/):  ../.venv/bin/python tests/e2e/stack.py [playwright args]
Env: TEST_DATABASE_URL (admin URL of an existing Postgres; default embedded pgserver),
     E2E_SKIP_BUILD=1 to reuse an existing `.next` build made with NEXT_PUBLIC_DEV_LOGIN=1.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import sqlalchemy as sa
from cryptography.fernet import Fernet

FRONTEND = Path(__file__).resolve().parents[2]
ROOT = FRONTEND.parent
PAYMENTS = ROOT / "examples" / "payments-lite"
VIBE = ROOT / "examples" / "vibe-notes-supabase"
REPO_NAME = "acme/payments-lite"
WEBHOOK_SECRET = "e2e-webhook-secret-not-real"


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=e2e",
            "-c",
            "user.email=e2e@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.hooksPath=/dev/null",
            *args,
        ],
        text=True,
    ).strip()


def _owned_repo(tmp: Path) -> tuple[Path, str]:
    repo = tmp / "owned-repo"
    shutil.copytree(
        PAYMENTS,
        repo,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.egg-info", ".venv"),
    )
    (repo / "labels.yaml").unlink(
        missing_ok=True
    )  # the answer key never ships with the assessed repo
    _git(repo, "init", "-q")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "payments-lite")
    return repo, _git(repo, "rev-parse", "HEAD")


VIBE_NAME = "acme/vibe-notes"
# share-report.spec.ts: the same sample under a second name, so its first check sees the four
# planted problems whatever fix-it.spec.ts already fixed on acme/vibe-notes.
VIBE_SHARE_NAME = "acme/vibe-notes-share"
VIBE_NAMES = (VIBE_NAME, VIBE_SHARE_NAME)
VIBE_INSTALLATION = 4242


def _vibe_remote(tmp: Path) -> tuple[Path, Path, str]:
    """The Lovable-style sample as a GitHub repository stand-in: a working copy (the owner's
    laptop) and a bare repository served at GITHUB_WEB_URL (file://), so cloning, fetching and
    pushing the fix branch are real git operations."""
    work = tmp / "vibe-work"
    shutil.copytree(
        VIBE, work, ignore=shutil.ignore_patterns("DEMO_REPORT.md", "__pycache__", "node_modules")
    )
    _git(work, "init", "-q", "-b", "main")
    _git(work, "add", ".")
    _git(work, "commit", "-qm", "vibe-notes: first version from the AI builder")
    remote = tmp / "github" / f"{VIBE_NAME}.git"
    remote.parent.mkdir(parents=True)
    subprocess.check_call(["git", "clone", "-q", "--bare", str(work), str(remote)])
    share = tmp / "github" / f"{VIBE_SHARE_NAME}.git"
    subprocess.check_call(["git", "clone", "-q", "--bare", str(work), str(share)])
    _git(work, "remote", "add", "origin", str(remote))
    return work, remote, _git(work, "rev-parse", "HEAD")


def _fake_github(remote: Path, pulls: dict[str, str]) -> None:
    """TEST-ONLY: GitHub replaced at its network edge, for the acme/vibe-notes samples only. Tokens are
    placeholders, "the latest commit" and "changed paths" are read from the bare repository,
    and opening a pull request records it (once per head branch). Every other GitHub call
    fails fast, as it would with no network."""
    import httpx

    from backend import github, recipes
    from backend.api import github_repos

    def _only(full_name: str) -> Path:
        if full_name not in VIBE_NAMES:
            raise httpx.ConnectError(f"no GitHub in the e2e stack ({full_name})")
        return remote.parent / f"{full_name.split('/', 1)[1]}.git"

    def init(self: Any, settings: Any = None, client: Any = None) -> None:
        from backend.settings import get_settings

        self.settings = settings or get_settings()
        self._key = "e2e"
        self._client = client or httpx.Client(base_url="http://127.0.0.1:9", timeout=2.0)
        self._tokens = {}

    def recent_commits(self: Any, iid: int, full_name: str, branch: str, limit: int = 20) -> list:
        bare = _only(full_name)
        sha = _git(bare, "rev-parse", branch)
        return [{"sha": sha, "message": _git(bare, "log", "-1", "--format=%s", sha),
                 "author": "e2e", "committed_at": None, "html_url": None}]  # fmt: skip

    def compare_paths(self: Any, iid: int, full_name: str, base: str, head: str) -> tuple:
        bare = _only(full_name)
        return sorted(_git(bare, "diff", "--name-only", base, head).split()), True

    def open_pull_request(self: Any, iid: int, full_name: str, *, head: str, base: str,
                          title: str, body: str) -> str:  # fmt: skip
        bare = _only(full_name)
        _git(bare, "rev-parse", "--verify", f"refs/heads/{head}")  # the branch was pushed
        if head not in pulls:
            pulls[head] = f"https://github.com/{full_name}/pull/{len(pulls) + 1}"
        return pulls[head]

    github.GitHubApp.__init__ = init  # type: ignore[method-assign]
    github.GitHubApp.installation_token = (  # type: ignore[method-assign]
        lambda self, iid, write=False, repository=None: "e2e-placeholder-not-a-token"
    )
    github.GitHubApp.recent_commits = recent_commits  # type: ignore[method-assign]
    github.GitHubApp.compare_paths = compare_paths  # type: ignore[method-assign]
    github.GitHubApp.open_pull_request = open_pull_request  # type: ignore[method-assign]
    allowed = lambda conn, uid, full_name, iid: full_name in VIBE_NAMES and iid == VIBE_INSTALLATION  # noqa: E731
    github_repos.can_connect = allowed  # type: ignore[assignment]
    github_repos.verify_installation_access = lambda full_name, iid: _only(full_name)  # type: ignore[assignment]
    github_repos.verify_user_access = lambda full_name, iid, *a, **k: _only(full_name)  # type: ignore[assignment]
    github_repos._refresh_personal_installation_repositories = lambda *a, **k: False  # type: ignore[assignment]
    recipes.enqueue = lambda *a, **k: None  # type: ignore[assignment]


def _admin_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        return (
            url
            if not url.startswith("postgresql://")
            else "postgresql+psycopg://" + url[len("postgresql://") :]
        )
    from backend.devdb import start

    return start(ROOT / ".dev" / "pgtest", database="postgres")


def _wait(url: str, timeout: float = 60) -> None:
    import urllib.request

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2):
                return
        except Exception:
            time.sleep(0.25)
    raise RuntimeError(f"{url} did not become ready")


def main(argv: list[str]) -> int:
    admin_url = _admin_url()
    name = f"e2e_{uuid.uuid4().hex[:10]}"
    admin = sa.create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(sa.text(f'CREATE DATABASE "{name}"'))
    tmp = Path(tempfile.mkdtemp(prefix="hackatl-e2e-"))
    server = thread = worker_thread = next_proc = live_site = None
    live_name = f"{name}_live"
    stop = threading.Event()
    try:
        repo, sha = _owned_repo(tmp)
        vibe_work, vibe_remote, vibe_sha = _vibe_remote(tmp)
        pulls: dict[str, str] = {}
        bindings = tmp / "bindings.json"
        bindings.write_text("[]")
        api_port = _port()
        os.environ.update(
            APP_ENV="test",
            DATABASE_URL=sa.engine.make_url(admin_url)
            .set(database=name)
            .render_as_string(hide_password=False),
            ARTIFACT_STORE_URI=(tmp / "artifacts").as_uri(),
            AUTH_DEV_LOGIN_ENABLED="true",
            AUTH_DEV_LOGIN_BURST="500",
            ANTHROPIC_API_KEY="",
            GITHUB_WEBHOOK_SECRET=WEBHOOK_SECRET,
            RATE_LIMIT_PER_MINUTE="100000",
            RATE_LIMIT_READ_PER_MINUTE="100000",
            REPOSITORY_BINDINGS_FILE=str(bindings),
            SECURITY_SANDBOX="local-dev",
            SECURITY_WORKDIR=str(tmp / "work"),
            SECURITY_AGENTS_WORKDIR=str(tmp / "work"),
            SECURITY_AGENTS_LABELS=str(PAYMENTS / "labels.yaml"),
            ORCHESTRATOR_FACTORY="security_agents.api:build_orchestrator",
            CODE_INTELLIGENCE_FACTORY="code_intelligence.api:build_service",
            # Live check: on, against the sample app's local stand-in on loopback (test only).
            FEATURE_FLAGS="live_check",
            LIVE_CHECK_ALLOW_LOOPBACK="true",
            CONTROL_SECRET_KEY=Fernet.generate_key().decode(),
            # Fix it: the bare repositories above stand in for github.com (file://), and fixes
            # are proven on throwaway databases on the test Postgres (our own sample only).
            GITHUB_WEB_URL=(tmp / "github").as_uri(),
            FIX_PROOF_DATABASE_URL=admin_url,
        )
        os.environ.pop("SECURITY_AGENTS_TARGET_DIR", None)
        from backend.settings import get_settings

        get_settings.cache_clear()
        from backend.migrate import upgrade

        upgrade()
        _fake_github(vibe_remote, pulls)

        # TEST-ONLY scripted model transport (see module docstring).
        import code_review

        sys.path[:0] = [
            str(Path(code_review.__file__).resolve().parents[1] / "tests"),
            str(ROOT / "backend" / "tests"),
        ]
        from cr_fakes import fake  # type: ignore[import-not-found]
        from sa_bridge import AlanScriptTransport  # type: ignore[import-not-found]
        from test_reviewer_agent import (  # type: ignore[import-not-found]
            pl_repair_script,
            pl_review_script,
        )

        from backend import llm, worker
        from code_review.agent import _prompt  # type: ignore[import-not-found]

        repair_marker = _prompt("repair_v1.md").splitlines()[0]

        class ReviewerScripts:
            """The reviewer's review and repair turns as separate scripts, routed by system
            prompt, restarting on each fresh conversation. One shared script let a repair
            consume leftover review turns (IndexError) when runs interleaved or retried."""

            mode = "fake"

            def __init__(self) -> None:
                self.live: dict[str, Any] = {}

            def create(self, request: dict[str, Any]) -> Any:
                kind = "repair" if repair_marker in request["system"] else "review"
                if kind not in self.live or len(request["messages"]) == 1:
                    self.live[kind] = fake(
                        pl_repair_script("target/tests/generated/test_cr_refund_bound.py")
                        if kind == "repair"
                        else pl_review_script(SimpleNamespace(repo=repo))
                    )
                return self.live[kind].create(request)

        bridge = AlanScriptTransport(repo / "target", fallback=ReviewerScripts())
        llm.TRANSPORT_OVERRIDE = lambda: bridge
        # Several UI journeys execute independent assessments in this stack. Give
        # each one a fresh scripted conversation, retaining its real gateway hooks.
        # A single shared FakeTransport would exhaust the reviewer after run one.
        original_build_gateway = llm.build_gateway
        assessment_transports: dict[str, AlanScriptTransport] = {}

        def isolated_gateway(**kwargs: Any) -> llm.LLMGateway:
            owner = getattr(kwargs.get("charge"), "__self__", None)
            assessment_id = getattr(owner, "assessment_id", None)
            if assessment_id and kwargs.get("transport") is None:
                if assessment_id not in assessment_transports:
                    assessment_transports[assessment_id] = AlanScriptTransport(
                        repo / "target", fallback=ReviewerScripts()
                    )
                kwargs["transport"] = assessment_transports[assessment_id]
            return original_build_gateway(**kwargs)

        llm.build_gateway = isolated_gateway

        import uvicorn

        from backend.main import create_app

        sock = socket.socket()
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", api_port))
        server = uvicorn.Server(uvicorn.Config(create_app(), log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        _wait(f"http://127.0.0.1:{api_port}/healthz")

        def work() -> None:
            while not stop.is_set():
                try:
                    if not worker.drain(max_jobs=10):
                        time.sleep(0.2)
                except Exception as exc:  # surface, keep serving so the UI shows the failure
                    print(f"[e2e worker] {type(exc).__name__}: {exc}", file=sys.stderr)
                    time.sleep(0.5)

        worker_thread = threading.Thread(target=work, daemon=True)
        worker_thread.start()

        # Operator setup the UI cannot do: two org owners, a project and the repo binding
        # (REPOSITORY_BINDINGS_FILE is an operator registry, not a user-facing API).
        import httpx

        from backend.db import memberships, transaction

        base = f"http://127.0.0.1:{api_port}/api/v1"
        alice = httpx.Client(base_url=base)
        me = (
            alice.post("/auth/dev/login", json={"github_login": "e2e-alice"})
            .raise_for_status()
            .json()
        )
        bob = (
            httpx.Client(base_url=base)
            .post("/auth/dev/login", json={"github_login": "e2e-bob"})
            .raise_for_status()
            .json()
        )
        with transaction() as conn:
            conn.execute(
                sa.insert(memberships).values(
                    org_id=me["memberships"][0]["organization"]["id"],
                    user_id=bob["user"]["id"],
                    role="owner",
                )
            )
        alice.headers["X-CSRF-Token"] = me["csrf_token"]
        pid = (
            alice.post(
                "/projects",
                json={"name": "payments-lite (e2e)", "settings": {"delivery_mode": "manual"}},
            )
            .raise_for_status()
            .json()["id"]
        )
        rid = (
            alice.post(f"/projects/{pid}/repositories", json={"full_name": REPO_NAME})
            .raise_for_status()
            .json()["id"]
        )
        # The commit-workspace journey completes its own runs. Keep its findings/approvals
        # separate from the original journey's exact-count assertions.
        workspace_pid = (
            alice.post(
                "/projects",
                json={"name": "commit-workspace (e2e)", "settings": {"delivery_mode": "manual"}},
            )
            .raise_for_status()
            .json()["id"]
        )
        workspace_name = "acme/commit-workspace"
        workspace_rid = (
            alice.post(
                f"/projects/{workspace_pid}/repositories", json={"full_name": workspace_name}
            )
            .raise_for_status()
            .json()["id"]
        )
        # usage-meter.spec.ts: a repository no other journey checks, so its first check counts
        # the repository's size on the meter whatever ran before it.
        usage_pid = (
            alice.post(
                "/projects",
                json={"name": "usage meter (e2e)", "settings": {"delivery_mode": "manual"}},
            )
            .raise_for_status()
            .json()["id"]
        )
        usage_rid = (
            alice.post(
                f"/projects/{usage_pid}/repositories", json={"full_name": "acme/usage-meter"}
            )
            .raise_for_status()
            .json()["id"]
        )
        bindings.write_text(
            json.dumps(
                [
                    {"repo_id": rid, "local_path": str(repo), "subdir": "."},
                    {"repo_id": workspace_rid, "local_path": str(repo), "subdir": "."},
                    {"repo_id": usage_rid, "local_path": str(repo), "subdir": "."},
                ]
            )
        )
        from backend.db import snapshots
        from shared.base import utcnow
        from shared.ids import IdPrefix, new_id
        from shared.intelligence import Snapshot, SnapshotStatus

        # Valid Snapshot JSONB so GET /repositories/{id}/snapshots can
        # model_validate. Status stays indexing (not ready) so pages.spec still
        # sees "No indexed snapshot"; first-responder only needs the row.
        snap = Snapshot(
            id=new_id(IdPrefix.snp),
            repo_id=rid,
            commit_sha=sha,
            status=SnapshotStatus.indexing,
            index_version="e2e-phase7c",
            created_at=utcnow(),
        )
        with transaction() as conn:
            for s in (snap,):
                conn.execute(
                    sa.insert(snapshots).values(
                        id=s.id,
                        repo_id=s.repo_id,
                        commit_sha=s.commit_sha,
                        index_version=s.index_version,
                        status=s.status.value,
                        doc=s.model_dump(mode="json"),
                    )
                )
        alice.close()

        # The "deployed" app for live-check.spec.ts: the vibe-notes sample on its stand-in.
        with admin.connect() as c:
            c.execute(sa.text(f'CREATE DATABASE "{live_name}"'))
        spec = importlib.util.spec_from_file_location("local_supabase", VIBE / "local_supabase.py")
        assert spec is not None and spec.loader is not None
        stand_in = importlib.util.module_from_spec(spec)
        sys.modules["local_supabase"] = stand_in
        spec.loader.exec_module(stand_in)
        live_dsn = sa.engine.make_url(admin_url).set(drivername="postgresql", database=live_name)
        live_site = stand_in.start(
            live_dsn.render_as_string(hide_password=False), VIBE, control=True
        )
        live_site.serve_token(None)

        web_port = _port()
        os.environ.setdefault(
            "DEMO_ACCESS_CODE", "e2e-demo-access-code"
        )  # demo account gate (proxy.ts)
        env = {
            **os.environ,
            "BACKEND_ORIGIN": f"http://127.0.0.1:{api_port}",
            "NEXT_PUBLIC_DEV_LOGIN": "1",
        }
        env.pop("NODE_OPTIONS", None)
        if os.environ.get("E2E_SKIP_BUILD") != "1":
            subprocess.run(["npx", "next", "build"], cwd=FRONTEND, env=env, check=True)
        next_proc = subprocess.Popen(
            ["npx", "next", "start", "--port", str(web_port), "--hostname", "127.0.0.1"],
            cwd=FRONTEND,
            env=env,
        )
        _wait(f"http://127.0.0.1:{web_port}/lab/bundles")

        result = subprocess.run(
            ["npx", "playwright", "test", *argv],
            cwd=FRONTEND,
            env={
                **env,
                "E2E_BASE_URL": f"http://127.0.0.1:{web_port}",
                "E2E_API": base,
                "E2E_PROJECT_ID": pid,
                "E2E_REPO_ID": rid,
                "E2E_REPO": REPO_NAME,
                "E2E_WORKSPACE_PROJECT_ID": workspace_pid,
                "E2E_WORKSPACE_REPO_ID": workspace_rid,
                "E2E_WORKSPACE_REPO": workspace_name,
                "E2E_COMMIT": sha,
                "E2E_USAGE_PROJECT_ID": usage_pid,
                "E2E_USAGE_REPO_ID": usage_rid,
                "E2E_WEBHOOK_SECRET": WEBHOOK_SECRET,
                "E2E_LIVE_SITE": live_site.site_url,
                "E2E_LIVE_TEST_EMAIL": stand_in.PEOPLE[0].email,
                "E2E_LIVE_TEST_PASSWORD": stand_in.PEOPLE[0].password,
                "E2E_VIBE_REPO": VIBE_NAME,
                "E2E_VIBE_SHARE_REPO": VIBE_SHARE_NAME,
                "E2E_VIBE_INSTALLATION": str(VIBE_INSTALLATION),
                "E2E_VIBE_WORK": str(vibe_work),
                "E2E_VIBE_COMMIT": vibe_sha,
            },
            check=False,
        )
        return result.returncode
    finally:
        stop.set()
        if next_proc:
            next_proc.terminate()
            try:
                next_proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                next_proc.kill()
        if server:
            server.should_exit = True
        if thread:
            thread.join(timeout=10)
        if worker_thread:
            worker_thread.join(timeout=10)
        if live_site:
            live_site.stop()
        if "backend.db" in sys.modules:
            from backend.db import get_engine

            get_engine().dispose()
        with admin.connect() as c:
            c.execute(sa.text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            c.execute(sa.text(f'DROP DATABASE IF EXISTS "{live_name}" WITH (FORCE)'))
        admin.dispose()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
