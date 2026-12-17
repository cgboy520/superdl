"""Reconcile loop of one node: desired bind addresses -> proxy neighbour entries on the uplink and
gratuitous ARP."""

import ipaddress
import time
from collections.abc import Callable

from pubip_agent import desired as desired_state
from pubip_agent.kube import Kube, KubeError
from pubip_agent.net import Addresses, Net, NetError

DESIRED = "desired"
TICK_SECONDS = 2.0
ANNOUNCE_REFRESH_SECONDS = 60.0
# A new address is announced on this many consecutive ticks.
ANNOUNCE_BURST = 3


def log(message: str) -> None:
    print(f"pubip: {message}", flush=True)


class Agent:
    def __init__(
        self,
        *,
        node: str,
        namespace: str,
        kube: Kube,
        net: Net,
        clock: Callable[[], float] = time.monotonic,
        emit: Callable[[str], None] = log,
    ) -> None:
        self._node = node
        self._namespace = namespace
        self._kube = kube
        self._net = net
        self._clock = clock
        self._emit = emit
        self._desired: Addresses | None = None
        self._burst: dict[ipaddress.IPv4Address, int] = {}
        self._announced = 0.0
        self._errors: dict[str, str] = {}

    def _problem(self, kind: str, message: str | None) -> None:
        """Log a failure when it starts or changes, and its end."""
        previous = self._errors.get(kind)
        if message is None:
            if previous is not None:
                del self._errors[kind]
                self._emit(f"{kind}: recovered")
        elif message != previous:
            self._errors[kind] = message
            self._emit(f"{kind}: {message}")

    def tick(self) -> None:
        self._read_desired()
        if self._desired is None:
            # Nothing known yet: the node keeps what it has.
            return
        try:
            device = self._net.uplink()
            self._apply(device, self._desired)
        except (NetError, ValueError) as exc:
            self._problem("apply", str(exc))
            return
        self._problem("apply", None)
        self._announce(device, self._desired)

    def _read_desired(self) -> None:
        try:
            data = self._kube.configmap_data(self._namespace, DESIRED)
            if data is None:
                raise KubeError(f"configmap {DESIRED} not found")
            wanted = desired_state.parse(data.get(self._node))
        except (KubeError, desired_state.DesiredError) as exc:
            # Unreadable or damaged: keep the last good state, never withdraw on an error.
            self._problem("desired", str(exc))
            return
        self._problem("desired", None)
        if wanted != self._desired:
            self._emit(f"desired: {desired_state.render(wanted) or 'none'}")
        self._desired = wanted

    def _apply(self, device: str, wanted: Addresses) -> None:
        current = self._net.proxied()
        for address in sorted(wanted):
            if (device, address) not in current:
                self._net.add(device, address)
                self._burst[address] = ANNOUNCE_BURST
                self._emit(f"answering for {address} on {device}")
        for held_on, address in sorted(current):
            if held_on != device or address not in wanted:
                self._net.remove(held_on, address)
                self._emit(f"no longer answering for {address} on {held_on}")
        for address in list(self._burst):
            if address not in wanted:
                del self._burst[address]

    def _announce(self, device: str, applied: Addresses) -> None:
        now = self._clock()
        if applied and now - self._announced >= ANNOUNCE_REFRESH_SECONDS:
            targets = set(applied)
        else:
            targets = set(self._burst)
        if not targets:
            return
        try:
            self._net.announce(device, targets)
        except (NetError, ValueError) as exc:
            self._problem("announce", str(exc))
            return
        self._problem("announce", None)
        if targets == set(applied):
            self._announced = now
        for address in list(self._burst):
            self._burst[address] -= 1
            if self._burst[address] <= 0:
                del self._burst[address]
