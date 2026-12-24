"""Keep the page visible at submission with its chat turn."""

from alembic import op

revision = "0005"
down_revision = "0004"


def upgrade() -> None:
    op.execute("ALTER TABLE chat_turn ADD COLUMN page_context jsonb")


def downgrade() -> None:
    op.execute("ALTER TABLE chat_turn DROP COLUMN page_context")
