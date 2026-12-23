import logging

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError, TimeoutError as SATimeoutError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import QueuePool

from app.core.config import settings

log = logging.getLogger(__name__)

_URL = settings.DATABASE_URL or ""
# Supabase Session pooler (port 5432) caps concurrent clients (~15 on free/pro).
# A small QueuePool keeps a few warm connections without exhausting that limit.
engine = create_engine(
    _URL,
    pool_pre_ping=True,
    poolclass=QueuePool,
    pool_recycle=180,
    pool_size=max(1, settings.DB_POOL_SIZE),
    max_overflow=max(0, settings.DB_MAX_OVERFLOW),
    pool_timeout=30,
    connect_args={
        "connect_timeout": 10,
        "options": f"-c statement_timeout={max(1000, settings.DB_STATEMENT_TIMEOUT_MS)}",
        "keepalives": 1,
        "keepalives_idle": 30,
        "keepalives_interval": 10,
        "keepalives_count": 3,
    },
)
class _AppSession(Session):
    """Invalidate short-lived aggregate caches after every committed write."""

    def commit(self) -> None:
        super().commit()
        try:
            from app.services.ttl_cache import invalidate_all
            invalidate_all()
        except Exception:
            pass


SessionLocal = sessionmaker(bind=engine, class_=_AppSession, autoflush=False, autocommit=False)


def _db_down(exc: BaseException) -> HTTPException:
    return HTTPException(
        503,
        "Database connection failed. Check network and DATABASE_URL "
        "(prefer the Supabase pooler host if direct db.*.supabase.co fails).",
    )


# Only connection-class failures mean "database down". Programming/data
# errors (e.g. a missing table before its migration runs) are DBAPIError
# subclasses too — converting those to 503 hid the real cause. Let them
# propagate to the global handler (logged traceback + 500) instead.
_CONNECTION_ERRORS = (OperationalError, InterfaceError, SATimeoutError)


def _log_db_error(exc: BaseException) -> None:
    orig = getattr(exc, "orig", None) or exc
    message = " ".join(str(orig).split())[:300]
    log.warning("Database error (%s): %s", type(exc).__name__, message)


def get_db():
    try:
        db = SessionLocal()
    except _CONNECTION_ERRORS as exc:
        _log_db_error(exc)
        raise _db_down(exc) from exc
    try:
        yield db
    except DBAPIError as exc:
        try:
            db.rollback()
        except Exception:
            pass
        _log_db_error(exc)
        if isinstance(exc, _CONNECTION_ERRORS):
            raise _db_down(exc) from exc
        raise
    finally:
        try:
            db.close()
        except Exception:
            pass
