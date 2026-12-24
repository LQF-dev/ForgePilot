"""Monthly production inputs for each personal workspace."""

from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade() -> None:
    op.execute("ALTER TABLE workspace ADD COLUMN inputs_seeded boolean NOT NULL DEFAULT false")
    common = """
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        workspace_id text NOT NULL REFERENCES workspace(id) ON DELETE CASCADE,
        month date NOT NULL CHECK (extract(day FROM month)=1),
        revision integer NOT NULL DEFAULT 1 CHECK (revision>0),
        updated_at timestamptz NOT NULL DEFAULT now(),
    """
    code = "text NOT NULL CHECK (code ~ '^[A-Z0-9][A-Z0-9_-]{0,31}$')"
    op.execute(f"""CREATE TABLE production_demand ({common}
        code {code}, quantity integer NOT NULL CHECK (quantity>=0),
        UNIQUE(workspace_id,month,code))""")
    op.execute(f"""CREATE TABLE production_capacity ({common}
        code {code}, daily_capacity integer NOT NULL CHECK (daily_capacity>=0),
        products text[] NOT NULL CHECK (cardinality(products) BETWEEN 1 AND 100),
        UNIQUE(workspace_id,month,code))""")
    op.execute(f"""CREATE TABLE working_calendar ({common}
        work_date date NOT NULL CHECK (work_date>=month AND work_date<month+interval '1 month'),
        is_working boolean NOT NULL, UNIQUE(workspace_id,month,work_date))""")
    op.execute(f"""CREATE TABLE product_priority ({common}
        code {code}, priority text NOT NULL CHECK(priority IN ('high','medium','low')),
        UNIQUE(workspace_id,month,code))""")


def downgrade() -> None:
    for table in (
        "product_priority",
        "working_calendar",
        "production_capacity",
        "production_demand",
    ):
        op.drop_table(table)
    op.drop_column("workspace", "inputs_seeded")
