"""Memory recycling (backend/worker.py MemoryGuard, WORKER_MAX_RSS_MB).

A worker over the limit after a job restarts in place once the queue is empty: same pid,
fresh memory. Back-to-back jobs reuse the warm process unless its memory keeps growing."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from backend import cli, preflight, worker
from backend.settings import get_settings

SCRIPT = """
import os, sys
from backend import worker
if os.environ.get("ARI_TEST_RESTARTED"):
    print("restarted", os.getpid(), os.environ.get("WORKER_RECYCLED"), flush=True)
    sys.exit(0)
jobs = int(os.environ["ARI_TEST_JOBS"])
leak = []
def run_one(owner, kinds=None):
    global jobs
    if jobs == 0:
        return None
    jobs -= 1
    if os.environ.get("ARI_TEST_LEAK"):
        leak.append(bytearray(int(os.environ["ARI_TEST_LEAK"]) * 2**20))
        leak[-1][::4096] = b"x" * len(leak[-1][::4096])  # touch every page: resident
    os.environ["ARI_TEST_RESTARTED"] = "1"
    print("job", os.getpid(), flush=True)
    return "job"
worker.run_one = run_one
code = worker.main([])
print("exited", os.getpid(), flush=True)
sys.exit(code)
"""


def _run(limit: str, jobs: int = 1, **extra: str) -> subprocess.Popen[str]:
    env = {
        **os.environ,
        "WORKER_MAX_RSS_MB": limit,
        "ARI_TEST_JOBS": str(jobs),
        "WORKER_POLL_INTERVAL_S": "0.05",
        "PYTHONPATH": os.pathsep.join(
            str(Path(__file__).resolve().parents[2] / d)
            for d in ("backend", "shared", "monitoring", "standards")
        ),
        **extra,
    }
    for k in ("ARI_TEST_RESTARTED", "WORKER_RECYCLED", "WORKER_IDLE_EXIT_S", "ARI_TEST_LEAK"):
        if k not in extra:
            env.pop(k, None)
    return subprocess.Popen(
        [sys.executable, "-c", SCRIPT], stdout=subprocess.PIPE, text=True, env=env
    )


def _lines(proc: subprocess.Popen[str]) -> list[list[str]]:
    out, _ = proc.communicate(timeout=60)
    assert proc.returncode == 0
    return [line.split() for line in out.strip().splitlines()]


@pytest.mark.skipif(worker.rss_mb() is None, reason="needs /proc")
def test_worker_over_the_limit_restarts_in_place_once_idle():
    first, second = _lines(_run("1"))
    assert (first[0], second[0]) == ("job", "restarted")
    assert first[1] == second[1]  # same pid: execv, not a new process
    assert second[2] == "1"


@pytest.mark.skipif(worker.rss_mb() is None, reason="needs /proc")
def test_back_to_back_jobs_reuse_the_warm_worker():
    """Production restarted after every job: the limit (250 MB) sits below what one normal
    job leaves behind. Over the limit, three queued jobs now run in one process, and it
    restarts only when the queue is empty."""
    lines = _lines(_run("1", jobs=3))
    assert [line[0] for line in lines] == ["job", "job", "job", "restarted"]
    assert len({line[1] for line in lines}) == 1


@pytest.mark.skipif(worker.rss_mb() is None, reason="needs /proc")
def test_pool_worker_over_the_limit_exits_instead_of_restarting():
    """A worker the pool started just leaves; the pool starts a fresh one for the next job."""
    lines = _lines(_run("1", jobs=2, WORKER_IDLE_EXIT_S="60"))
    assert [line[0] for line in lines] == ["job", "job", "exited"]


@pytest.mark.skipif(worker.rss_mb() is None, reason="needs /proc")
def test_growing_worker_restarts_right_after_the_job():
    """Memory climbing job after job is a leak: restart even though more jobs are queued."""
    lines = _lines(_run("1", jobs=10, ARI_TEST_LEAK="40", WORKER_RSS_GROWTH_MB="100"))
    assert [line[0] for line in lines] == ["job"] * 4 + ["restarted"]


@pytest.mark.parametrize("recycled", [True, False])
def test_recycled_worker_skips_the_migration_check(monkeypatch, recycled):
    """A rolling deploy migrates the database under the old container's workers."""

    def behind() -> None:
        raise SystemExit("preflight migration check failed")

    monkeypatch.setattr(preflight, "require_config", lambda **_: None)
    monkeypatch.setattr(preflight, "require_migrated", behind)
    monkeypatch.setattr(worker, "main", lambda: 0)
    monkeypatch.setattr("backend.ops_logging.configure_logging", lambda: None)
    if recycled:
        monkeypatch.setenv(preflight.RECYCLED_ENV, "1")
    else:
        monkeypatch.delenv(preflight.RECYCLED_ENV, raising=False)
    with pytest.raises(SystemExit) as exit_:
        cli.worker()
    assert exit_.value.code == (0 if recycled else "preflight migration check failed")


