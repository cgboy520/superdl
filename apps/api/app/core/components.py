"""Worker components: SUPERDL_WORKER_COMPONENT picks which one a worker process runs as. A task
type names its component where its handler is registered (core/outbox.py), a scheduled job in
workers/jobs.py."""

from enum import StrEnum

from app.core.config import get_settings


class WorkerComponent(StrEnum):
    ALL = "all"
    CORE = "core"
    TENANT_MGR = "tenant-mgr"
    NODE_MGR = "node-mgr"
    PREWARM = "prewarm"
    IMAGE_OPS = "image-ops"


#: Components a deployment runs; ALL is one process serving every one of them.
SPLIT_COMPONENTS: tuple[WorkerComponent, ...] = tuple(
    c for c in WorkerComponent if c is not WorkerComponent.ALL
)


def served_components(component: WorkerComponent) -> tuple[str, ...]:
    """Component names the process answers for: ALL serves every split component."""
    if component is WorkerComponent.ALL:
        return tuple(c.value for c in SPLIT_COMPONENTS)
    return (component.value,)


def current_component() -> WorkerComponent:
    """Parse SUPERDL_WORKER_COMPONENT; default ALL, an invalid value refuses to start."""
    raw = get_settings().worker_component.strip() or "all"
    try:
        return WorkerComponent(raw)
    except ValueError:
        options = sorted(c.value for c in WorkerComponent)
        raise RuntimeError(
            f"unknown SUPERDL_WORKER_COMPONENT: {raw!r} (options: {options})"
        ) from None
