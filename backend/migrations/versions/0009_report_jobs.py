"""Durable formal report and individually leased render steps."""

from alembic import op

revision = "0009"
down_revision = "0008"


def upgrade() -> None:
    op.execute("""CREATE TABLE report_run(
        id text PRIMARY KEY, task_id text UNIQUE NOT NULL, task_revision bigint NOT NULL,
        operation_id text NOT NULL UNIQUE REFERENCES planning_outbox(operation_id) ON DELETE CASCADE,
        snapshot jsonb NOT NULL, provider text NOT NULL CHECK(provider IN ('demo','deepseek')),
        created_at timestamptz NOT NULL DEFAULT now(),
        FOREIGN KEY(task_id,task_revision) REFERENCES planning_history(task_id,revision) ON DELETE CASCADE)""")
    op.execute("""CREATE TABLE report_job(
        report_id text REFERENCES report_run(id) ON DELETE CASCADE,
        step text CHECK(step IN ('analysis','xlsx','pdf')),
        PRIMARY KEY(report_id,step),
        status text NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','running','retry','failed','succeeded')),
        attempt int NOT NULL DEFAULT 0 CHECK(attempt BETWEEN 0 AND 3),
        total_attempts int NOT NULL DEFAULT 0,
        available_at timestamptz NOT NULL DEFAULT now(),started_at timestamptz,
        heartbeat_at timestamptz,lease_until timestamptz,lease_token uuid,owner text,
        finished_at timestamptz,error text,analysis jsonb,content bytea,
        CHECK((status='running')=(lease_token IS NOT NULL)),
        CHECK((status='running')=(lease_until IS NOT NULL)),
        CHECK((analysis IS NOT NULL)=(step='analysis' AND status='succeeded')),
        CHECK((content IS NOT NULL)=(step<>'analysis' AND status='succeeded')))""")
    op.execute(
        """CREATE INDEX report_ready ON report_job(available_at) WHERE status IN ('queued','retry')"""
    )
    op.execute("""CREATE INDEX report_leases ON report_job(lease_until) WHERE status='running'""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM report_run) THEN
        RAISE EXCEPTION 'Cannot drop stored reports'; END IF; END $$""")
    op.execute("DROP TABLE report_job")
    op.execute("DROP TABLE report_run")
