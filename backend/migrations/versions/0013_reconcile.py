"""Persist remote submission intent before network I/O."""

from alembic import op

revision = "0013"
down_revision = "0012"


def upgrade() -> None:
    op.execute("""ALTER TABLE planning_job DROP CONSTRAINT planning_job_status_check,
        ADD CONSTRAINT planning_job_status_check CHECK(status IN ('queued','running','unknown','retry','succeeded','failed','cancelled')),
        ADD COLUMN remote_url text,
        ADD COLUMN remote_key uuid UNIQUE,
        ADD COLUMN check_count integer NOT NULL DEFAULT 0,
        ADD COLUMN check_after timestamptz,
        ADD COLUMN check_token uuid,
        ADD COLUMN remote_state text,
        ADD CONSTRAINT valid_probe CHECK ((check_after IS NULL OR (remote_key IS NOT NULL AND remote_url IS NOT NULL AND status IN ('unknown','cancelled'))) AND (status <> 'unknown' OR check_after IS NOT NULL))""")
    op.execute("CREATE INDEX probe_due ON planning_job(check_after) WHERE check_after IS NOT NULL")


def downgrade() -> None:
    op.execute(
        """DO $$ BEGIN IF EXISTS(SELECT FROM planning_job WHERE check_after IS NOT NULL OR (remote_url IS NOT NULL AND status IN ('queued','running','retry'))) THEN RAISE EXCEPTION 'Unfinished external jobs require 0013'; END IF; END $$"""
    )
    op.execute("""ALTER TABLE planning_job DROP CONSTRAINT valid_probe,DROP CONSTRAINT planning_job_status_check,
        DROP COLUMN remote_url,DROP COLUMN remote_key,DROP COLUMN check_count,DROP COLUMN check_after,DROP COLUMN check_token,DROP COLUMN remote_state,
        ADD CONSTRAINT planning_job_status_check CHECK(status IN ('queued','running','retry','succeeded','failed','cancelled'))""")
