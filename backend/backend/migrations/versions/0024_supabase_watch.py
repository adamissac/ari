"""Supabase watch: one row per project whose Supabase project Ari checks daily, read-only.

Holds the project ref and the last observation (bucket visibility, tables with row-level
security off, security-advisor lint keys), so the next check can report what changed. No
credential is stored here: read access is designed as an OAuth grant kept in the secret
store (docs/planning/ONGOING_SCANNING.md), and is not built yet.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "supabase_watches",
        sa.Column("project_id", sa.String(80), sa.ForeignKey("projects.id"), primary_key=True),
        sa.Column("project_ref", sa.String(40), nullable=False),
        sa.Column("observation", JSONB),
        sa.Column("observed_at", sa.DateTime(timezone=True)),
        sa.Column("last_status", sa.String(40), nullable=False, server_default="never_checked"),
        sa.Column("last_detail", sa.String(500), nullable=False, server_default=""),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )


def downgrade() -> None:
    op.drop_table("supabase_watches")
