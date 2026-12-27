from collections.abc import Generator
import logging
from threading import RLock
from typing import Any

from psycopg import Error as PsycopgError
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings

logger = logging.getLogger(__name__)


def database_engine_options(database_url: str) -> dict[str, Any]:
    options: dict[str, Any] = {"pool_pre_ping": True}
    if make_url(database_url).get_backend_name() == "postgresql":
        options["connect_args"] = {
            "connect_timeout": 10,
            "prepare_threshold": None,
        }
    return options


def create_database_engine(
    database_url: str,
    *,
    poolclass: type | None = None,
) -> Engine:
    options = database_engine_options(database_url)
    if poolclass is not None:
        options["poolclass"] = poolclass
    return create_engine(database_url, **options)


def sqlite_fallback_enabled() -> bool:
    return settings.allow_sqlite_fallback and settings.app_env.strip().casefold() not in {
        "prod",
        "production",
    }


def should_use_sqlite_fallback(error: Exception) -> bool:
    if not sqlite_fallback_enabled() or not isinstance(error, OperationalError):
        return False
    original = error.orig
    return (
        getattr(original, "sqlstate", None) is None
        and getattr(original, "pgcode", None) is None
    )


def create_sqlite_fallback_engine(*, poolclass: type | None = None) -> Engine:
    if not sqlite_fallback_enabled():
        raise RuntimeError("SQLite fallback is disabled")
    if make_url(settings.backup_database_url).get_backend_name() != "sqlite":
        raise ValueError("BACKUP_DATABASE_URL must use SQLite")
    return create_database_engine(settings.backup_database_url, poolclass=poolclass)


engine = create_database_engine(settings.database_url)
_primary_engine = engine
_active_engine = engine
_active_dialect = engine.dialect.name
_using_sqlite_fallback = False
_database_reachable = False
_database_lock = RLock()


class Base(DeclarativeBase):
    pass


class DatabaseSession(Session):
    def rollback(self) -> None:
        try:
            super().rollback()
        except (DBAPIError, PsycopgError) as exc:
            logger.warning(
                "Database rollback failed; invalidating session connection (%s)",
                type(exc).__name__,
            )
            self.invalidate()
            raise

    def close(self) -> None:
        try:
            super().close()
        except (DBAPIError, PsycopgError) as exc:
            logger.warning(
                "Database close/rollback failed; invalidating session connection (%s)",
                type(exc).__name__,
            )
            self.invalidate()


def ensure_database_connection() -> bool:
    global _active_engine, _active_dialect, _using_sqlite_fallback, _database_reachable

    with _database_lock:
        try:
            with _active_engine.connect():
                pass
        except OperationalError as exc:
            _database_reachable = False
            if _active_engine is not _primary_engine or not should_use_sqlite_fallback(exc):
                logger.error(
                    "Database connection failed for %s (%s)",
                    _active_dialect,
                    type(exc).__name__,
                )
                return False

            backup_engine = create_sqlite_fallback_engine()
            try:
                with backup_engine.connect():
                    pass
            except OperationalError as backup_error:
                backup_engine.dispose()
                logger.error(
                    "SQLite fallback connection failed (%s)",
                    type(backup_error).__name__,
                )
                return False

            _active_engine = backup_engine
            _active_dialect = backup_engine.dialect.name
            _using_sqlite_fallback = True
            _database_reachable = True
            SessionLocal.configure(bind=backup_engine)
            logger.warning(
                "Primary PostgreSQL connection failed (%s); using opted-in SQLite fallback",
                type(exc).__name__,
            )
            return True

        _database_reachable = True
        return True


class DatabaseSessionFactory(sessionmaker[Session]):
    def __call__(self, **local_kw: Any) -> Session:
        ensure_database_connection()
        return super().__call__(**local_kw)


SessionLocal = DatabaseSessionFactory(
    bind=engine,
    autoflush=False,
    autocommit=False,
    class_=DatabaseSession,
)


def database_status() -> dict[str, str | bool]:
    reachable = ensure_database_connection()
    return {"db_dialect": _active_dialect, "db_reachable": reachable}


def get_db() -> Generator[Session, None, None]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
