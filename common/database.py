from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import URL, Connection, Engine, create_engine, text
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


def session_factory(bind: Engine | Connection) -> sessionmaker[Session]:
    return sessionmaker(bind=bind, expire_on_commit=False)


@contextmanager
def ingestion_lock(engine: Engine) -> Iterator[Connection | None]:
    """Yield the connection that owns the session lock, or None for an overlapping run."""
    with engine.connect() as conn:
        try:
            # The session lock survives commit. Each ORM transaction must start clean.
            with conn.begin():
                acquired = conn.scalar(
                    text("SELECT pg_try_advisory_lock(:project, :job)"), LOCK_KEY
                )
            if not acquired:
                yield None
                return
            yield conn
            if conn.invalidated or not conn.scalar(
                text("SELECT pg_advisory_unlock(:project, :job)"), LOCK_KEY
            ):
                raise RuntimeError("Lost ingestion lock")
        except BaseException:
            # A physical disconnect also releases any lock if acquisition or cleanup failed.
            conn.invalidate()
            raise
