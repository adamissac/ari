"""Clear the code-intelligence index cache to free disk; each repo re-indexes on its next check.

``index_payloads`` and ``index_snapshots`` are a cache rebuilt from the repository at a
commit. Production held ~8.2 GB there; the owner approved clearing both tables and keeping
everything else (findings, assessments, intelligence memory, audit, the ``snapshots``
history).

``TRUNCATE`` returns the space at once (``DELETE`` would leave dead tuples until VACUUM)
and is not filtered by the tables' FORCE row-level security, so it clears every tenant.
It needs the table owner or the TRUNCATE privilege: migrations run as the admin role
(``MIGRATION_DATABASE_URL``); the least-privilege ``ari_app`` role is denied TRUNCATE, so
this migration fails loudly rather than half-clearing if it ever runs as ``ari_app``.
``RESTRICT`` (the default, spelled out) makes it fail if any other table ever gains a
foreign key into these tables, instead of cascading into data the owner kept.

Every ``snapshots`` row that was ready, pending or indexing is then marked failed (column
and ``doc``), because ``POST /repositories/{id}/snapshots`` reuses a non-failed snapshot
for the same commit and assessment binding would find its payloads gone. A failed row is
history only: the next check creates and indexes a new snapshot.
"""

from alembic import op

revision = "0026a"
down_revision = "0026"
branch_labels = None
depends_on = None

REASON = "index cleared to free disk; re-indexed on next check"


def upgrade() -> None:
    # TRUNCATE takes ACCESS EXCLUSIVE; do not queue forever behind a long reader (and block
    # every later reader behind us). The deploy fails and can be retried instead.
    op.execute("SET LOCAL lock_timeout = '60s'")
    op.execute("TRUNCATE TABLE index_payloads, index_snapshots RESTRICT")
    op.execute(
        f"""
        UPDATE snapshots
        SET status = 'failed',
            doc = doc || jsonb_build_object('status', 'failed', 'error_message', '{REASON}')
        WHERE status IN ('ready', 'pending', 'indexing')
        """
    )
    op.execute("SET LOCAL lock_timeout TO DEFAULT")


def downgrade() -> None:
    # Nothing to restore: the cleared rows were a cache that re-indexing rebuilds, and the
    # snapshots marked failed stay failed (un-failing them would point at missing payloads).
    pass
