"""Immutable monthly versions and owner-scoped change proposals."""

from alembic import op

revision = "0004"
down_revision = "0003"


def upgrade() -> None:
    op.execute("""CREATE TABLE input_draft (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        turn_id uuid UNIQUE NOT NULL REFERENCES chat_turn ON DELETE CASCADE,
        workspace_id text NOT NULL REFERENCES workspace ON DELETE CASCADE,
        month date NOT NULL, base_version integer NOT NULL,
        changes jsonb NOT NULL CHECK(jsonb_array_length(changes) BETWEEN 1 AND 8),
        status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','applied','cancelled','conflict','expired')),
        created_at timestamptz NOT NULL DEFAULT now(),
        expires_at timestamptz NOT NULL DEFAULT now()+interval '24 hours',
        decided_at timestamptz, applied_version integer
    )""")
    op.execute("""CREATE TABLE input_version (
        workspace_id text NOT NULL REFERENCES workspace ON DELETE CASCADE,
        month date NOT NULL, version integer NOT NULL,
        source text NOT NULL, draft_id uuid UNIQUE, actor_id uuid,
        snapshot jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY(workspace_id, month, version)
    )""")


def downgrade() -> None:
    op.drop_table("input_version")
    op.drop_table("input_draft")
