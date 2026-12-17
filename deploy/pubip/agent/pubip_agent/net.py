"""Node side of the bind addresses: one proxy neighbour entry per address on the uplink, so the
node answers ARP for the instance Pod that has the address, and gratuitous ARP when an address
arrives."""

import ipaddress
import json
import socket
import struct
import subprocess
from collections.abc import Callable, Iterable

# Marks the agent's own entries (the rtnetlink protocol field): it never touches any other.
PROTOCOL = "157"
COMMAND_TIMEOUT_SECONDS = 10
ETH_P_ARP = 0x0806
BROADCAST = b"\xff" * 6

Addresses = frozenset[ipaddress.IPv4Address]
Entries = frozenset[tuple[str, ipaddress.IPv4Address]]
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

    def uplink(self) -> str:
        routes = json.loads(self._run(["ip", "-j", "-4", "route", "show", "default"], None) or "[]")
        for route in routes:
            if route.get("dev"):
                return str(route["dev"])
        raise NetError("no default route: cannot pick the uplink")

    def proxied(self) -> Entries:
        """(device, address) of the agent's own proxy entries, on any device."""
        rows = json.loads(self._run(["ip", "-j", "-4", "neigh", "show", "proxy"], None) or "[]")
        return frozenset(
            (str(row["dev"]), ipaddress.IPv4Address(row["dst"]))
            for row in rows
            if str(row.get("protocol")) == PROTOCOL and row.get("dev") and row.get("dst")
        )

    def add(self, device: str, address: ipaddress.IPv4Address) -> None:
        self._run(
            ["ip", "neigh", "replace", "proxy", str(address), "dev", device, "protocol", PROTOCOL],
            None,
        )

    def remove(self, device: str, address: ipaddress.IPv4Address) -> None:
        self._run(["ip", "neigh", "del", "proxy", str(address), "dev", device], None)

    def announce(self, device: str, addresses: Iterable[ipaddress.IPv4Address]) -> None:
        mac = self._mac_of(device)
        frames: list[bytes] = []
        for address in sorted(addresses):
            frames.extend(garp_frames(mac, address))
        if frames:
            self._send(device, frames)
