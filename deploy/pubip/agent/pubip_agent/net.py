"""Node side of the bind addresses: /32s on a dummy device, a netfilter table that keeps the host's
own listeners off them, and gratuitous ARP on the uplink."""

import ipaddress
import json
import socket
import struct
import subprocess
from collections.abc import Callable, Iterable

DEVICE = "sdl-pubip"
TABLE = "superdl_pubip"
COMMAND_TIMEOUT_SECONDS = 10
ETH_P_ARP = 0x0806
BROADCAST = b"\xff" * 6

Addresses = frozenset[ipaddress.IPv4Address]
Runner = Callable[[list[str], str | None], str]


class NetError(RuntimeError):
    pass


def run_command(argv: list[str], stdin: str | None = None) -> str:
    try:
        done = subprocess.run(
            argv,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=COMMAND_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise NetError(f"{argv[0]}: {exc}") from exc
    if done.returncode != 0:
        raise NetError(f"{' '.join(argv)}: {done.stderr.strip() or done.returncode}")
    return done.stdout


def render_ruleset(addresses: Iterable[ipaddress.IPv4Address]) -> str:
    """Whole table, replaced atomically. Service ports and replies to egress connections are
    translated by Cilium before the input hook, so what reaches it for a bind address is a port
    the tenant did not open: only echo requests pass."""
    elements = ", ".join(str(a) for a in sorted(addresses))
    lines = [
        f"table inet {TABLE}",
        f"delete table inet {TABLE}",
        f"table inet {TABLE} {{",
        "\tset bind4 {",
        "\t\ttype ipv4_addr",
    ]
    if elements:
        lines.append(f"\t\telements = {{ {elements} }}")
    lines += [
        "\t}",
        "\tchain input {",
        "\t\ttype filter hook input priority -10; policy accept;",
        "\t\tip daddr @bind4 icmp type echo-request accept",
        "\t\tip daddr @bind4 drop",
        "\t}",
        "}",
        "",
    ]
    return "\n".join(lines)


def garp_frames(mac: bytes, address: ipaddress.IPv4Address) -> tuple[bytes, bytes]:
    """Gratuitous ARP as a request and as a reply: neighbours differ in which one they learn
    from."""
    ip = address.packed
    ethernet = BROADCAST + mac + struct.pack("!H", ETH_P_ARP)
    head = struct.pack("!HHBB", 1, 0x0800, 6, 4)
    request = ethernet + head + struct.pack("!H", 1) + mac + ip + BROADCAST + ip
    reply = ethernet + head + struct.pack("!H", 2) + mac + ip + BROADCAST + ip
    return request, reply


def send_frames(device: str, frames: Iterable[bytes]) -> None:
    try:
        with socket.socket(socket.AF_PACKET, socket.SOCK_RAW) as sock:
            sock.bind((device, ETH_P_ARP))
            for frame in frames:
                sock.send(frame)
    except OSError as exc:
        raise NetError(f"gratuitous ARP on {device}: {exc}") from exc


def read_mac(device: str) -> bytes:
    try:
        with open(f"/sys/class/net/{device}/address", encoding="ascii") as fh:
            mac = bytes.fromhex(fh.read().strip().replace(":", ""))
    except (OSError, ValueError) as exc:
        raise NetError(f"hardware address of {device}: {exc}") from exc
    if len(mac) != 6:
        raise NetError(f"hardware address of {device}: not an Ethernet address")
    return mac


class Net:
    def __init__(
        self,
        run: Runner = run_command,
        send: Callable[[str, Iterable[bytes]], None] = send_frames,
        mac_of: Callable[[str], bytes] = read_mac,
    ) -> None:
        self._run = run
        self._send = send
        self._mac_of = mac_of

    def ensure_device(self) -> None:
        links = json.loads(self._run(["ip", "-j", "link", "show"], None) or "[]")
        if not any(link.get("ifname") == DEVICE for link in links):
            self._run(["ip", "link", "add", DEVICE, "type", "dummy"], None)
        self._run(["ip", "link", "set", DEVICE, "up"], None)

    def addresses(self) -> tuple[Addresses, Addresses]:
        """(held on the dummy device, configured on any other device of the node)."""
        rows = json.loads(self._run(["ip", "-j", "-4", "addr", "show"], None) or "[]")
        held: set[ipaddress.IPv4Address] = set()
        elsewhere: set[ipaddress.IPv4Address] = set()
        for row in rows:
            bucket = held if row.get("ifname") == DEVICE else elsewhere
            for info in row.get("addr_info") or []:
                if info.get("family") == "inet" and info.get("local"):
                    bucket.add(ipaddress.IPv4Address(info["local"]))
        return frozenset(held), frozenset(elsewhere)

    def guard(self, addresses: Addresses) -> None:
        self._run(["nft", "-f", "-"], render_ruleset(addresses))

    def guarded(self) -> Addresses | None:
        """Addresses in the guard set; None when the table is missing (flushed by someone else)."""
        try:
            raw = self._run(["nft", "-j", "list", "set", "inet", TABLE, "bind4"], None)
        except NetError:
            return None
        found: set[ipaddress.IPv4Address] = set()
        for item in json.loads(raw).get("nftables") or []:
            for element in (item.get("set") or {}).get("elem") or []:
                if isinstance(element, str):
                    found.add(ipaddress.IPv4Address(element))
        return frozenset(found)

    def add(self, address: ipaddress.IPv4Address) -> None:
        self._run(["ip", "addr", "add", f"{address}/32", "dev", DEVICE], None)

    def remove(self, address: ipaddress.IPv4Address) -> None:
        self._run(["ip", "addr", "del", f"{address}/32", "dev", DEVICE], None)

    def uplink(self) -> str:
        routes = json.loads(self._run(["ip", "-j", "-4", "route", "show", "default"], None) or "[]")
        for route in routes:
            if route.get("dev"):
                return str(route["dev"])
        raise NetError("no default route: cannot pick the uplink")

    def announce(self, device: str, addresses: Iterable[ipaddress.IPv4Address]) -> None:
        mac = self._mac_of(device)
        frames: list[bytes] = []
        for address in sorted(addresses):
            frames.extend(garp_frames(mac, address))
        if frames:
            self._send(device, frames)
