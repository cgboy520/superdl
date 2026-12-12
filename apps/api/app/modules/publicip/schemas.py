from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.core.money import MoneyOut

MAX_PORTS = 32

BindingState = Literal["applying", "in_effect", "standby", "releasing", "released"]
BindingStatus = Literal["active", "releasing", "released"]
IpStatus = Literal["available", "disabled"]


class PublicIpPort(BaseModel):
    protocol: Literal["TCP", "UDP"] = "TCP"
    port: int = Field(ge=1, le=65535)


def _distinct(ports: list[PublicIpPort]) -> list[PublicIpPort]:
    if len({(p.protocol, p.port) for p in ports}) != len(ports):
        raise ValueError("ports must be distinct")
    return ports


class PublicIpPortsIn(BaseModel):
    """Ports the address accepts connections on; everything else is closed. Default: SSH."""

    ports: list[PublicIpPort] = Field(
        default_factory=lambda: [PublicIpPort(port=22)], min_length=1, max_length=MAX_PORTS
    )

    _ports_distinct = field_validator("ports")(_distinct)


class PublicIpOut(BaseModel):
    """A public IP bound to an instance. state: `applying` until the address is in effect on the
    running instance's node, `in_effect` from then on, `standby` while the instance is not running
    (the address stays reserved), `releasing` after unbinding, `released` once it is back in the
    pool."""

    uuid: str
    address: str
    instance_uuid: str
    instance_name: str
    ports: list[PublicIpPort]
    state: BindingState
    paid_through: datetime = Field(
        description="End of the paid period; the next month is charged then"
    )
    created_at: datetime


class PublicIpConfigOut(BaseModel):
    """What the console needs to offer public IPs: whether the deployment has a pool, how many
    addresses are free, the monthly price (charged at binding and at every renewal, no refund on
    unbinding) and the limits."""

    enabled: bool
    available: int
    price_month: MoneyOut
    max_per_user: int
    max_ports: int = MAX_PORTS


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
    """One binding, live or past: who held the address when, on which node it is in effect."""

    uuid: str
    address: str
    bind_address: str
    user_id: int
    instance_uuid: str
    instance_name: str
    ports: list[PublicIpPort]
    status: BindingStatus
    state: BindingState
    applied_node: str | None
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
