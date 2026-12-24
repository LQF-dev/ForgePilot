"""Durable planning tasks and command receipts."""

from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    op.execute("ALTER TABLE chat_user ADD CONSTRAINT planning_identity UNIQUE(id,workspace_id)")
    op.execute("ALTER TABLE conversation ADD CONSTRAINT planning_chat_owner UNIQUE(id,owner_id)")
    op.execute("""CREATE TABLE planning_input(
        workspace_id text REFERENCES workspace ON DELETE CASCADE,id text,month date NOT NULL,
        version integer NOT NULL,snapshot jsonb NOT NULL,PRIMARY KEY(workspace_id,id),
        UNIQUE(workspace_id,month,version))""")
    op.execute("""CREATE TABLE planning_task(
        id text PRIMARY KEY, workspace_id text NOT NULL,user_id uuid NOT NULL,
        parent_id text REFERENCES planning_task(id),parent_revision bigint,
        review_token uuid,review_until timestamptz,labels jsonb NOT NULL,stage text NOT NULL,status text NOT NULL,state jsonb NOT NULL,
        revision bigint NOT NULL CHECK(revision>0),last_seq bigint NOT NULL,
        updated_at timestamptz NOT NULL,created_at timestamptz DEFAULT now(),
        UNIQUE(id,user_id),UNIQUE(id,workspace_id),
        FOREIGN KEY(user_id,workspace_id) REFERENCES chat_user(id,workspace_id) ON DELETE CASCADE,
        CHECK((stage IN ('input_selection','plan_comparison') AND status IN ('waiting','running','failed','cancelled','expired'))
          OR (stage='plan_confirmed' AND status IN ('waiting','running','failed','completed'))
          OR (stage='report_exported' AND status='completed')),
        CHECK ((status='running')=(state->>'pending' IS NOT NULL)),
        CHECK ((status='failed')=(state->>'last_error' IS NOT NULL)))""")
    op.execute("CREATE INDEX planning_lookup ON planning_task(user_id,updated_at DESC)")
    op.execute("""CREATE TABLE planning_conversation(
        task_id text NOT NULL,conversation_id uuid NOT NULL,user_id uuid NOT NULL,
        PRIMARY KEY(task_id,conversation_id),
        FOREIGN KEY(task_id,user_id) REFERENCES planning_task(id,user_id) ON DELETE CASCADE,
        FOREIGN KEY(conversation_id,user_id) REFERENCES conversation(id,owner_id) ON DELETE CASCADE)""")
    op.execute("""CREATE TABLE planning_history(
        task_id text REFERENCES planning_task ON DELETE CASCADE,revision bigint,
        snapshot jsonb NOT NULL,action text NOT NULL,actor text NOT NULL,
        created_at timestamptz DEFAULT now(),PRIMARY KEY(task_id,revision))""")
    op.execute("""CREATE TABLE planning_candidate(
        task_id text REFERENCES planning_task ON DELETE CASCADE,id text,
        input_id text NOT NULL,generation int NOT NULL,details jsonb NOT NULL,
        PRIMARY KEY(task_id,id))""")
    op.execute("""CREATE TABLE planning_command(
        user_id uuid NOT NULL,resource text NOT NULL,key uuid NOT NULL,
        task_id text NOT NULL,request jsonb NOT NULL,response jsonb NOT NULL,
        PRIMARY KEY(user_id,resource,key),
        FOREIGN KEY(task_id,user_id) REFERENCES planning_task(id,user_id) ON DELETE CASCADE)""")
    op.execute("""CREATE TABLE planning_outbox(
        task_id text NOT NULL,seq bigint NOT NULL,kind text NOT NULL,
        operation_id text UNIQUE,payload jsonb NOT NULL,created_at timestamptz DEFAULT now(),
        consumed_at timestamptz,PRIMARY KEY(task_id,seq),
        FOREIGN KEY(task_id,seq) REFERENCES planning_history(task_id,revision) ON DELETE CASCADE)""")
    op.execute(
        "CREATE INDEX planning_pending ON planning_outbox(created_at) WHERE operation_id IS NOT NULL AND consumed_at IS NULL"
    )
    op.execute("""CREATE TABLE production_plan(
        id text PRIMARY KEY,task_id text NOT NULL UNIQUE,workspace_id text NOT NULL,
        month date NOT NULL,version bigint NOT NULL,candidate_id text NOT NULL,
        current_plan boolean NOT NULL,created_at timestamptz DEFAULT now(),
        UNIQUE(workspace_id,month,version),
        FOREIGN KEY(task_id,workspace_id) REFERENCES planning_task(id,workspace_id) ON DELETE CASCADE,
        FOREIGN KEY(task_id,candidate_id) REFERENCES planning_candidate(task_id,id) ON DELETE CASCADE)""")
    op.execute(
        "CREATE UNIQUE INDEX production_current ON production_plan(workspace_id,month) WHERE current_plan"
    )


def downgrade() -> None:
    for name in (
        "production_plan",
        "planning_outbox",
        "planning_command",
        "planning_candidate",
        "planning_history",
        "planning_conversation",
        "planning_task",
        "planning_input",
    ):
        op.execute(f"DROP TABLE {name}")
    op.execute("ALTER TABLE conversation DROP CONSTRAINT planning_chat_owner")
    op.execute("ALTER TABLE chat_user DROP CONSTRAINT planning_identity")
