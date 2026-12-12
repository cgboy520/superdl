import ipaddress
import unittest
from typing import Any, cast

from fixtures import BOOT, NAMESPACE, NODE, Clock, FakeKube, FakeNet, ips
from pubip_agent.agent import (
    ANNOUNCE_BURST,
    ANNOUNCE_REFRESH_SECONDS,
    APPLIED,
    GUARD_CHECK_SECONDS,
    REPORT_REFRESH_SECONDS,
    Agent,
)

A, B = "10.24.2.5", "10.24.2.6"


def reported(addresses: str) -> dict[str, dict[str, str]]:
    return {APPLIED: {NODE: f"{BOOT}={addresses}"}}


def make(kube: FakeKube, net: FakeNet, clock: Clock | None = None) -> Agent:
    return Agent(
        node=NODE,
        namespace=NAMESPACE,
        boot_id=BOOT,
        kube=cast(Any, kube),
        net=cast(Any, net),
        clock=clock or Clock(),
        emit=lambda _message: None,
    )


class AgentTest(unittest.TestCase):
    def test_adds_guards_announces_and_reports(self) -> None:
        """Fails when a bind address reaches the node unguarded, unannounced or unreported."""
        kube, net = FakeKube({NODE: f"{B},{A}", "node-b": "10.24.2.9"}), FakeNet()
        make(kube, net).tick()
        self.assertEqual(net.addresses()[0], ips(A, B))
        self.assertEqual(net.calls[0], ("guard", ips(A, B)))
        self.assertEqual(net.announced, [ips(A, B)])
        self.assertEqual(kube.patches, [reported(f"{A},{B}")])

    def test_removes_what_is_no_longer_desired_while_still_guarded(self) -> None:
        """Fails when a moved address stays on the old node or is exposed while it leaves."""
        kube, net = FakeKube({NODE: A}), FakeNet(ips(A, B))
        make(kube, net).tick()
        self.assertEqual(net.addresses()[0], ips(A))
        guard_at = net.calls.index(("guard", ips(A, B)))
        self.assertLess(guard_at, net.calls.index(("remove", ipaddress.IPv4Address(B))))
        self.assertEqual(kube.patches[-1], reported(A))

    def test_node_without_a_key_holds_nothing(self) -> None:
        kube, net = FakeKube({"node-b": A}), FakeNet(ips(A))
        make(kube, net).tick()
        self.assertEqual(net.addresses()[0], ips())
        self.assertEqual(kube.patches[-1], reported(""))

    def test_read_failures_never_withdraw_addresses(self) -> None:
        """Fails when an API outage, a missing ConfigMap or a damaged value drops live traffic."""
        kube, net = FakeKube({NODE: A}), FakeNet()
        agent = make(kube, net)
        agent.tick()
        for broken in ("api", "missing", "damaged"):
            with self.subTest(broken=broken):
                kube.fail_read = broken == "api"
                kube.data = None if broken == "missing" else {NODE: "10.24.2.5,not-an-ip"}
                agent.tick()
                self.assertEqual(net.addresses()[0], ips(A))

    def test_unknown_desired_state_leaves_the_node_alone(self) -> None:
        """Fails when an agent that starts during an API outage wipes the addresses in use."""
        kube, net = FakeKube({NODE: ""}), FakeNet(ips(A))
        kube.fail_read = True
        make(kube, net).tick()
        self.assertEqual(net.addresses()[0], ips(A))
        self.assertEqual(net.calls, [])
        self.assertEqual(kube.patches, [])

    def test_guard_failure_adds_no_address(self) -> None:
        """Fails when an address is added although the guard table could not be loaded."""
        kube, net = FakeKube({NODE: A}), FakeNet()
        net.fail = "guard"
        make(kube, net).tick()
        self.assertEqual(net.addresses()[0], ips())
        self.assertEqual(kube.patches, [])

    def test_an_address_of_the_node_itself_is_never_guarded_or_added(self) -> None:
        """Fails when a bind address equal to a node address cuts the node off its network."""
        kube, net = FakeKube({NODE: f"{A},{B}"}), FakeNet()
        net.elsewhere = ips(A)
        make(kube, net).tick()
        self.assertEqual(net.addresses()[0], ips(B))
        self.assertEqual(net.guard_set, ips(B))
        self.assertEqual(kube.patches, [reported(B)])

    def test_flushed_guard_table_is_restored(self) -> None:
        """Fails when a ruleset flush on the host leaves its listeners open on bind addresses."""
        kube, net, clock = FakeKube({NODE: A}), FakeNet(), Clock()
        agent = make(kube, net, clock)
        agent.tick()
        net.guard_set = None
        agent.tick()
        self.assertIsNone(net.guard_set)
        clock.now += GUARD_CHECK_SECONDS
        agent.tick()
        self.assertEqual(net.guard_set, ips(A))

    def test_report_is_retried(self) -> None:
        kube, net = FakeKube({NODE: A}), FakeNet()
        kube.fail_patch = True
        agent = make(kube, net)
        agent.tick()
        self.assertEqual(kube.patches, [])
        kube.fail_patch = False
        agent.tick()
        self.assertEqual(kube.patches, [reported(A)])
        agent.tick()
        self.assertEqual(len(kube.patches), 1)

    def test_report_is_refreshed(self) -> None:
        """Fails when a recreated `applied` ConfigMap never learns what the node holds."""
        kube, net, clock = FakeKube({NODE: A}), FakeNet(), Clock()
        agent = make(kube, net, clock)
        agent.tick()
        clock.now += REPORT_REFRESH_SECONDS
        agent.tick()
        self.assertEqual(kube.patches, [reported(A)] * 2)

    def test_new_addresses_burst_then_everything_refreshes(self) -> None:
        """Fails when a moved address is announced once only or never re-announced."""
        kube, net, clock = FakeKube({NODE: A}), FakeNet(), Clock()
        agent = make(kube, net, clock)
        for _ in range(ANNOUNCE_BURST + 2):
            agent.tick()
        self.assertEqual(net.announced, [ips(A)] * ANNOUNCE_BURST)
        kube.data = {NODE: f"{A},{B}"}
        for _ in range(ANNOUNCE_BURST + 2):
            agent.tick()
        self.assertEqual(net.announced[ANNOUNCE_BURST:], [ips(B)] * ANNOUNCE_BURST)
        clock.now += ANNOUNCE_REFRESH_SECONDS
        agent.tick()
        self.assertEqual(net.announced[-1], ips(A, B))


if __name__ == "__main__":
    unittest.main()
