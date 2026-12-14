from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from backend.app.config import settings


class Base(DeclarativeBase):
    """Declarative base for all SQLAlchemy ORM models."""


is_sqlite = settings.DATABASE_URL.startswith("sqlite")

engine_kwargs: dict[str, Any] = {
    "pool_pre_ping": True,
    "future": True,
}

if is_sqlite:
    engine_kwargs["connect_args"] = {
        "check_same_thread": False,
        "timeout": 30,
    }
else:
    engine_kwargs["pool_size"] = 10
    engine_kwargs["max_overflow"] = 20

engine = create_engine(settings.DATABASE_URL, **engine_kwargs)

if is_sqlite:
    @event.listens_for(engine, "connect")
    def _set_sqlite_wal_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA synchronous=NORMAL;")
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.execute("PRAGMA busy_timeout=30000;")
        cursor.close()


SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
    class_=Session,
)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a scoped database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def db_session_scope() -> Generator[Session, None, None]:
    """Context manager for background APScheduler & Playwright tasks."""
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _run_lightweight_migrations() -> None:
    """Safely add new columns to existing SQLite/Postgres databases without losing data."""
    inspector = inspect(engine)
    if "buyer_inquiries" in inspector.get_table_names():
        existing_cols = {col["name"] for col in inspector.get_columns("buyer_inquiries")}
        with engine.begin() as conn:
            if "last_replied_message_hash" not in existing_cols:
                conn.execute(text("ALTER TABLE buyer_inquiries ADD COLUMN last_replied_message_hash VARCHAR(64)"))
            if "last_replied_at" not in existing_cols:
                conn.execute(text("ALTER TABLE buyer_inquiries ADD COLUMN last_replied_at DATETIME"))


def init_db() -> None:
    """Import all ORM models and create tables + seed default runtime settings."""
    from backend.app.models import account, inquiry, listing, product, task_log  # noqa: F401
    from backend.app.models.task_log import SystemSetting

    Base.metadata.create_all(bind=engine)
    _run_lightweight_migrations()

    defaults = {
        "agent_mode": settings.AGENT_MODE,
        "primary_llm_provider": settings.PRIMARY_LLM_PROVIDER,
        "fallback_llm_provider": settings.FALLBACK_LLM_PROVIDER,
        "auto_responder_enabled": "true" if settings.AUTO_RESPONDER_ENABLED else "false",
        "low_views_threshold": str(settings.LOW_VIEWS_RENEW_THRESHOLD),
        "renew_after_days": str(settings.RENEW_AFTER_DAYS),
    }

    with db_session_scope() as db:
        for key, val in defaults.items():
            existing = db.query(SystemSetting).filter(SystemSetting.key == key).first()
            if not existing:
                db.add(SystemSetting(key=key, value=val))
