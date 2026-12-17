"""Instance state machine: the running↔non-running edges are the billing edges; status changes go
only through service.transition()."""

from app.core.errors import AppError, ErrorCode

CREATING = "creating"
RUNNING = "running"
STOPPING = "stopping"
STOPPED = "stopped"
STARTING = "starting"
FROZEN = "frozen"
RELEASING = "releasing"
RELEASED = "released"
FAILED = "failed"

REASON_PREEMPTED = "preempted"
#: A stop the user asked for in order to start again: reaching stopped continues into starting.
REASON_RESTART = "restart"

#: Metadata of a creating / starting → failed event: the node that could not start the Pod.
META_FAILED_NODE = "node"
#: Event metadata only operators read.
OPERATOR_EVENT_KEYS = frozenset({META_FAILED_NODE})

#: Statuses in which the instance's Pod lives (or is going away) on a node.
POD_STATUSES: tuple[str, ...] = (CREATING, STARTING, RUNNING, STOPPING, RELEASING)

TRANSITIONS: dict[str, frozenset[str]] = {
    CREATING: frozenset({RUNNING, FAILED, RELEASING}),
    RUNNING: frozenset({STOPPING, FAILED}),
    STOPPING: frozenset({STOPPED, RELEASING}),
    STOPPED: frozenset({STARTING, FROZEN, RELEASING}),
    STARTING: frozenset({RUNNING, FAILED}),
    FROZEN: frozenset({STOPPED, RELEASING}),
    FAILED: frozenset({STOPPED, RELEASING}),
    RELEASING: frozenset({RELEASED}),
}


def validate_transition(from_status: str, to_status: str) -> None:
    allowed = TRANSITIONS.get(from_status, frozenset())
    if to_status not in allowed:
        raise AppError(
            ErrorCode.INSTANCE_INVALID_TRANSITION,
            key="orchestrator.invalidTransition",
            params={"from": from_status},
            detail={"from": from_status, "to": to_status},
        )
