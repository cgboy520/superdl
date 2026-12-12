"""Public IP pool and bindings. A pool row pairs the public address with the bind address the
cluster holds for it. A binding gives one address to one instance; released bindings stay as the
record of who held an address when."""

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base

IP_AVAILABLE = "available"
IP_DISABLED = "disabled"
BINDING_ACTIVE = "active"
BINDING_RELEASING = "releasing"
BINDING_RELEASED = "released"
REASON_USER = "user"
REASON_ADMIN = "admin"
REASON_INSTANCE = "instance_released"
REASON_UNPAID = "unpaid"


class PublicIp(Base):
    """disabled: kept for its bound instance, offered to nobody else."""

    __tablename__ = "public_ips"
    __table_args__ = (CheckConstraint("status IN ('available', 'disabled')", name="status"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    address: Mapped[str] = mapped_column(String(15), unique=True)
    bind_address: Mapped[str] = mapped_column(String(15), unique=True)
    status: Mapped[str] = mapped_column(String(16), default=IP_AVAILABLE)
    note: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class PublicIpBinding(Base):
    """At most one unreleased binding per address and per instance. address / bind_address are
    copies that outlive the pool row. applied_node is the node the address is in effect on,
    null while it is on none; paid_through is the end of the prepaid period."""

    __tablename__ = "public_ip_bindings"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'releasing', 'released')", name="status"),
        UniqueConstraint("user_id", "idempotency_key"),
        Index(
            "uq_public_ip_bindings_live_public_ip",
            "public_ip_id",
            unique=True,
            postgresql_where=text("status <> 'released'"),
        ),
        Index(
            "uq_public_ip_bindings_live_instance",
            "instance_id",
            unique=True,
            postgresql_where=text("status <> 'released'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[str] = mapped_column(String(32), unique=True)
    public_ip_id: Mapped[int | None] = mapped_column(
        ForeignKey("public_ips.id", ondelete="SET NULL")
    )
    address: Mapped[str] = mapped_column(String(15), index=True)
    bind_address: Mapped[str] = mapped_column(String(15))
    instance_id: Mapped[int] = mapped_column(index=True)
    user_id: Mapped[int] = mapped_column(index=True)
    ports: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16), default=BINDING_ACTIVE, index=True)
    generation: Mapped[int] = mapped_column(default=1, server_default="1")
    applied_generation: Mapped[int] = mapped_column(default=0, server_default="0")
    applied_node: Mapped[str | None] = mapped_column(String(253))
    paid_through: Mapped[datetime]
    warned_for: Mapped[datetime | None]
    release_reason: Mapped[str | None] = mapped_column(String(24))
    idempotency_key: Mapped[str | None] = mapped_column(String(64))
    request_fingerprint: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    released_at: Mapped[datetime | None]
