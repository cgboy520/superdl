# pyright: reportPrivateUsage=false
"""Node watch of the cluster worker: which Node events run the node pass."""

import asyncio
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from kubernetes_asyncio import client as k8s_client
from sqlalchemy import select

from app.core.k8s import Orchestrator, set_orchestrator
from app.core.k8s.base import POOL_NODE_LABEL, NodeInfo
from app.core.k8s.kube import NODE
from app.core.k8s.kube_memory import MemoryKube
from app.modules.nodes.models import NodeSpec
from app.workers import watch


def _node(name: str, labels: dict[str, str]) -> Any:
    return k8s_client.V1Node(
        metadata=k8s_client.V1ObjectMeta(name=name, labels=labels, annotations={}),
        spec=k8s_client.V1NodeSpec(unschedulable=False),
        status=k8s_client.V1NodeStatus(
            conditions=[k8s_client.V1NodeCondition(type="Ready", status="True")],
            allocatable={"cpu": "8", "memory": "16Gi", "ephemeral-storage": "100Gi"},
            capacity={"cpu": "8", "memory": "16Gi", "ephemeral-storage": "100Gi"},
        ),
    )


async def _until(done: Callable[[], bool]) -> None:
    for _ in range(500):
        if done():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the watch did not get there in 5 s")


class TestNodeView:
    _SEEN = NodeInfo(name="n-1", pool_label="kata", gpu_total=2, status="Ready")

    def test_the_same_facts_again_are_not_a_change(self):
        """A failure runs the node pass on every kubelet heartbeat."""
        view = watch.NodeView([self._SEEN])
        assert view.changed("n-1", replace(self._SEEN)) is False

    @pytest.mark.parametrize(
        "now",
        [
            replace(_SEEN, pool_label=""),
            replace(_SEEN, status="NotReady"),
            replace(_SEEN, status="Cordoned"),
            replace(_SEEN, gpu_total=1),
            replace(_SEEN, mig_state="failed"),
        ],
    )
    def test_a_fact_the_platform_reads_is_a_change_once(self, now: NodeInfo):
        """A failure leaves a lost label, a node going down or a lost card to the 60 s patrol."""
        view = watch.NodeView([self._SEEN])
        assert view.changed("n-1", now) is True
        assert view.changed("n-1", now) is False

    def test_a_node_arriving_or_leaving_is_a_change(self):
        view = watch.NodeView([self._SEEN])
        assert view.changed("n-2", replace(self._SEEN, name="n-2")) is True
        assert view.changed("n-1", None) is True
        assert view.changed("n-1", None) is False


async def test_a_changed_label_is_written_back_from_the_watch(sm, monkeypatch) -> None:
    """The watch runs the node pass when a node's pool label changes and not on a heartbeat: a
    failure leaves the node outside its pool until the next patrol, or lists the cluster on
    every kubelet report."""
    kube = MemoryKube()
    kube.put(NODE, _node("w-1", {POOL_NODE_LABEL: "kata"}))
    set_orchestrator(Orchestrator(kube))
    passes = 0
    node_pass = watch.node_pass

    async def counted(sessions: Any) -> dict[str, int]:
        nonlocal passes
        counts = await node_pass(sessions)
        passes += 1
        return counts

    async def leads() -> bool:
        return True

    async def pool() -> str | None:
        async with sm() as session:
            return (
                await session.execute(select(NodeSpec.pool).where(NodeSpec.node_name == "w-1"))
            ).scalar_one_or_none()

    monkeypatch.setattr(watch, "node_pass", counted)
    monkeypatch.setattr(watch, "NODE_SETTLE_SECONDS", 0.01)
    task = asyncio.create_task(watch.watch_nodes(sm, leads))
    try:
        await _until(lambda: passes == 1)
        assert await pool() == "kata"

        heartbeat = kube.peek(NODE, "w-1")
        heartbeat.metadata.annotations["node.alpha.kubernetes.io/ttl"] = "0"
        kube.touch(NODE, heartbeat)
        await asyncio.sleep(0.2)
        assert passes == 1

        changed = kube.peek(NODE, "w-1")
        changed.metadata.labels[POOL_NODE_LABEL] = "hami"
        kube.touch(NODE, changed)
        await _until(lambda: passes >= 2)
        assert kube.peek(NODE, "w-1").metadata.labels[POOL_NODE_LABEL] == "kata"
        assert await pool() == "kata"
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        set_orchestrator(None)


async def test_a_change_runs_nothing_once_the_lead_is_lost(sm, monkeypatch) -> None:
    """Fails when a worker that lost the lead keeps running node passes from its open stream,
    next to the process that leads now."""
    kube = MemoryKube()
    kube.put(NODE, _node("w-1", {POOL_NODE_LABEL: "kata"}))
    set_orchestrator(Orchestrator(kube))
    passes = 0
    leading = True
    node_pass = watch.node_pass

    async def counted(sessions: Any) -> dict[str, int]:
        nonlocal passes
        counts = await node_pass(sessions)
        passes += 1
        return counts

    async def leads() -> bool:
        return leading

    monkeypatch.setattr(watch, "node_pass", counted)
    monkeypatch.setattr(watch, "NODE_SETTLE_SECONDS", 0.01)
    task = asyncio.create_task(watch.watch_nodes(sm, leads))
    try:
        await _until(lambda: passes == 1)
        leading = False
        changed = kube.peek(NODE, "w-1")
        changed.metadata.labels[POOL_NODE_LABEL] = "hami"
        kube.touch(NODE, changed)
        await asyncio.sleep(0.3)
        assert passes == 1
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        set_orchestrator(None)
