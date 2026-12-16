"""R9 fabric allocations: one VLAN + /24 per account, one address per instance."""

from datetime import datetime

from sqlalchemy import String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class FabricAccount(Base):
    """An account's slot on the fabric: its VLAN and the /24 that belongs to it (both unique,
    fixed for the account's lifetime; the /24 index in fabric_subnet_pool is vlan -
    fabric_vlan_min)."""

    __tablename__ = "fabric_accounts"

    user_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    vlan: Mapped[int] = mapped_column(unique=True)
    subnet: Mapped[str] = mapped_column(String(18), unique=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class FabricAddress(Base):
    """An instance's address in its account's /24, kept across stop / start; the row of a released
    instance is reclaimed by the account's next allocation."""

    __tablename__ = "fabric_addresses"
    __table_args__ = (UniqueConstraint("user_id", "address"),)

    instance_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    user_id: Mapped[int] = mapped_column(index=True)
    address: Mapped[str] = mapped_column(String(15))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
