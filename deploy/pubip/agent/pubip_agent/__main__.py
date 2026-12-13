"""`python3 -m pubip_agent`: runs on a node (host network) and holds the node's bind addresses.
SIGTERM leaves the addresses and the guard table in place: a restart of the agent never interrupts
traffic. `python3 -m pubip_agent alive` is the liveness check."""

import os
import signal
import sys
import threading
import time

from pubip_agent.agent import TICK_SECONDS, Agent, log
from pubip_agent.kube import Kube
from pubip_agent.net import Net

HEARTBEAT = "/run/pubip/alive"
BOOT_ID = "/proc/sys/kernel/random/boot_id"
HEARTBEAT_MAX_AGE_SECONDS = 60


def alive() -> int:
    try:
        age = time.time() - os.stat(HEARTBEAT).st_mtime
    except OSError:
        return 1
    return 0 if age < HEARTBEAT_MAX_AGE_SECONDS else 1


def beat() -> None:
    os.makedirs(os.path.dirname(HEARTBEAT), exist_ok=True)
    with open(HEARTBEAT, "w", encoding="ascii") as fh:
        fh.write("")


def main(argv: list[str]) -> int:
    if argv[1:] == ["alive"]:
        return alive()
    missing = [k for k in ("NODE_NAME", "POD_NAMESPACE") if not os.environ.get(k)]
    if missing:
        log(f"missing environment: {', '.join(missing)}")
        return 2
    with open(BOOT_ID, encoding="ascii") as fh:
        boot_id = fh.read().strip()
    agent = Agent(
        node=os.environ["NODE_NAME"],
        namespace=os.environ["POD_NAMESPACE"],
        boot_id=boot_id,
        kube=Kube.in_cluster(),
        net=Net(),
    )
    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    log(f"node {os.environ['NODE_NAME']}: started")
    while not stop.is_set():
        agent.tick()
        beat()
        stop.wait(TICK_SECONDS)
    log("stopped; addresses left in place")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
