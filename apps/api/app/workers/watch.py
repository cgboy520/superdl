"""Pod watch of the tenant-mgr worker: an instance moves the moment its Pod changes, instead of
waiting for the next pass of the reconciler."""

import asyncio
from collections.abc import Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.k8s import get_orchestrator
from app.core.k8s.base import MANAGED_LABEL
from app.core.k8s.kube import POD, KubeError, name_of, namespace_of, version_of
from app.core.logging import get_logger
from app.modules.orchestrator.reconciler import observe_pod, reconcile_once

logger = get_logger(__name__)

#: Pause before watching again after a failure, and between checks while another process leads.
RETRY_SECONDS = 5.0
STANDBY_SECONDS = 15.0


async def watch_instance_pods(
    sm: async_sessionmaker[AsyncSession], leads: Callable[[], Awaitable[bool]]
) -> None:
    """Runs until cancelled. While this process leads the tenant-mgr component it follows the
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
