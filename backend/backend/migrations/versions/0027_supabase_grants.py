"""Supabase consent metadata. Credentials never enter the database."""

import sqlalchemy as sa
from alembic import op

revision = "0027"
down_revision = "0026a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "supabase_grants",
        sa.Column(
            "project_id",
            sa.String(80),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("project_ref", sa.String(20), nullable=False),
        sa.Column("owner_id", sa.String(80), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("generation", sa.String(32), nullable=False),
        sa.Column("session_hash", sa.String(64)),
        sa.Column("state_hash", sa.String(64), unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("active", sa.Boolean, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("supabase_grants")
