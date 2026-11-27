"""Alembic environment. The URL comes from the Config built in nexus.db.migrate."""

from __future__ import annotations

from alembic import context
from sqlalchemy import engine_from_config, pool, text

from nexus.db.models import Base

config = context.config
# Several processes (API, worker, seed) may migrate an empty database at the same time. On PostgreSQL a
# transaction-scoped advisory lock serialises them: the later ones wait, then find the schema at head.
MIGRATION_LOCK_ID = 0x4E585553  # "NXUS"
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        render_as_batch=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}), prefix="sqlalchemy.", poolclass=pool.NullPool
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=connection.dialect.name == "sqlite",
            compare_type=True,
        )
        with context.begin_transaction():
            if connection.dialect.name == "postgresql":
                connection.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": MIGRATION_LOCK_ID})
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
