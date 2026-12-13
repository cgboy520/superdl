"""In-memory node and API doubles; importing this module puts the agent package on sys.path."""

import ipaddress
import pathlib
import sys
from collections.abc import Iterable

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "agent"))

from pubip_agent.kube import KubeError  # noqa: E402
from pubip_agent.net import Addresses, NetError  # noqa: E402

NODE = "node-a"
NAMESPACE = "superdl-pubip"
BOOT = "6f1c2a9e-0b7d-4c55-9a43-2f0d6f6b8e11"


def ips(*values: str) -> Addresses:
    return frozenset(ipaddress.IPv4Address(v) for v in values)


class FakeNet:
    def __init__(self, held: Addresses = frozenset()) -> None:
        self.held: set[ipaddress.IPv4Address] = set(held)
        self.elsewhere: Addresses = frozenset()
        self.guard_set: Addresses | None = None
        self.calls: list[tuple[str, object]] = []
        self.announced: list[Addresses] = []
        self.fail: str | None = None

    def _maybe_fail(self, name: str) -> None:
        if self.fail == name:
            raise NetError(f"{name} failed")

    def ensure_device(self) -> None:
        self._maybe_fail("ensure_device")

    def addresses(self) -> tuple[Addresses, Addresses]:
        return frozenset(self.held), self.elsewhere

    def guard(self, addresses: Addresses) -> None:
        self._maybe_fail("guard")
        self.guard_set = addresses
        self.calls.append(("guard", addresses))

    def guarded(self) -> Addresses | None:
        return self.guard_set

    def add(self, address: ipaddress.IPv4Address) -> None:
        self._maybe_fail("add")
        self.held.add(address)
        self.calls.append(("add", address))

    def remove(self, address: ipaddress.IPv4Address) -> None:
        self.held.discard(address)
        self.calls.append(("remove", address))

    def uplink(self) -> str:
        self._maybe_fail("uplink")
        return "eth0"

    def announce(self, device: str, addresses: Iterable[ipaddress.IPv4Address]) -> None:
        self.announced.append(frozenset(addresses))


class FakeKube:
    def __init__(self, data: dict[str, str] | None) -> None:
        self.data = data
        self.fail_read = False
        self.fail_patch = False
        self.patches: list[dict[str, dict[str, str]]] = []

    def configmap_data(self, namespace: str, name: str) -> dict[str, str] | None:
        if self.fail_read:
            raise KubeError("GET: HTTP 500")
        return self.data

    def patch_configmap(self, namespace: str, name: str, data: dict[str, str]) -> None:
        if self.fail_patch:
            raise KubeError("PATCH: HTTP 500")
        self.patches.append({name: data})


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now
