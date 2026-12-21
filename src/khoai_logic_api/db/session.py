"""Lazy PostgreSQL engine and request-scoped sessions."""

from collections.abc import Iterator
from functools import lru_cache

from fastapi import HTTPException
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from khoai_logic_api.config import get_settings


@lru_cache
def get_engine() -> Engine:
    """Use psycopg3 for Supabase PostgreSQL without logging credentials."""

    database_url = get_settings().database_url
    if not database_url:
        raise RuntimeError("Database is not configured")
    url = make_url(database_url).set(drivername="postgresql+psycopg")
    return create_engine(url, pool_pre_ping=True, hide_parameters=True)


def new_session() -> Session:
    """Open a session for a request or a background job."""

    return sessionmaker(bind=get_engine(), expire_on_commit=False)()


def get_session() -> Iterator[Session]:
    """Return a clean 503 when the database setting is missing."""

    try:
        session = new_session()
    except (RuntimeError, ValueError, SQLAlchemyError) as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc
    try:
        yield session
    finally:
        session.close()
