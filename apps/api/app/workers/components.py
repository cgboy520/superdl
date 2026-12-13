"""Split outbox tasks by SUPERDL_WORKER_COMPONENT; scheduled-job ownership is in workers/jobs.py.

Every outbox task type must belong to one component; ALL handles every component's tasks.
"""

from enum import StrEnum

from app.core.config import get_settings


class WorkerComponent(StrEnum):
    ALL = "all"
    CORE = "core"
    TENANT_MGR = "tenant-mgr"
    NODE_MGR = "node-mgr"
    PREWARM = "prewarm"
    IMAGE_OPS = "image-ops"


COMPONENT_OUTBOX_TYPES: dict[WorkerComponent, frozenset[str]] = {
    WorkerComponent.CORE: frozenset({"notify.sms", "orgs.invite_notify"}),
    WorkerComponent.TENANT_MGR: frozenset(
        {
            "instance.create",
            "instance.start",
            "instance.stop",
            "instance.restart",
            "instance.release",
            "instance.disk_cleanup",
            "disk.provision",
            "disk.deprovision",
            "orgs.mount_check",
            "orgs.mount_sweep",
            "service.retire",
            "netgw.apply",
            "netgw.delete",
            "publicip.apply",
            "publicip.release",
        }
    ),
    WorkerComponent.NODE_MGR: frozenset(
        {"node.cordon", "node.decommission", "node.admit", "node.switch_pool", "node.mig_layout"}
    ),
    WorkerComponent.PREWARM: frozenset({"image.prewarm"}),
    WorkerComponent.IMAGE_OPS: frozenset({"image.import", "image.delete"}),
}


#: Components a deployment runs; ALL is one process serving every one of them.
SPLIT_COMPONENTS: tuple[WorkerComponent, ...] = tuple(
    c for c in WorkerComponent if c is not WorkerComponent.ALL
)

TASK_COMPONENT: dict[str, str] = {
    task_type: component.value
    for component, task_types in COMPONENT_OUTBOX_TYPES.items()
    for task_type in task_types
}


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


def outbox_types_for(component: WorkerComponent) -> frozenset[str] | None:
    """The component's outbox claim set; ALL returns None (no filter)."""
    if component is WorkerComponent.ALL:
        return None
    return COMPONENT_OUTBOX_TYPES[component]
