from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.config import Settings
from app import db
from app.db import database_engine_options


@pytest.mark.parametrize(
    ("database_url", "expected_scheme"),
    [
        ("postgres://db.example.test/app?sslmode=require", "postgresql+psycopg"),
        ("postgresql://db.example.test/app?sslmode=require", "postgresql+psycopg"),
        ("postgresql+psycopg://db.example.test/app?sslmode=require", "postgresql+psycopg"),
    ],
)
def test_normalize_postgres_driver_preserves_query(database_url, expected_scheme):
    normalized = Settings(_env_file=None, database_url=database_url).database_url
    parsed = make_url(normalized)

    assert parsed.drivername == expected_scheme
    assert parsed.query["sslmode"] == "require"


def test_database_engine_options_use_timeout_only_for_postgres():
    postgres_options = database_engine_options(
        "postgresql+psycopg://db.example.test/app?sslmode=require"
    )
    sqlite_options = database_engine_options("sqlite:///./twiggy_dev.db")

    assert postgres_options == {
        "pool_pre_ping": True,
        "connect_args": {
            "connect_timeout": 10,
            "prepare_threshold": None,
        },
    }
    assert sqlite_options == {"pool_pre_ping": True}


def test_postgres_engine_supports_nullpool_migrations():
    engine = db.create_database_engine(
        "postgresql+psycopg://db.example.test/app?sslmode=require",
        poolclass=NullPool,
    )
    try:
        assert isinstance(engine.pool, NullPool)
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("operation", "raises"),
    [("rollback", True), ("close", False)],
)
def test_database_session_invalidates_connection_on_cleanup_error(
    monkeypatch, operation, raises
):
    class FailingDatabaseSession(db.DatabaseSession):
        invalidated = False

        def invalidate(self):
            self.invalidated = True

    def fail_cleanup(_session, *args, **kwargs):
        raise db.DBAPIError.instance(
            "ROLLBACK",
            {},
            RuntimeError("simulated pooled connection failure"),
            Exception,
        )

    monkeypatch.setattr(Session, operation, fail_cleanup)
    session = FailingDatabaseSession()

    if raises:
        with pytest.raises(db.DBAPIError):
            session.rollback()
    else:
        session.close()

    assert session.invalidated


def test_fallback_requires_explicit_opt_in_and_never_runs_in_production(monkeypatch):
    network_error = OperationalError("connect", {}, OSError(10054, "connection reset"))
    monkeypatch.setattr(db.settings, "allow_sqlite_fallback", False)
    monkeypatch.setattr(db.settings, "app_env", "development")
    assert not db.should_use_sqlite_fallback(network_error)

    monkeypatch.setattr(db.settings, "allow_sqlite_fallback", True)
    assert db.should_use_sqlite_fallback(network_error)

    monkeypatch.setattr(db.settings, "app_env", "production")
    assert not db.should_use_sqlite_fallback(network_error)


def test_fallback_does_not_mask_postgres_authentication_errors(monkeypatch):
    authentication_error = OperationalError(
        "connect",
        {},
        SimpleNamespace(sqlstate="28P01", pgcode="28P01"),
    )
    monkeypatch.setattr(db.settings, "allow_sqlite_fallback", True)
    monkeypatch.setattr(db.settings, "app_env", "development")

    assert not db.should_use_sqlite_fallback(authentication_error)


def test_session_factory_switches_to_explicit_sqlite_fallback(monkeypatch):
    class FailedPostgresEngine:
        dialect = SimpleNamespace(name="postgresql")

        def connect(self):
            raise OperationalError("connect", {}, OSError(10054, "connection reset"))

    original_engine = db._active_engine
    original_dialect = db._active_dialect
    original_fallback_state = db._using_sqlite_fallback
    original_reachable = db._database_reachable
    failed_engine = FailedPostgresEngine()
    monkeypatch.setattr(db, "_primary_engine", failed_engine)
    monkeypatch.setattr(db, "_active_engine", failed_engine)
    monkeypatch.setattr(db, "_active_dialect", "postgresql")
    monkeypatch.setattr(db, "_using_sqlite_fallback", False)
    monkeypatch.setattr(db, "_database_reachable", False)
    monkeypatch.setattr(db.settings, "allow_sqlite_fallback", True)
    monkeypatch.setattr(db.settings, "app_env", "development")
    monkeypatch.setattr(db.settings, "backup_database_url", "sqlite://")

    try:
        assert db.ensure_database_connection()
        assert db._active_dialect == "sqlite"
        assert db.database_status() == {
            "db_dialect": "sqlite",
            "db_reachable": True,
        }
    finally:
        fallback_engine = db._active_engine
        db.SessionLocal.configure(bind=original_engine)
        if fallback_engine is not original_engine:
            fallback_engine.dispose()
        db._active_engine = original_engine
        db._active_dialect = original_dialect
        db._using_sqlite_fallback = original_fallback_state
        db._database_reachable = original_reachable
