"""Fix requests: one "Fix it" per problem (stable finding key) and repository.

The partial unique index makes the request idempotent: a second click or a retried job finds
the open request instead of starting another, so at most one pull request is opened per
problem. A failed request can be asked for again.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "fix_requests",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("project_id", sa.String(80), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("repo_id", sa.String(80), sa.ForeignKey("repositories.id"), nullable=False),
        sa.Column("finding_id", sa.String(80), sa.ForeignKey("findings.id"), nullable=False),
        sa.Column("finding_key", sa.String(64), nullable=False),
        sa.Column("state", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("message", sa.String(1000), nullable=False, server_default=""),
        sa.Column("proof", JSONB),
        sa.Column("files", JSONB),
        sa.Column("branch", sa.String(200)),
        sa.Column("pr_url", sa.String(500)),
        sa.Column("requested_by", sa.String(80), nullable=False),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_index(
        "uq_fix_requests_open_key",
        "fix_requests",
        ["repo_id", "finding_key"],
        unique=True,
        postgresql_where=sa.text("state <> 'failed'"),
    )


def downgrade() -> None:
    op.drop_index("uq_fix_requests_open_key", table_name="fix_requests")
    op.drop_table("fix_requests")
