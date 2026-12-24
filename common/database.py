from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import URL, Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from common.config import DatabaseConfig

# Keep the same lock as the original script during a rolling deployment.
LOCK_KEY = {"project": 73421, "job": 1}


def database_url(config: DatabaseConfig) -> URL:
    url = make_url(config.database_url.get_secret_value())
    if url.get_backend_name() != "postgresql":
        raise ValueError("Expected a PostgreSQL URL")
    return url.set(drivername="postgresql+psycopg")


def build_engine(config: DatabaseConfig) -> Engine:
    return create_engine(
        database_url(config),
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"connect_timeout": 15},
    )


def session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


@contextmanager
def ingestion_lock(engine: Engine) -> Iterator[bool]:
    """Hold one physical connection outside the short application transactions."""
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        acquired = conn.scalar(text("SELECT pg_try_advisory_lock(:project, :job)"), LOCK_KEY)
        try:
            yield bool(acquired)
        finally:
            if acquired:
                try:
                    released = conn.scalar(
                        text("SELECT pg_advisory_unlock(:project, :job)"), LOCK_KEY
                    )
                    if not released:
                        raise RuntimeError("Lost ingestion lock")
                except Exception:
                    # Do not return a possibly locked PostgreSQL session to the pool.
                    conn.invalidate()
                    raise
