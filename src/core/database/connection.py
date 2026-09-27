from __future__ import annotations

from contextlib import contextmanager
from typing import Generator, Optional

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker, DeclarativeBase
from sqlalchemy.pool import StaticPool

from src.app.config import settings


class Base(DeclarativeBase):
    pass


_db_url = settings.database.get_url()
_is_sqlite = "sqlite" in _db_url

engine = create_engine(
    _db_url,
    echo=settings.database.echo,
    pool_pre_ping=settings.database.pool_pre_ping,
    connect_args={"check_same_thread": False} if _is_sqlite else {},
    poolclass=StaticPool if _is_sqlite else None,
)


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_conn, connection_record):
    if _is_sqlite:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()


SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)


_web_session: Session | None = None


def get_web_session() -> Session:
    global _web_session
    if _web_session is None or not _web_session.is_active:
        _web_session = SessionLocal()
    return _web_session


def close_web_session() -> None:
    global _web_session
    if _web_session is not None:
        _web_session.close()
        _web_session = None


def get_session() -> Generator[Session, None, None]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@contextmanager
def session_scope() -> Generator[Session, None, None]:
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def init_database() -> None:
    import src.core.models  # noqa: F401
    import src.core.models.hr_models  # noqa: F401
    import src.core.models.marketing_models  # noqa: F401
    import src.core.models.maintenance_models  # noqa: F401
    import src.core.models.approvals_models  # noqa: F401
    Base.metadata.create_all(bind=engine)
    _ensure_columns()


def _ensure_columns() -> None:
    """إضافة أي أعمدة ناقصة في الجداول الموجودة (آمن للتكرار)."""
    from sqlalchemy import inspect
    try:
        inspector = inspect(engine)
        for table in Base.metadata.sorted_tables:
            if not inspector.has_table(table.name):
                continue
            existing = {c["name"] for c in inspector.get_columns(table.name)}
            for col in table.columns:
                if col.name in existing:
                    continue
                col_type = col.type.compile(engine.dialect)
                with engine.begin() as conn:
                    conn.execute(
                        text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {col_type}')
                    )
    except Exception:
        pass


def reset_database() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
