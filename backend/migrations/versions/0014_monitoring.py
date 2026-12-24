"""Scoped request timings and event production timestamps."""

from alembic import op

revision = "0014"
down_revision = "0013"


def upgrade() -> None:
    op.execute("""CREATE TABLE runtime_request(
      trace_id text PRIMARY KEY,workspace_id text NOT NULL REFERENCES workspace ON DELETE CASCADE,
      actor_id uuid NOT NULL,method text NOT NULL,route text NOT NULL,resource text,
      status integer NOT NULL,elapsed_ms integer NOT NULL,config_version text NOT NULL,
      recorded_at timestamptz NOT NULL DEFAULT clock_timestamp())""")
    op.execute("CREATE INDEX runtime_recent ON runtime_request(workspace_id,recorded_at DESC)")
    op.execute("CREATE INDEX runtime_retention ON runtime_request(recorded_at)")
    op.execute("ALTER TABLE turn_event ADD COLUMN emitted_at timestamptz")
    op.execute("ALTER TABLE turn_event ALTER COLUMN emitted_at SET DEFAULT clock_timestamp()")
    op.execute("CREATE INDEX audit_window ON audit_event(workspace_id,occurred_at DESC)")


def downgrade() -> None:
    op.execute("DROP INDEX audit_window")
    op.execute("ALTER TABLE turn_event DROP COLUMN emitted_at")
    op.drop_table("runtime_request")
