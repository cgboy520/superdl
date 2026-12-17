import unittest
from typing import Any, cast

from fixtures import NAMESPACE, NODE, UPLINK, Clock, FakeKube, FakeNet, ips
from pubip_agent.agent import ANNOUNCE_BURST, ANNOUNCE_REFRESH_SECONDS, Agent

A, B = "10.24.2.5", "10.24.2.6"


def make(kube: FakeKube, net: FakeNet, clock: Clock | None = None) -> Agent:
    return Agent(
        node=NODE,
        namespace=NAMESPACE,
        kube=cast(Any, kube),
        net=cast(Any, net),
        clock=clock or Clock(),
        emit=lambda _message: None,
    )


class AgentTest(unittest.TestCase):
    def test_answers_for_and_announces_the_desired_addresses(self) -> None:
        """Fails when the node does not answer ARP for a bind address of its own, answers for
        another node's, or does not announce what it took over."""
        kube, net = FakeKube({NODE: f"{B},{A}", "node-b": "10.24.2.9"}), FakeNet()
        make(kube, net).tick()
        self.assertEqual(net.held(), ips(A, B))
        self.assertEqual(net.announced, [ips(A, B)])

    def test_stops_answering_for_what_is_no_longer_desired(self) -> None:
        """Fails when a moved address keeps being answered for by the old node."""
        kube, net = FakeKube({NODE: A}), FakeNet(ips(A, B))
        make(kube, net).tick()
        self.assertEqual(net.held(), ips(A))
        self.assertEqual([c[0] for c in net.calls], ["remove"])

    def test_node_without_a_key_answers_for_nothing(self) -> None:
        kube, net = FakeKube({"node-b": A}), FakeNet(ips(A))
        make(kube, net).tick()
        self.assertEqual(net.held(), ips())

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
                self.assertEqual(net.held(), ips(A))

    def test_unknown_desired_state_leaves_the_node_alone(self) -> None:
        """Fails when an agent that starts during an API outage wipes the addresses in use."""
        kube, net = FakeKube({NODE: ""}), FakeNet(ips(A))
        kube.fail_read = True
        make(kube, net).tick()
        self.assertEqual(net.held(), ips(A))
        self.assertEqual(net.calls, [])

    def test_entries_follow_the_uplink(self) -> None:
        """Fails when an address stays answered for on a device that is no longer the uplink,
        or is missing on the one that is."""
        kube, net = FakeKube({NODE: A}), FakeNet(ips(A), device="eth9")
        make(kube, net).tick()
        self.assertEqual((net.held(UPLINK), net.held("eth9")), (ips(A), ips()))

    def test_a_failed_round_is_tried_again(self) -> None:
        """Fails when one failing command stops the agent from converging later."""
        kube, net = FakeKube({NODE: A}), FakeNet()
        net.fail = "add"
        agent = make(kube, net)
        agent.tick()
        self.assertEqual((net.held(), net.announced), (ips(), []))
        net.fail = None
        agent.tick()
        self.assertEqual((net.held(), net.announced), (ips(A), [ips(A)]))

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