@pytest.mark.skipif(worker.rss_mb() is None, reason="needs /proc")
def test_worker_under_the_limit_keeps_running():
    proc = _run("100000", jobs=1000)
    try:
        assert proc.stdout is not None
        assert proc.stdout.readline().split()[0] == "job"
        assert proc.stdout.readline().split()[0] == "job"  # same process took the next job
    finally:
        proc.kill()
        proc.wait()


def test_memory_guard_policy():
    g = worker.MemoryGuard(limit_mb=250, growth_mb=256)
    assert g.after_job(700) is None  # over the limit, but no growth: keep the warm process
    assert g.after_job(720) is None
    assert g.when_idle(720) == "idle at 720 MB (limit 250 MB)"
    assert g.when_idle(720) is None  # once per job
    assert g.after_job(990) == "grew 290 MB over 3 jobs to 990 MB"
    under = worker.MemoryGuard(limit_mb=250, growth_mb=256)
    assert under.after_job(200) is None and under.when_idle(200) is None
    off = worker.MemoryGuard(limit_mb=0, growth_mb=256)
    assert off.after_job(5000) is None and off.when_idle(5000) is None


def test_release_memory_returns_freed_heap_to_the_os():
    """Freed heap stays resident while a few survivors pin it, until trimmed (glibc).

    A job that leaves one object in 500 alive (a cache entry, a logged record) keeps the
    whole glibc heap it grew; ``release_memory`` hands the free pages back."""
    if worker.rss_mb() is None or worker._MALLOC_TRIM is None:
        pytest.skip("needs /proc and glibc")
    code = (
        "from backend import worker\n"
        "before = worker.rss_mb()\n"
        "junk = [bytes(1000) for _ in range(300_000)]\n"
        "keep = junk[::500]\n"
        "del junk\n"
        "held = worker.rss_mb()\n"
        "worker.release_memory()\n"
        "print(before, held, worker.rss_mb())\n"
    )
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            str(Path(__file__).resolve().parents[2] / d)
            for d in ("backend", "shared", "monitoring", "standards")
        ),
    }
    out = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=True,
    ).stdout
    before, held, after = map(float, out.split())
    assert held - before > 100  # ~300 MB freed but still resident
    assert after < held - 100  # most of it goes back once released


def test_limit_is_off_by_default(monkeypatch):
    monkeypatch.delenv("WORKER_MAX_RSS_MB", raising=False)
    get_settings.cache_clear()
    try:
        assert get_settings().worker_max_rss_mb == 0
        assert worker.over_memory_limit() is False
    finally:
        get_settings.cache_clear()


def test_database_blip_while_claiming_does_not_kill_the_worker(settings_override, monkeypatch):
    """Before: an OperationalError from the claim escaped main() and the worker died. Under
    start.sh with resident workers, any exited process restarts the whole service."""
    import signal

    from sqlalchemy import exc as sa_exc

    settings_override(worker_idle_exit_s="0.2", worker_poll_interval_s="0.01")
    monkeypatch.setattr(signal, "signal", lambda *a: None)
    monkeypatch.setattr(worker.threading.Event, "wait", lambda self, t=None: self.is_set())
    calls = []

    def run_one(owner, kinds=None):
        calls.append(owner)
        if len(calls) == 1:
            raise sa_exc.OperationalError("SELECT ... FOR UPDATE", {}, Exception("conn reset"))
        return None

    monkeypatch.setattr(worker, "run_one", run_one)
    assert worker.main([]) == 0
    assert len(calls) >= 2  # it kept polling after the failed claim
