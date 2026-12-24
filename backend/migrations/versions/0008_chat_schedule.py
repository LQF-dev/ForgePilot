"""Persist per-turn proposals and private input snapshots."""

from alembic import op

revision = "0008"
down_revision = "0007"


def upgrade() -> None:
    op.execute("ALTER TABLE chat_turn ADD COLUMN schedule jsonb, ADD COLUMN schedule_ref jsonb")
    op.execute("""ALTER TABLE planning_input DROP CONSTRAINT planning_input_workspace_id_month_version_key,
        ADD COLUMN source_turn uuid REFERENCES chat_turn(id) ON DELETE SET NULL""")
    op.execute("""CREATE UNIQUE INDEX planning_effective_input ON planning_input(workspace_id,month,version)
        WHERE id NOT LIKE 'trial-%'""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM planning_input WHERE id LIKE 'trial-%')
        THEN RAISE EXCEPTION 'Private trial history requires 0008'; END IF; END $$""")
    op.execute("DROP INDEX planning_effective_input")
    op.execute(
        "ALTER TABLE planning_input DROP COLUMN source_turn, ADD UNIQUE(workspace_id,month,version)"
    )
    op.execute("ALTER TABLE chat_turn DROP COLUMN schedule, DROP COLUMN schedule_ref")
