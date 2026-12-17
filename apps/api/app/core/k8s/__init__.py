from functools import lru_cache

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.k8s.base import InstancePodSpec, NodePortTaken, PodStatus
from app.core.k8s.fake import FakeOrchestrator
from app.core.k8s.kube_real import RealKube
from app.core.k8s.orchestrator import Orchestrator
from app.core.platform_config import get_runtime_config
from app.core.registry import PULL_SECRET_NAME, dockerconfigjson, pull_secret_fingerprint

__all__ = [
    "FakeOrchestrator",
    "InstancePodSpec",
    "NodePortTaken",
    "Orchestrator",
    "PodStatus",
    "ensure_registry_pull_secret",
    "get_orchestrator",
    "set_orchestrator",
]

_override: Orchestrator | None = None


@lru_cache
def _default_orchestrator() -> Orchestrator:
    settings = get_settings()
    if settings.k8s_backend == "real":  # pragma: no cover
        return Orchestrator(
            RealKube(
                connect_timeout=settings.k8s_connect_timeout_seconds,
                read_timeout=settings.k8s_read_timeout_seconds,
            )
        )
    return FakeOrchestrator()


def get_orchestrator() -> Orchestrator:
    return _override if _override is not None else _default_orchestrator()


def set_orchestrator(orch: Orchestrator | None) -> None:
    """Test injection. None restores the default."""
    global _override
    _override = orch


async def ensure_registry_pull_secret(session: AsyncSession, namespace: str) -> str | None:
    """Manage the pull credentials in the namespace and return the Secret name; None when host,
    robot or secret is missing.

    Worker-side only.
    """
    cfg = await get_runtime_config(session)
    host, robot, secret = (
        cfg.registry_host,
        cfg.registry_robot_name,
        cfg.registry_robot_secret,
    )
    if not (host and robot and secret):
        return None
    await get_orchestrator().ensure_pull_secret(
        namespace,
        dockerconfigjson(host, robot, secret),
        pull_secret_fingerprint(host, robot, secret),
    )
    return PULL_SECRET_NAME
