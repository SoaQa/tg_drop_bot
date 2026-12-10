"""Additional required subscriptions, separate from the publication channel."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0014_required_chats"
down_revision = "0013_hard_transition_budget"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "giveaways",
        sa.Column(
            "required_chats",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("giveaways", "required_chats")
