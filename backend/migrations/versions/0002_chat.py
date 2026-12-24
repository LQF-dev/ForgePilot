"""Private workspaces, sessions and resumable chat turns."""

from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.execute("""CREATE TABLE chat_user (
      id uuid PRIMARY KEY, username text UNIQUE NOT NULL, password_hash text NOT NULL,
      workspace_id text UNIQUE NOT NULL REFERENCES workspace(id))""")
    op.execute("""CREATE TABLE chat_session (
      digest text PRIMARY KEY, user_id uuid NOT NULL REFERENCES chat_user ON DELETE CASCADE,
      expires_at timestamptz NOT NULL DEFAULT now()+interval '7 days')""")
    op.execute("""CREATE TABLE conversation (
      id uuid PRIMARY KEY, owner_id uuid NOT NULL REFERENCES chat_user ON DELETE CASCADE,
      title text NOT NULL, updated_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("CREATE INDEX conversation_list ON conversation(owner_id,updated_at DESC)")
    op.execute("""CREATE TABLE chat_turn (
      id uuid PRIMARY KEY, conversation_id uuid NOT NULL REFERENCES conversation ON DELETE CASCADE,
      request_key uuid NOT NULL, provider text NOT NULL, model text NOT NULL,
      question text NOT NULL, answer text NOT NULL DEFAULT '',
      status text NOT NULL CHECK(status IN ('queued','streaming','completed','failed','cancelled')),
      created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
      seq int NOT NULL DEFAULT 0, error text, first_ms int, tokens int,
      feedback smallint CHECK(feedback IN (1,-1)), UNIQUE(conversation_id,request_key))""")
    op.execute("""CREATE UNIQUE INDEX one_active ON chat_turn(conversation_id)
      WHERE status IN ('queued','streaming')""")
    op.execute("CREATE INDEX turn_history ON chat_turn(conversation_id,created_at)")
    op.execute("""CREATE TABLE turn_event (
      turn_id uuid NOT NULL REFERENCES chat_turn ON DELETE CASCADE,
      seq int NOT NULL, kind text NOT NULL, payload jsonb NOT NULL, PRIMARY KEY(turn_id,seq))""")


def downgrade() -> None:
    for table in ["turn_event", "chat_turn", "conversation", "chat_session", "chat_user"]:
        op.drop_table(table)
