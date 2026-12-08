"""Database engine and session helpers (SQLAlchemy 2.0, SQLite or Postgres)."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings


class Base(DeclarativeBase):
    pass


_engine = None
_SessionLocal: sessionmaker[Session] | None = None


def init_engine(url: str | None = None):
    global _engine, _SessionLocal
    url = url or get_settings().database_url
    kwargs: dict = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    _engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):

        @event.listens_for(_engine, "connect")
        def _fk_on(dbapi_conn, _):  # enforce foreign keys + better concurrency on SQLite
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.close()

    _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def engine():
    if _engine is None:
        init_engine()
    return _engine


# Columns added after v0.1.0. create_all() makes new tables but never alters existing ones, so
# deployments created earlier get these added in place on startup. Each entry is idempotent.
# (Proper Alembic migrations are on the roadmap; this keeps upgrades zero-touch until then.)
COLUMN_UPGRADES: list[tuple[str, str, str]] = [
    ("users", "auth_source", "VARCHAR(16) DEFAULT 'sso'"),
    ("users", "password_hash", "TEXT"),
    ("users", "must_change_password", "BOOLEAN DEFAULT FALSE"),
    ("users", "failed_logins", "INTEGER DEFAULT 0"),
    ("users", "locked_until", "TIMESTAMP"),
    ("users", "created_by", "VARCHAR(320)"),
]


def upgrade_schema() -> list[str]:
    from sqlalchemy import inspect, text

    eng = engine()
    added: list[str] = []
    insp = inspect(eng)
    tables = set(insp.get_table_names())
    for table, column, ddl in COLUMN_UPGRADES:
        if table not in tables:
            continue
        if column in {c["name"] for c in insp.get_columns(table)}:
            continue
        if column == "locked_until" and eng.dialect.name == "postgresql":
            ddl = "TIMESTAMP WITH TIME ZONE"
        with eng.begin() as conn:
            conn.execute(text(f'ALTER TABLE {table} ADD COLUMN {column} {ddl}'))
        added.append(f"{table}.{column}")
    return added


def create_all() -> list[str]:
    from . import models  # noqa: F401  (register tables)

    Base.metadata.create_all(engine())
    return upgrade_schema()


@contextmanager
def session_scope() -> Iterator[Session]:
    if _SessionLocal is None:
        init_engine()
    s = _SessionLocal()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def get_db() -> Iterator[Session]:
    """FastAPI dependency."""
    with session_scope() as s:
        yield s
