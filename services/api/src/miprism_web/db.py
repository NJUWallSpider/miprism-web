import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, Engine, create_engine, text

from miprism_web.settings import Settings


def connect(settings: Settings) -> Engine:
    return create_engine(
        settings.database_url,
        pool_pre_ping=True,
        pool_size=12,
        max_overflow=12,
        pool_timeout=10,
        connect_args={"options": "-c statement_timeout=25000 -c timezone=UTC -c jit=off"},
    )


def query(db: Connection, statement: str, **values: Any):
    return db.execute(text(statement), values)


def one(db: Connection, statement: str, **values: Any):
    return query(db, statement, **values).mappings().one_or_none()


def many(db: Connection, statement: str, **values: Any):
    return query(db, statement, **values).mappings().all()


def json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def wire_time(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
