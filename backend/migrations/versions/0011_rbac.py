"""Preserve existing owners and allow additional, explicitly assigned members."""

from alembic import op

revision = "0011"
down_revision = "0010"


def upgrade() -> None:
    op.execute("""ALTER TABLE chat_user DROP CONSTRAINT chat_user_workspace_id_key,
        ADD COLUMN roles text[] NOT NULL DEFAULT '{admin,planner}',
        ADD COLUMN enabled boolean NOT NULL DEFAULT true,
        ADD CONSTRAINT valid_roles CHECK(cardinality(roles)>0 AND roles <@ ARRAY['admin','planner','viewer'])""")
    op.execute("CREATE INDEX members_by_space ON chat_user(workspace_id)")
    op.execute("ALTER TABLE chat_user ALTER COLUMN roles SET DEFAULT '{viewer}'")


def downgrade() -> None:
    # Adding uniqueness fails atomically if shared workspaces exist.
    op.execute(
        "ALTER TABLE chat_user ADD UNIQUE(workspace_id), DROP COLUMN roles, DROP COLUMN enabled"
    )
    op.execute("DROP INDEX members_by_space")
