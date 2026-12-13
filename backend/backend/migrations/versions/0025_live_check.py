"""Live check: an owner-verified deployed site per project, and the outside-in checks run on it.

``live_sites`` holds the site, its verification token and when it was verified, and the email of
the owner's test account (never its password). ``live_checks`` holds each run's redacted report.
A test password, when given for one run, is stored encrypted on that run and wiped when the
worker reads it. Off unless the ``live_check`` feature flag is set.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "live_sites",
        sa.Column("project_id", sa.String(80), sa.ForeignKey("projects.id"), primary_key=True),
        sa.Column("site_url", sa.String(500), nullable=False),
        sa.Column("origin", sa.String(300), nullable=False),
        sa.Column("token", sa.String(80), nullable=False),
        sa.Column("verified_at", TS),
        sa.Column("verified_by", sa.String(80)),
        sa.Column("test_email", sa.String(320)),
        sa.Column("test_confirmed_by", sa.String(80)),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "live_checks",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("project_id", sa.String(80), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("state", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("requested_by", sa.String(80), nullable=False),
        sa.Column("origin", sa.String(300), nullable=False),
        sa.Column("try_writes", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("test_email", sa.String(320)),
        sa.Column("test_secret", sa.LargeBinary),
        sa.Column("report", JSONB),
        sa.Column("error", sa.String(500), nullable=False, server_default=""),
        sa.Column("finished_at", TS),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_live_checks_project_id", "live_checks", ["project_id"])


def downgrade() -> None:
    op.drop_index("ix_live_checks_project_id", table_name="live_checks")
    op.drop_table("live_checks")
    op.drop_table("live_sites")
