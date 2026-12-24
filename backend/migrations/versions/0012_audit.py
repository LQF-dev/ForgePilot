"""Workspace audit journal. Business transitions commit with their evidence."""

from alembic import op

revision = "0012"
down_revision = "0011"

HOOKS = {
    "input_draft": "INSERT OR UPDATE OF status",
    "planning_history": "INSERT",
    "report_job": "INSERT OR UPDATE OF status",
    "chat_turn": "INSERT OR UPDATE OF status",
}


def upgrade() -> None:
    op.execute("""CREATE TABLE audit_event(
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        workspace_id text NOT NULL REFERENCES workspace ON DELETE CASCADE,
        actor_id uuid NOT NULL, origin text NOT NULL, action text NOT NULL,
        outcome text NOT NULL CHECK(outcome IN ('success','failed','denied','conflict','pending')),
        resource text NOT NULL, trace_id text NOT NULL,
        details jsonb NOT NULL DEFAULT '{}'::jsonb)""")
    op.execute("CREATE INDEX audit_recent ON audit_event(workspace_id,id DESC)")
    op.execute("CREATE INDEX audit_trace ON audit_event(workspace_id,trace_id,id DESC)")
    op.execute("""CREATE FUNCTION protect_audit() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP='DELETE' AND NOT EXISTS(SELECT 1 FROM workspace WHERE id=OLD.workspace_id) THEN RETURN OLD; END IF;
          RAISE EXCEPTION 'Audit records are append only';
        END $$""")
    op.execute("""CREATE TRIGGER audit_guard BEFORE UPDATE OR DELETE ON audit_event
        FOR EACH ROW EXECUTE FUNCTION protect_audit()""")
    op.execute("""CREATE FUNCTION capture_audit() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE w text; u uuid; src text := 'user'; event_name text; result text := 'success';
        target text; trace text; info jsonb;
    BEGIN
        IF TG_OP='UPDATE' THEN IF NEW.status=OLD.status THEN RETURN NEW; END IF; END IF;
        IF TG_TABLE_NAME='input_draft' THEN
            SELECT c.owner_id INTO STRICT u FROM chat_turn t JOIN conversation c ON c.id=t.conversation_id WHERE t.id=NEW.turn_id;
            w:=NEW.workspace_id; trace:=NEW.turn_id; target:=NEW.id;
            event_name:='draft.'||NEW.status;
            IF NEW.status='pending' THEN src:='agent'; result:='pending';
            ELSIF NEW.status='conflict' THEN result:='conflict';
            ELSIF NEW.status='expired' THEN result:='failed'; END IF;
            info:=jsonb_build_object('month',NEW.month,'base_version',NEW.base_version,'version',NEW.applied_version,'count',jsonb_array_length(NEW.changes));
        ELSIF TG_TABLE_NAME='planning_history' THEN
            SELECT workspace_id,user_id INTO STRICT w,u FROM planning_task WHERE id=NEW.task_id;
            target:=NEW.task_id; trace:=target; event_name:='task.'||NEW.action;
            IF NEW.actor='worker' THEN src:='worker'; END IF;
            IF NEW.snapshot#>>'{task,status}'='failed' THEN result:='failed'; END IF;
            info:=jsonb_build_object('revision',NEW.revision,'stage',NEW.snapshot#>>'{task,stage}','status',NEW.snapshot#>>'{task,status}');
        ELSIF TG_TABLE_NAME='report_job' THEN
            SELECT t.workspace_id,t.user_id,t.id INTO STRICT w,u,trace FROM report_run r JOIN planning_task t ON t.id=r.task_id WHERE r.id=NEW.report_id;
            target:=NEW.report_id; event_name:='report.'||NEW.step||'.'||NEW.status;
            IF NEW.status<>'queued' THEN src:='worker'; END IF;
            IF NEW.status IN ('failed','retry') THEN result:='failed';
            ELSIF NEW.status IN ('running','queued') THEN result:='pending'; END IF;
            info:=jsonb_build_object('attempt',NEW.total_attempts,'step',NEW.step);
        ELSE
            IF NEW.status='streaming' THEN RETURN NEW; END IF;
            SELECT a.workspace_id,a.id INTO STRICT w,u FROM conversation c JOIN chat_user a ON a.id=c.owner_id WHERE c.id=NEW.conversation_id;
            target:=NEW.id; trace:=target; event_name:='chat.'||NEW.status;
            IF NEW.status='queued' THEN result:='pending';
            ELSIF NEW.status<>'cancelled' THEN src:='agent'; END IF;
            IF NEW.status='failed' THEN result:='failed'; END IF;
            info:=jsonb_build_object('provider',NEW.provider,'tokens',NEW.tokens);
        END IF;
        INSERT INTO audit_event(workspace_id,actor_id,origin,action,outcome,resource,trace_id,details)
        VALUES(w,u,src,event_name,result,target,trace,jsonb_strip_nulls(info));
        RETURN NEW;
    END $$""")
    for table, events in HOOKS.items():
        op.execute(
            f"CREATE TRIGGER audit_{table} AFTER {events} ON {table} FOR EACH ROW EXECUTE FUNCTION capture_audit()"
        )


def downgrade() -> None:
    for table in HOOKS:
        op.execute(f"DROP TRIGGER audit_{table} ON {table}")
    op.execute("DROP FUNCTION capture_audit()")
    op.drop_table("audit_event")
    op.execute("DROP FUNCTION protect_audit()")
