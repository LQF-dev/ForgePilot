from alembic import context

from app.db import engine, verify_target


def migrate(connection):
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()


if "isolated_connection" in context.config.attributes:
    from app.recovery import verify_isolated

    isolated = context.config.attributes["isolated_connection"]
    verify_isolated(isolated, context.config.attributes["isolated_path"], "forgepilot")
    migrate(isolated)
else:
    with engine.begin() as connection:
        verify_target(connection)
        migrate(connection)
