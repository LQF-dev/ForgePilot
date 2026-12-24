"""Durable per-strategy scheduling jobs."""

from alembic import op

revision = "0007"
down_revision = "0006"


def upgrade() -> None:
    op.execute("""CREATE TABLE planning_job(
        operation_id text REFERENCES planning_outbox(operation_id) ON DELETE CASCADE,
        strategy text NOT NULL, ordinal integer NOT NULL,
        task_id text NOT NULL REFERENCES planning_task(id) ON DELETE CASCADE,
        task_revision bigint NOT NULL, generation integer NOT NULL,
        status text NOT NULL DEFAULT 'queued' CHECK(status IN
            ('queued','running','retry','succeeded','failed','cancelled')),
        attempt integer NOT NULL DEFAULT 0 CHECK(attempt BETWEEN 0 AND 4),
        owner text, lease_token uuid, lease_until timestamptz, heartbeat_at timestamptz,
        created_at timestamptz NOT NULL DEFAULT now(), available_at timestamptz NOT NULL DEFAULT now(),
        started_at timestamptz, finished_at timestamptz,
        error text, result jsonb,
        PRIMARY KEY(operation_id,strategy), UNIQUE(operation_id,ordinal),
        CHECK((status='running')=(lease_token IS NOT NULL)),
        CHECK((status='running')=(lease_until IS NOT NULL)),
        CHECK((status='succeeded')=(result IS NOT NULL))
    )""")
    op.execute("CREATE INDEX job_task ON planning_job(task_id,task_revision)")
    op.execute("""CREATE INDEX job_due ON planning_job(available_at)
        WHERE status IN ('queued','retry','running')""")
    op.execute("""INSERT INTO planning_job(operation_id,strategy,ordinal,task_id,task_revision,generation)
        SELECT e.operation_id,s.name,s.n,t.id,t.revision,(t.state->'pending'->>'generation')::int
        FROM planning_outbox e JOIN planning_task t ON t.id=e.task_id AND t.revision=e.seq
        CROSS JOIN LATERAL jsonb_array_elements_text(CASE WHEN t.state->'pending'->>'strategy' IS NOT NULL
          THEN jsonb_build_array(t.state->'pending'->>'strategy') ELSE t.state->'strategies' END)
          WITH ORDINALITY AS s(name,n)
        WHERE e.consumed_at IS NULL AND t.status='running'
        AND t.state->'pending'->>'operation_id'=e.operation_id
        AND t.state->'pending'->>'kind'<>'export'""")


def downgrade() -> None:
    op.drop_table("planning_job")
