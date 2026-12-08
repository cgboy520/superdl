from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Index, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class HealthCheck(Base):
    """Latest verdict of one check, written by the health sweep. since = when the current state
    began; observed_at = age of the facts the verdict rests on."""

    __tablename__ = "health_checks"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    section: Mapped[str] = mapped_column(String(16))
    journeys: Mapped[list[str]] = mapped_column(JSONB, default=list)
    state: Mapped[str] = mapped_column(String(12))
    causes: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    source: Mapped[str] = mapped_column(String(16))
    target: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    observed_at: Mapped[datetime]
    since: Mapped[datetime]
    evaluated_at: Mapped[datetime]


class HealthTransition(Base):
    """One row per change of a check's state or primary cause; parameter-only changes write
    nothing."""

    __tablename__ = "health_transitions"
    __table_args__ = (
        Index("ix_health_transitions_check_key_at", "check_key", "at"),
        Index("ix_health_transitions_at", "at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    check_key: Mapped[str] = mapped_column(String(64))
    from_state: Mapped[str | None] = mapped_column(String(12))
    to_state: Mapped[str] = mapped_column(String(12))
    cause_code: Mapped[str | None] = mapped_column(String(96))
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    at: Mapped[datetime] = mapped_column(server_default=func.now())
