"""Usage metering for plans: the organization's plan and a per-organization usage ledger.

Additive only. ``organizations.plan`` defaults to ``free``; only the operator command
(``python -m backend.usage set-plan``) changes it, never a user-facing API.

``usage_events`` holds one row per counted event: a check (``kind='check'``, ``ref_id`` = the
assessment id, ``lines`` filled in once the worker has the source) or a fix (``kind='fix'``,
``ref_id`` = the fix request id). ``UNIQUE (kind, ref_id)`` makes recording idempotent: a
retried job or a reused assessment can never count twice. ``period`` is the first day of the
UTC calendar month the work started in.

Numbered 0029 after the share-report branch's 0028 (itself after Codex's 0027). Neither has
landed on main yet: rechain ``down_revision`` at integration if their numbers change.
"""

import sqlalchemy as sa
from alembic import op

revision = "0029_usage"
down_revision = "0028"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.add_column(
        "organizations",
        sa.Column("plan", sa.String(20), nullable=False, server_default="free"),
    )
    op.create_check_constraint(
        "ck_organizations_plan",
        "organizations",
        "plan in ('free','starter','pro','team')",
    )
    op.create_table(
        "usage_events",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("org_id", sa.String(80), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("period", sa.Date, nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("ref_id", sa.String(80), nullable=False),
        sa.Column("project_id", sa.String(80)),
        sa.Column("repo_id", sa.String(80)),
        sa.Column("commit_sha", sa.String(40)),
        sa.Column("lines", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("basis", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("measured_at", TS),
        sa.CheckConstraint("kind in ('check','fix')", name="ck_usage_events_kind"),
        sa.CheckConstraint(
            "basis in ('pending','full','changed','unmeasured','none')",
            name="ck_usage_events_basis",
        ),
        sa.UniqueConstraint("kind", "ref_id", name="uq_usage_events_kind_ref"),
    )
    op.create_index("ix_usage_events_org_period", "usage_events", ["org_id", "period"])
    op.create_index("ix_usage_events_repo", "usage_events", ["repo_id", "measured_at"])


def downgrade() -> None:
    op.drop_index("ix_usage_events_repo", table_name="usage_events")
    op.drop_index("ix_usage_events_org_period", table_name="usage_events")
    op.drop_table("usage_events")
    op.drop_constraint("ck_organizations_plan", "organizations", type_="check")
    op.drop_column("organizations", "plan")
