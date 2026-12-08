from typing import Annotated, Optional
import logging
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from config import settings

connect_args = {"check_same_thread": False} if settings.MONOLITH_DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(settings.MONOLITH_DATABASE_URL, connect_args=connect_args)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
logger = logging.getLogger(__name__)

if engine.dialect.name == "sqlite":
    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys = ON")


class Base(DeclarativeBase):
    pass


def get_db(request: Request):
    db = SessionLocal()
    try:
        # Serialize SQLite read-modify-write operations across worker processes.
        path = request.url.path.rstrip("/")
        writes = (
            request.method not in {"GET", "HEAD", "OPTIONS"} and not path.endswith("/login")
        ) or path.endswith("/vnpay/ipn")
        if writes and engine.dialect.name == "sqlite":
            try:
                db.connection().exec_driver_sql("BEGIN IMMEDIATE")
            except OperationalError:
                logger.exception("Could not start SQLite write transaction")
                raise HTTPException(status_code=503, detail="Database is temporarily unavailable")
        yield db
    finally:
        db.close()


db_dependency = Annotated[Session, Depends(get_db)]


def commit_or_raise(db: Session, conflict_detail: Optional[str] = None) -> None:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=conflict_detail or "Duplicate resource conflict",
        )
    except SQLAlchemyError:
        db.rollback()
        logger.exception("Database commit failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Database operation failed",
        )
