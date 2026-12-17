"""Watches of the cluster worker: an instance moves the moment its Pod changes and the node pass
runs the moment a node does, instead of waiting for the next scheduled round."""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable, Iterable

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.k8s import get_orchestrator
from app.core.k8s.base import MANAGED_LABEL, NodeInfo
from app.core.k8s.kube import NODE, POD, KubeError, name_of, namespace_of, version_of
from app.core.logging import get_logger
from app.modules.nodes.patrol import node_pass
from app.modules.orchestrator.reconciler import observe_pod, reconcile_once

logger = get_logger(__name__)

#: Pause before watching again after a failure, and between checks while another process leads.
RETRY_SECONDS = 5.0
STANDBY_SECONDS = 15.0
#: A node changes in bursts (labels, conditions, capacity): one node pass follows the burst.
NODE_SETTLE_SECONDS = 2.0


async def watch_instance_pods(
    sm: async_sessionmaker[AsyncSession], leads: Callable[[], Awaitable[bool]]
) -> None:
    """Runs until cancelled. While this process leads the cluster component it follows the
    instance Pods and converges the instance of every event."""
    while True:
        leading = await leads()
        if leading:
            try:
                await _follow(sm, leads)
            except Exception:
                logger.exception("pod_watch_failed")
        await asyncio.sleep(RETRY_SECONDS if leading else STANDBY_SECONDS)


async def _follow(
    sm: async_sessionmaker[AsyncSession], leads: Callable[[], Awaitable[bool]]
) -> None:
    """A full pass, then the changes since the version read before it, stream after stream.
    Returns when that version has expired or the lead is lost: the caller starts over."""
    orch = get_orchestrator()
    prefix = get_settings().k8s_namespace_prefix
    version = await orch.kube.resource_version(POD)
    await reconcile_once(sm)
    while await leads():
        try:
            async for event in orch.kube.watch(POD, labels=MANAGED_LABEL, resource_version=version):
                version = version_of(event.obj) or version
                namespace = namespace_of(event.obj) or ""
                if not namespace.startswith(prefix):
                    continue
                if not await leads():
                    return
                await observe_pod(sm, namespace, name_of(event.obj))
        except KubeError as exc:
            if exc.status == 410:
                logger.info("pod_watch_version_expired")
                return
            raise


class NodeView:
    """What the platform reads of each node, as last seen: tells a change from a heartbeat."""

    def __init__(self, nodes: Iterable[NodeInfo] = ()) -> None:
        self._seen = {n.name: n for n in nodes}

    def changed(self, name: str, facts: NodeInfo | None) -> bool:
        """Record the node's facts (None: the node is gone); True when they differ from the last."""
        if facts is None:
            return self._seen.pop(name, None) is not None
        previous = self._seen.get(name)
        self._seen[name] = facts
        return previous != facts


async def watch_nodes(
    sm: async_sessionmaker[AsyncSession], leads: Callable[[], Awaitable[bool]]
) -> None:
    """Runs until cancelled. While this process leads the cluster component it follows the Nodes
    and runs the node pass after every change of what the platform reads of one."""
    while True:
        leading = await leads()
        if leading:
            try:
                await _follow_nodes(sm, leads)
            except Exception:
                logger.exception("node_watch_failed")
        await asyncio.sleep(RETRY_SECONDS if leading else STANDBY_SECONDS)


async def _follow_nodes(
    sm: async_sessionmaker[AsyncSession], leads: Callable[[], Awaitable[bool]]
) -> None:
    """A node pass, then the changes since the version read before it, stream after stream.
    Returns when that version has expired or the lead is lost: the caller starts over."""
    orch = get_orchestrator()
    version = await orch.kube.resource_version(NODE)
    view = NodeView(await orch.list_nodes())
    await node_pass(sm)
    changed = asyncio.Event()
    passes = asyncio.create_task(_pass_on_change(sm, changed))
    try:
        while await leads():
            try:
                async for event in orch.kube.watch(NODE, resource_version=version):
                    version = version_of(event.obj) or version
                    facts = None if event.type == "DELETED" else orch.node_facts(event.obj)
                    if not view.changed(name_of(event.obj), facts):
                        continue
                    if not await leads():
                        return
                    changed.set()
            except KubeError as exc:
                if exc.status == 410:
                    logger.info("node_watch_version_expired")
                    return
                raise
    finally:
        passes.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await passes


async def _pass_on_change(sm: async_sessionmaker[AsyncSession], changed: asyncio.Event) -> None:
    """One node pass per burst of changes; a failed pass waits for the next change or patrol."""
    while True:
        await changed.wait()
        await asyncio.sleep(NODE_SETTLE_SECONDS)
        changed.clear()
        try:
            await node_pass(sm)
        except Exception:
            logger.exception("node_pass_failed")
