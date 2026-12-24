"""Persist the report proposal and support independent, immutable trial/re-export runs."""

from alembic import op

revision = "0010"
down_revision = "0009"


def upgrade() -> None:
    op.execute("ALTER TABLE chat_turn ADD COLUMN report jsonb")
    op.execute(
        "ALTER TABLE report_run ALTER COLUMN operation_id DROP NOT NULL, DROP CONSTRAINT report_run_task_id_key"
    )
    op.execute(
        "CREATE UNIQUE INDEX report_primary_run ON report_run(task_id) WHERE operation_id IS NOT NULL"
    )
    op.execute("CREATE INDEX report_task_runs ON report_run(task_id,created_at DESC)")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM report_run WHERE operation_id IS NULL)
        OR EXISTS(SELECT FROM chat_turn WHERE report IS NOT NULL) THEN
        RAISE EXCEPTION 'Chat report history requires 0010'; END IF; END $$""")
    op.execute("DROP INDEX report_task_runs")
    op.execute("DROP INDEX report_primary_run")
    op.execute("ALTER TABLE report_run ALTER COLUMN operation_id SET NOT NULL, ADD UNIQUE(task_id)")
    op.execute("ALTER TABLE chat_turn DROP COLUMN report")
