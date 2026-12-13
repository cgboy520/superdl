import ipaddress
import json
import unittest

from fixtures import ips
from pubip_agent import desired
from pubip_agent.net import DEVICE, Net, NetError, garp_frames, render_ruleset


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


class RulesetTest(unittest.TestCase):
    def test_table_is_replaced_whole_and_only_echo_passes(self) -> None:
        """Fails when the guard stops dropping what tenants did not open on a bind address."""
        text = render_ruleset(ips("10.24.2.6", "10.24.2.5"))
        self.assertTrue(
            text.startswith("table inet superdl_pubip\ndelete table inet superdl_pubip\n")
        )
        self.assertIn("elements = { 10.24.2.5, 10.24.2.6 }", text)
        self.assertIn("type filter hook input priority -10; policy accept;", text)
        rules = [line.strip() for line in text.splitlines() if line.strip().startswith("ip daddr")]
        self.assertEqual(
            rules,
            ["ip daddr @bind4 icmp type echo-request accept", "ip daddr @bind4 drop"],
        )

    def test_empty_set_has_no_elements_line(self) -> None:
        self.assertNotIn("elements", render_ruleset(ips()))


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
    def test_addresses_are_split_by_device(self) -> None:
        rows = [
            {"ifname": "lo", "addr_info": [{"family": "inet", "local": "127.0.0.1"}]},
            {"ifname": "eth0", "addr_info": [{"family": "inet", "local": "10.24.1.71"}]},
            {"ifname": DEVICE, "addr_info": [{"family": "inet", "local": "10.24.2.5"}]},
        ]
        net = Net(run=Runner({"ip -j -4 addr show": json.dumps(rows)}))
        self.assertEqual(net.addresses(), (ips("10.24.2.5"), ips("127.0.0.1", "10.24.1.71")))

    def test_device_is_created_once(self) -> None:
        missing = Runner({"ip -j link show": json.dumps([{"ifname": "eth0"}])})
        Net(run=missing).ensure_device()
        self.assertIn((f"ip link add {DEVICE} type dummy", None), missing.seen)
        present = Runner({"ip -j link show": json.dumps([{"ifname": DEVICE}])})
        Net(run=present).ensure_device()
        self.assertNotIn((f"ip link add {DEVICE} type dummy", None), present.seen)
        self.assertIn((f"ip link set {DEVICE} up", None), present.seen)

    def test_guarded_reads_the_set_and_reports_a_missing_table(self) -> None:
        listing = {
            "nftables": [{"metainfo": {}}, {"set": {"name": "bind4", "elem": ["10.24.2.5"]}}]
        }
        command = "nft -j list set inet superdl_pubip bind4"
        self.assertEqual(
            Net(run=Runner({command: json.dumps(listing)})).guarded(), ips("10.24.2.5")
        )
        self.assertIsNone(Net(run=Runner({command: NetError("no such table")})).guarded())

    def test_guard_feeds_the_ruleset_on_stdin(self) -> None:
        runner = Runner({})
        Net(run=runner).guard(ips("10.24.2.5"))
        self.assertEqual(runner.seen, [("nft -f -", render_ruleset(ips("10.24.2.5")))])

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
