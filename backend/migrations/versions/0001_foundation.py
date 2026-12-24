"""Workspace, roles and a single worker heartbeat."""

from alembic import op

revision = "0001"
down_revision = None


def upgrade() -> None:
    op.execute("CREATE TABLE workspace (id text PRIMARY KEY, name text NOT NULL)")
    op.execute("""CREATE TABLE workspace_role (
        workspace_id text NOT NULL REFERENCES workspace(id),
        code text NOT NULL,
        label text NOT NULL,
        PRIMARY KEY (workspace_id, code)
    )""")
    op.execute("""CREATE TABLE worker_heartbeat (
        name text PRIMARY KEY,
        seen_at timestamptz NOT NULL DEFAULT now()
    )""")


def downgrade() -> None:
    op.drop_table("worker_heartbeat")
    op.drop_table("workspace_role")
    op.drop_table("workspace")
