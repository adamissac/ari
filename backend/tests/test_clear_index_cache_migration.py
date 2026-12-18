"""0026a clears the code-intelligence index cache and fails the snapshots that pointed at it.

Real PostgreSQL: payloads are written through ``PostgresPayloadStore``, the migration's own
``upgrade()`` runs through Alembic operations, and the follow-up request goes through the
API route that would otherwise reuse a non-failed snapshot.
"""

from __future__ import annotations

import importlib.util
import uuid
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from helpers import setup_project
from sqlalchemy.exc import ProgrammingError

from backend import maintenance
from backend.db import get_engine, snapshots
from backend.intel_store import PostgresPayloadStore, lock_ready_snapshot
from backend.migrate import MIGRATIONS
from backend.settings import get_settings
from shared.ids import IdPrefix, new_id
from shared.intelligence import SnapshotRef, SnapshotStats

SHA = "a" * 40
REASON = "index cleared to free disk; re-indexed on next check"


def _migration() -> Any:
    path = MIGRATIONS / "versions" / "0026a_clear_index_cache.py"
    spec = importlib.util.spec_from_file_location("migration_0026a", path)
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def _run_upgrade(conn: sa.Connection) -> None:
    with Operations.context(MigrationContext.configure(conn)):
        _migration().upgrade()


def _counts(conn: sa.Connection) -> tuple[int, int]:
    # The test role is a superuser, so FORCE RLS does not hide rows: these are true totals.
    return (
        conn.execute(sa.text("SELECT count(*) FROM index_payloads")).scalar_one(),
        conn.execute(sa.text("SELECT count(*) FROM index_snapshots")).scalar_one(),
    )


def _seed(client_factory) -> tuple[Any, dict[str, str], SnapshotRef]:
    alice, bob = client_factory("alice"), client_factory("bob")
    ids = setup_project(alice, bob)
    ref = SnapshotRef(
        project_id=ids["project"],
        repo_id=ids["repo"],
        commit_sha=SHA,
        snapshot_id=new_id(IdPrefix.snp),
        index_version="intel-0.1",
    )
    store = PostgresPayloadStore()
    store.put_payload(ref, "intelligence_index", "index.json", b'{"symbols":[]}')
    store.put_payload(ref, "files", "app/main.py", b"{}")
    store.mark_ready(ref, SnapshotStats(files=1, symbols=0))
    return alice, ids, ref


def test_no_other_table_references_the_index_cache() -> None:
    with get_engine().connect() as conn:
        refs = conn.execute(
            sa.text(
                "SELECT conrelid::regclass::text FROM pg_constraint WHERE contype = 'f' "
                "AND confrelid IN ('index_payloads'::regclass, 'index_snapshots'::regclass)"
            )
        ).all()
    assert refs == []


def test_0026a_clears_cache_and_next_request_indexes_a_new_snapshot(client_factory) -> None:
    alice, ids, ref = _seed(client_factory)
    pending_sha = "b" * 40
    pending = alice.post(
        f"/api/v1/repositories/{ids['repo']}/snapshots", json={"commit_sha": pending_sha}
    )
    assert pending.status_code == 202, pending.text

    with get_engine().begin() as conn:
        assert _counts(conn) == (2, 1)
        assert lock_ready_snapshot(conn, ref)

    with get_engine().begin() as conn:
        _run_upgrade(conn)

    with get_engine().begin() as conn:
        assert _counts(conn) == (0, 0)
        rows = {
            r.id: r
            for r in conn.execute(sa.select(snapshots.c.id, snapshots.c.status, snapshots.c.doc))
        }
        for sid in (ref.snapshot_id, pending.json()["id"]):
            assert rows[sid].status == "failed"
            assert rows[sid].doc["status"] == "failed"
            assert rows[sid].doc["error_message"] == REASON
        assert not lock_ready_snapshot(conn, ref)

    old = alice.get(f"/api/v1/snapshots/{ref.snapshot_id}")
    assert old.status_code == 200 and old.json()["status"] == "failed"

    for sha, old_id in ((SHA, ref.snapshot_id), (pending_sha, pending.json()["id"])):
        r = alice.post(f"/api/v1/repositories/{ids['repo']}/snapshots", json={"commit_sha": sha})
        assert r.status_code == 202, r.text
        assert r.json()["id"] != old_id
        assert r.json()["status"] == "pending"

    # Retention runs cleanly over the now-empty cache tables.
    s = get_settings().model_copy(update={"retention_dry_run": False})
    out = maintenance.run_retention(s=s)
    assert isinstance(out, dict)
    with get_engine().begin() as conn:
        assert _counts(conn) == (0, 0)


def test_0026a_is_denied_for_a_role_without_truncate_and_changes_nothing(client_factory) -> None:
    """Like production's least-privilege ari_app: DML grants, no TRUNCATE, no BYPASSRLS."""
    _alice, _ids, ref = _seed(client_factory)
    role = "probe_" + uuid.uuid4().hex[:10]
    with get_engine().begin() as conn:
        conn.execute(sa.text(f"CREATE ROLE {role} NOLOGIN NOSUPERUSER NOBYPASSRLS"))
        conn.execute(
            sa.text(
                f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {role}"
            )
        )
    try:
        with pytest.raises(ProgrammingError, match="permission denied"):
            with get_engine().begin() as conn:
                conn.execute(sa.text(f"SET LOCAL ROLE {role}"))
                _run_upgrade(conn)
        with get_engine().begin() as conn:
            assert _counts(conn) == (2, 1)
            status = conn.execute(
                sa.select(snapshots.c.status).where(snapshots.c.id == ref.snapshot_id)
            ).scalar_one()
            assert status == "ready"
    finally:
        with get_engine().begin() as conn:
            conn.execute(sa.text(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {role}"))
            conn.execute(sa.text(f"DROP ROLE {role}"))
