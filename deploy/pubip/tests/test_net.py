import ipaddress
import json
import unittest

from fixtures import ips
from pubip_agent import desired
from pubip_agent.net import PROTOCOL, Net, NetError, garp_frames


class Runner:
    """Records commands and answers from a table keyed by the command line."""

    def __init__(self, answers: dict[str, str | Exception]) -> None:
        self.answers = answers
        self.seen: list[tuple[str, str | None]] = []

    def __call__(self, argv: list[str], stdin: str | None) -> str:
        line = " ".join(argv)
        self.seen.append((line, stdin))
        answer = self.answers.get(line, "")
        if isinstance(answer, Exception):
            raise answer
        return answer


class GarpTest(unittest.TestCase):
    def test_request_and_reply_name_the_address_as_sender_and_target(self) -> None:
        mac = bytes.fromhex("0e20afe88050")
        address = ipaddress.IPv4Address("10.24.2.5")
        request, reply = garp_frames(mac, address)
        for frame, opcode in ((request, 1), (reply, 2)):
            with self.subTest(opcode=opcode):
                self.assertEqual(len(frame), 42)
                self.assertEqual(frame[:6], b"\xff" * 6)
                self.assertEqual(frame[6:12], mac)
                self.assertEqual(frame[12:14], b"\x08\x06")
                self.assertEqual(int.from_bytes(frame[20:22]), opcode)
                self.assertEqual(frame[22:28], mac)
                self.assertEqual(frame[28:32], address.packed)
                self.assertEqual(frame[38:42], address.packed)


class NetTest(unittest.TestCase):
    def test_proxied_lists_only_the_agents_own_entries(self) -> None:
        """Fails when the agent takes a proxy entry somebody else configured for its own and
        removes it."""
        rows = [
            {"dst": "10.24.2.5", "dev": "eth0", "proxy": None, "protocol": PROTOCOL},
            {"dst": "10.24.2.6", "dev": "eth1", "proxy": None, "protocol": int(PROTOCOL)},
            {"dst": "10.24.2.7", "dev": "eth0", "proxy": None},
            {"dst": "10.24.2.8", "dev": "eth0", "proxy": None, "protocol": "bgp"},
        ]
        net = Net(run=Runner({"ip -j -4 neigh show proxy": json.dumps(rows)}))
        self.assertEqual(
            net.proxied(),
            frozenset(
                {
                    ("eth0", ipaddress.IPv4Address("10.24.2.5")),
                    ("eth1", ipaddress.IPv4Address("10.24.2.6")),
                }
            ),
        )

    def test_entries_are_written_with_the_agents_mark(self) -> None:
        runner = Runner({})
        net = Net(run=runner)
        address = ipaddress.IPv4Address("10.24.2.5")
        net.add("eth0", address)
        net.remove("eth0", address)
        self.assertEqual(
            [line for line, _stdin in runner.seen],
            [
                f"ip neigh replace proxy 10.24.2.5 dev eth0 protocol {PROTOCOL}",
                "ip neigh del proxy 10.24.2.5 dev eth0",
            ],
        )

    def test_uplink_is_the_default_route_device(self) -> None:
        routes = [{"dst": "default", "gateway": "10.24.0.1", "dev": "ens1f0"}]
        command = "ip -j -4 route show default"
        self.assertEqual(Net(run=Runner({command: json.dumps(routes)})).uplink(), "ens1f0")
        with self.assertRaises(NetError):
            Net(run=Runner({command: "[]"})).uplink()

    def test_announce_sends_both_forms_per_address(self) -> None:
        sent: list[tuple[str, int]] = []
        net = Net(
            run=Runner({}),
            send=lambda device, frames: sent.append((device, len(list(frames)))),
            mac_of=lambda _device: bytes(6),
        )
        net.announce("eth0", ips("10.24.2.5", "10.24.2.6"))
        self.assertEqual(sent, [("eth0", 4)])
        net.announce("eth0", ips())
        self.assertEqual(len(sent), 1)


class DesiredTest(unittest.TestCase):
    def test_parse_and_render(self) -> None:
        parsed = desired.parse(" 10.24.2.6, 10.24.2.5 ,10.24.2.5")
        self.assertEqual(parsed, ips("10.24.2.5", "10.24.2.6"))
        self.assertEqual(desired.render(parsed), "10.24.2.5,10.24.2.6")
        self.assertEqual(desired.parse(None), ips())
        self.assertEqual(desired.parse("  "), ips())
        self.assertEqual(desired.render(ips()), "")

    def test_damaged_values_are_refused_whole(self) -> None:
        """Fails when one bad entry could make the agent apply the rest of the list."""
        many = ",".join(f"10.24.3.{n}" for n in range(1, desired.MAX_ADDRESSES + 2))
        for value in (
            "10.24.2.5,x",
            "10.24.2.0/24",
            "::1",
            "127.0.0.1",
            "224.0.0.1",
            "0.0.0.0",
            many,
        ):
            with self.subTest(value=value[:20]), self.assertRaises(desired.DesiredError):
                desired.parse(value)


if __name__ == "__main__":
    unittest.main()
