from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.core.money import MoneyOut

BindingState = Literal["in_effect", "restart_required", "standby", "releasing", "released"]
BindingStatus = Literal["active", "releasing", "released"]
IpStatus = Literal["available", "disabled"]


class PublicIpOut(BaseModel):
    """A public IP bound to an instance; the instance takes it as its own address when it starts.
    state: `in_effect` while the running instance has the address, `restart_required` while it
    runs without it (bound after it started), `standby` while it is not running (the address
    stays reserved), `releasing` after unbinding until the instance stopped or restarted,
    `released` once the address is back in the pool."""

    uuid: str
    address: str
    instance_uuid: str
    instance_name: str
    state: BindingState
    paid_through: datetime = Field(
        description="End of the paid period; the next month is charged then"
    )
    created_at: datetime


class PublicIpConfigOut(BaseModel):
    """What the console needs to offer public IPs: whether the deployment has a pool, how many
    addresses are free, the monthly price (charged at binding and at every renewal, no refund on
    unbinding), the limit per account and the ports that stay closed on every address."""

    enabled: bool
    available: int
    price_month: MoneyOut
    max_per_user: int
    blocked_ports: list[int]


class AdminPublicIpIn(BaseModel):
    """bind_address: the address the cluster holds for the public one (the site maps the two);
    omitted when the public address itself is routed to the nodes."""

    address: str = Field(max_length=15)
    bind_address: str | None = Field(default=None, max_length=15)
    note: str | None = Field(default=None, max_length=200)


class AdminPublicIpPatch(BaseModel):
    """disabled keeps the address with its bound instance and offers it to nobody else; an empty
    note clears it."""

    status: IpStatus | None = None
    note: str | None = Field(default=None, max_length=200)


class AdminPublicIpBindingOut(BaseModel):
    """One binding, live or past: who held the address when; node is the node of the running
    instance that has it."""

    uuid: str
    address: str
    bind_address: str
    user_id: int
    instance_uuid: str
    instance_name: str
    status: BindingStatus
    state: BindingState
    node: str | None
    paid_through: datetime
    release_reason: str | None
    created_at: datetime
    released_at: datetime | None


class AdminPublicIpOut(BaseModel):
    id: int
    address: str
    bind_address: str
    status: IpStatus
    note: str | None
    binding: AdminPublicIpBindingOut | None = Field(description="The unreleased binding, if any")
    created_at: datetime
