"""Desired state: the bind addresses this node holds, read from one key of the `desired` ConfigMap
(key = node name, value = comma-separated IPv4 addresses) written by the platform. The agent
answers under the same key of the `applied` ConfigMap with `<boot id>=<addresses>`."""

import ipaddress

MAX_ADDRESSES = 64


class DesiredError(ValueError):
    pass


def parse(value: str | None) -> frozenset[ipaddress.IPv4Address]:
    """An absent key is no address; anything that is not a list of unicast IPv4 hosts is refused
    as a whole, so a damaged value never withdraws or adds part of a node's addresses."""
    if value is None or not value.strip():
        return frozenset()
    parts = [p.strip() for p in value.split(",") if p.strip()]
    if len(parts) > MAX_ADDRESSES:
        raise DesiredError(f"more than {MAX_ADDRESSES} addresses")
    out: set[ipaddress.IPv4Address] = set()
    for part in parts:
        try:
            address = ipaddress.IPv4Address(part)
        except ValueError as exc:
            raise DesiredError(f"not an IPv4 address: {part!r}") from exc
        if (
            address.is_unspecified
            or address.is_loopback
            or address.is_multicast
            or address.is_link_local
            or address.is_reserved
        ):
            raise DesiredError(f"not a unicast host address: {address}")
        out.add(address)
    return frozenset(out)


def render(addresses: frozenset[ipaddress.IPv4Address]) -> str:
    """Sorted, comma-separated; empty for none."""
    return ",".join(str(a) for a in sorted(addresses))


def report(boot_id: str, addresses: frozenset[ipaddress.IPv4Address]) -> str:
    """Value of the node's key in `applied`. The boot id dates the claim: addresses do not survive
    a reboot, so a value from an earlier boot says nothing about the node now."""
    return f"{boot_id}={render(addresses)}"
