"""In-memory node and API doubles; importing this module puts the agent package on sys.path."""

import ipaddress
import pathlib
import sys
from collections.abc import Iterable

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "agent"))

from pubip_agent.kube import KubeError  # noqa: E402
from pubip_agent.net import Addresses, Entries, NetError  # noqa: E402

NODE = "node-a"
NAMESPACE = "superdl-pubip"
UPLINK = "eth0"


def ips(*values: str) -> Addresses:
    return frozenset(ipaddress.IPv4Address(v) for v in values)


class FakeNet:
    """The node's proxy neighbour entries that carry the agent's mark."""

    def __init__(self, held: Addresses = frozenset(), device: str = UPLINK) -> None:
        self.entries: set[tuple[str, ipaddress.IPv4Address]] = {(device, a) for a in held}
        self.device = UPLINK
        self.calls: list[tuple[str, str, ipaddress.IPv4Address]] = []
        self.announced: list[Addresses] = []
        self.fail: str | None = None

    def _maybe_fail(self, name: str) -> None:
        if self.fail == name:
            raise NetError(f"{name} failed")

    def held(self, device: str = UPLINK) -> Addresses:
        return frozenset(a for d, a in self.entries if d == device)

    def uplink(self) -> str:
        self._maybe_fail("uplink")
        return self.device

    def proxied(self) -> Entries:
        return frozenset(self.entries)

    def add(self, device: str, address: ipaddress.IPv4Address) -> None:
        self._maybe_fail("add")
        self.entries.add((device, address))
        self.calls.append(("add", device, address))

    def remove(self, device: str, address: ipaddress.IPv4Address) -> None:
        self.entries.discard((device, address))
        self.calls.append(("remove", device, address))

    def announce(self, device: str, addresses: Iterable[ipaddress.IPv4Address]) -> None:
        self._maybe_fail("announce")
        self.announced.append(frozenset(addresses))


class FakeKube:
    def __init__(self, data: dict[str, str] | None) -> None:
        self.data = data
        self.fail_read = False

    def configmap_data(self, namespace: str, name: str) -> dict[str, str] | None:
        if self.fail_read:
            raise KubeError("GET: HTTP 500")
        return self.data


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now
