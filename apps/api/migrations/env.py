import logging

from alembic import context
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool

from app.config import settings
from app.db import (
    Base,
    create_database_engine,
    create_sqlite_fallback_engine,
    should_use_sqlite_fallback,
)
from app import models as _models

logger = logging.getLogger("alembic.runtime.migration")
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=settings.database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = create_database_engine(settings.database_url, poolclass=NullPool)
    try:
        try:
            connection = connectable.connect()
        except OperationalError as exc:
            connectable.dispose()
            if not should_use_sqlite_fallback(exc):
                raise
            connectable = create_sqlite_fallback_engine(poolclass=NullPool)
            logger.warning(
                "Primary PostgreSQL connection failed (%s); migrating the opted-in SQLite fallback",
                type(exc).__name__,
            )
            connection = connectable.connect()

        context.config.print_stdout(
            f"Running migrations on {connection.dialect.name} database"
        )
        with connection:
            context.configure(connection=connection, target_metadata=target_metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
