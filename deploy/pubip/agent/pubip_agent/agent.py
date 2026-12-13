"""Reconcile loop of one node: desired bind addresses -> dummy device, guard table, gratuitous ARP,
and the applied set reported in the `applied` ConfigMap."""

import ipaddress
import time
from collections.abc import Callable

from pubip_agent import desired as desired_state
from pubip_agent.kube import Kube, KubeError
from pubip_agent.net import Addresses, Net, NetError

DESIRED = "desired"
APPLIED = "applied"
TICK_SECONDS = 2.0
REPORT_REFRESH_SECONDS = 60.0
GUARD_CHECK_SECONDS = 30.0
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
        boot_id: str,
        kube: Kube,
        net: Net,
        clock: Callable[[], float] = time.monotonic,
        emit: Callable[[str], None] = log,
    ) -> None:
        self._node = node
        self._namespace = namespace
        self._boot_id = boot_id
        self._kube = kube
        self._net = net
        self._clock = clock
        self._emit = emit
        self._desired: Addresses | None = None
        self._guard: Addresses | None = None
        self._guard_checked = 0.0
        self._burst: dict[ipaddress.IPv4Address, int] = {}
        self._announced = 0.0
        self._reported: str | None = None
        self._reported_at = 0.0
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
            applied = self._apply(self._desired)
        except (NetError, ValueError) as exc:
            self._problem("apply", str(exc))
            return
        self._problem("apply", None)
        self._announce(applied)
        self._report(applied)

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

    def _apply(self, wanted: Addresses) -> Addresses:
        self._net.ensure_device()
        current, elsewhere = self._net.addresses()
        # Guarding an address the node itself lives on would cut the node off.
        clash = wanted & elsewhere
        self._problem(
            "conflict",
            f"already an address of this node: {desired_state.render(clash)}" if clash else None,
        )
        wanted -= clash
        # The guard covers an address before the node holds it and until after it is gone.
        self._ensure_guard(wanted | current)
        for address in sorted(wanted - current):
            self._net.add(address)
            self._burst[address] = ANNOUNCE_BURST
            self._emit(f"added {address}")
        for address in sorted(current - wanted):
            self._net.remove(address)
            self._burst.pop(address, None)
            self._emit(f"removed {address}")
        return self._net.addresses()[0] if wanted != current else current

    def _ensure_guard(self, target: Addresses) -> None:
        now = self._clock()
        if self._guard == target and now - self._guard_checked < GUARD_CHECK_SECONDS:
            return
        if self._guard != target or self._net.guarded() != target:
            self._net.guard(target)
            self._guard = target
        self._guard_checked = now

    def _announce(self, applied: Addresses) -> None:
        now = self._clock()
        if applied and now - self._announced >= ANNOUNCE_REFRESH_SECONDS:
            targets = set(applied)
        else:
            targets = {a for a in self._burst if a in applied}
        if not targets:
            return
        try:
            self._net.announce(self._net.uplink(), targets)
        except (NetError, ValueError) as exc:
            self._problem("announce", str(exc))
            return
        self._problem("announce", None)
        if targets == set(applied):
            self._announced = now
        for address in list(self._burst):
            self._burst[address] -= 1
            if self._burst[address] <= 0 or address not in applied:
                del self._burst[address]

    def _report(self, applied: Addresses) -> None:
        value = desired_state.report(self._boot_id, applied)
        now = self._clock()
        if value == self._reported and now - self._reported_at < REPORT_REFRESH_SECONDS:
            return
        try:
            self._kube.patch_configmap(self._namespace, APPLIED, {self._node: value})
        except KubeError as exc:
            self._problem("report", str(exc))
            return
        self._problem("report", None)
        self._reported = value
        self._reported_at = now
