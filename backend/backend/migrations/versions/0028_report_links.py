"""Shareable read-only security report links.

Only the SHA-256 of each token is stored (``token_hash``, unique), so a database read never
yields a working link. ``expires_at`` is required: every link ends.

Numbered 0028 after 0027 (Supabase grants), which lands separately; renumber on integration
if 0027 changes.
"""

import sqlalchemy as sa
from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "report_links",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("project_id", sa.String(80), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("created_by", sa.String(80), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("revoked_at", TS),
        sa.Column("expires_at", TS, nullable=False),
    )
    op.create_index("ix_report_links_project_id", "report_links", ["project_id"])


def downgrade() -> None:
    op.drop_index("ix_report_links_project_id", table_name="report_links")
    op.drop_table("report_links")
