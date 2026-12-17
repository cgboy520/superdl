"""Kube kept in process memory: an object store with the API server behaviour the platform relies
on (uids and owner garbage collection, apply merge, claim protection, NodePort allocation, Pod
termination). Subclasses add the controllers a real cluster runs (app/core/k8s/fake.py)."""

import asyncio
import builtins
import copy
import re
from collections import deque
from collections.abc import AsyncGenerator, Callable, Mapping
from typing import Any, Literal

from app.core.k8s.kube import (
    NAMESPACE,
    PERSISTENT_VOLUME,
    PERSISTENT_VOLUME_CLAIM,
    POD,
    SERVICE,
    Kind,
    KubeError,
    Propagation,
    WatchEvent,
    WatchType,
    deleting,
    from_dict,
    to_dict,
)
from app.core.timeutil import now_utc

NODE_PORT_FIRST = 30000
NODE_PORT_LAST = 32767
HISTORY_EVENTS = 1000

Key = tuple[Kind, str | None, str]


_SNAKE = re.compile(r"(?<!^)(?=[A-Z])")


def _meta(obj: Any) -> Any:
    return obj["metadata"] if isinstance(obj, dict) else obj.metadata


def _get(meta: Any, key: str) -> Any:
    if isinstance(meta, dict):
        return meta.get(key)
    return getattr(meta, _SNAKE.sub("_", key).lower())


def _set(meta: Any, key: str, value: Any) -> None:
    if isinstance(meta, dict):
        if value is None:
            meta.pop(key, None)
        else:
            meta[key] = value
    else:
        setattr(meta, _SNAKE.sub("_", key).lower(), value)


def _matches_labels(labels: Mapping[str, str], selector: str | None) -> bool:
    for term in filter(None, (t.strip() for t in (selector or "").split(","))):
        if "!=" in term:
            key, value = term.split("!=", 1)
            if labels.get(key.strip()) == value.strip():
                return False
        elif "=" in term:
            key, value = term.replace("==", "=").split("=", 1)
            if labels.get(key.strip()) != value.strip():
                return False
        elif term.startswith("!"):
            if term[1:] in labels:
                return False
        elif term not in labels:
            return False
    return True


def _field(obj: Any, path: str) -> Any:
    value: Any = to_dict(obj)
    for part in path.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    return value


def _matches_fields(obj: Any, selector: str | None) -> bool:
    for term in filter(None, (t.strip() for t in (selector or "").split(","))):
        if "!=" in term:
            path, value = term.split("!=", 1)
            if str(_field(obj, path) or "") == value:
                return False
        else:
            path, value = term.replace("==", "=").split("=", 1)
            if str(_field(obj, path) or "") != value:
                return False
    return True


def _merge_patch(target: Any, patch: Any) -> Any:
    if not isinstance(patch, dict):
        return patch
    out = dict(target) if isinstance(target, dict) else {}
    for key, value in patch.items():
        if value is None:
            out.pop(key, None)
        else:
            out[key] = _merge_patch(out.get(key), value)
    return out


class MemoryKube:
    """Reads return copies; a stored object changes only through the interface or the helper
    methods below."""

    def __init__(self) -> None:
        self._objects: dict[Key, Any] = {}
        self._serial = 0
        self._subscribers: list[tuple[Kind, Callable[[Any], bool], asyncio.Queue[WatchEvent]]] = []
        #: Recent events as (serial, kind, event), replayed to a watch that names a version.
        self._history: deque[tuple[int, Kind, WatchEvent]] = deque(maxlen=HISTORY_EVENTS)
        #: instant = a deleted Pod disappears at once; manual = it stays terminating until
        #: finish_pod_delete (a forced delete always removes it).
        self.pod_termination: Literal["instant", "manual"] = "instant"
        self.git_version = "v1.36.2+rke2r1"
        self.pod_logs: dict[tuple[str, str], str] = {}

    # --- store ----------------------------------------------------------------------------

    def _next(self) -> str:
        self._serial += 1
        return str(self._serial)

    @staticmethod
    def _key(kind: Kind, obj: Any) -> Key:
        meta = _meta(obj)
        return kind, (_get(meta, "namespace") if kind.namespaced else None), _get(meta, "name")

    def _emit(self, type_: WatchType, kind: Kind, obj: Any) -> None:
        self._history.append((self._serial, kind, WatchEvent(type_, copy.deepcopy(obj))))
        for watched, accepts, queue in self._subscribers:
            if watched == kind and accepts(obj):
                queue.put_nowait(WatchEvent(type_, copy.deepcopy(obj)))

    def _store(self, kind: Kind, obj: Any, *, created: bool) -> Any:
        _set(_meta(obj), "resourceVersion", self._next())
        self._objects[self._key(kind, obj)] = obj
        self._emit("ADDED" if created else "MODIFIED", kind, obj)
        return obj

    def _remove(self, key: Key) -> None:
        obj = self._objects.pop(key, None)
        if obj is None:
            return
        kind = key[0]
        self._next()
        self._emit("DELETED", kind, obj)
        self._removed(kind, obj)
        uid = _get(_meta(obj), "uid")
        for other_key, other in list(self._objects.items()):
            owners = _get(_meta(other), "ownerReferences") or []
            if any(_get(o, "uid") == uid for o in owners) and other_key in self._objects:
                self._remove(other_key)
        self._reap()

    def _reap(self) -> None:
        """Claims and volumes whose deletion waited for their last user."""
        for key, obj in list(self._objects.items()):
            if (
                key[0] in (PERSISTENT_VOLUME_CLAIM, PERSISTENT_VOLUME)
                and key in self._objects
                and deleting(obj)
                and not self._protected(key[0], obj)
            ):
                self._remove(key)

    def _claim_in_use(self, namespace: str | None, claim: str) -> bool:
        for (kind, ns, _name), pod in self._objects.items():
            if kind != POD or ns != namespace:
                continue
            for volume in pod.spec.volumes or []:
                source = volume.persistent_volume_claim
                if source is not None and source.claim_name == claim:
                    return True
        return False

    def _protected(self, kind: Kind, obj: Any) -> bool:
        if kind == PERSISTENT_VOLUME_CLAIM:
            return self._claim_in_use(obj.metadata.namespace, obj.metadata.name)
        if kind == PERSISTENT_VOLUME:
            ref = obj.spec.claim_ref
            return ref is not None and (
                (PERSISTENT_VOLUME_CLAIM, ref.namespace, ref.name) in self._objects
            )
        return False

    def _require_namespace(self, kind: Kind, obj: Any) -> None:
        namespace = _get(_meta(obj), "namespace")
        if kind.namespaced and (NAMESPACE, None, namespace) not in self._objects:
            raise KubeError(404, "NotFound", f'namespaces "{namespace}" not found')

    def _allocate_node_ports(self, service: Any, previous: Any | None) -> None:
        if service.spec.type not in ("NodePort", "LoadBalancer"):
            return
        own_key = self._key(SERVICE, service)
        taken = {
            port.node_port
            for key, other in self._objects.items()
            if key[0] == SERVICE and key != own_key
            for port in other.spec.ports or []
            if port.node_port
        }
        kept = (
            {(p.name, p.port): p.node_port for p in (previous.spec.ports or [])} if previous else {}
        )
        allocates = service.spec.type == "NodePort" or (
            service.spec.allocate_load_balancer_node_ports is not False
        )
        for port in service.spec.ports or []:
            if port.node_port:
                if port.node_port in taken:
                    raise KubeError(
                        422, "Invalid", f"provided port is already allocated: {port.node_port}"
                    )
            elif kept.get((port.name, port.port)):
                port.node_port = kept[(port.name, port.port)]
            elif allocates:
                port.node_port = next(
                    p for p in range(NODE_PORT_FIRST, NODE_PORT_LAST + 1) if p not in taken
                )
            if port.node_port:
                taken.add(port.node_port)

    # --- hooks for the simulated controllers ------------------------------------------------

    def _admitted(self, kind: Kind, obj: Any, previous: Any | None) -> None:
        """Called with the object about to be stored (previous = the stored one on an update)."""
        del kind, obj, previous

    def _removed(self, kind: Kind, obj: Any) -> None:
        """Called after an object left the store."""
        del kind, obj

    # --- Kube -----------------------------------------------------------------------------

    def _write(self, kind: Kind, obj: Any, previous: Any | None) -> Any:
        new: Any = copy.deepcopy(obj)
        meta = _meta(new)
        if previous is None:
            self._require_namespace(kind, new)
            _set(meta, "uid", f"uid-{self._next()}")
            _set(meta, "creationTimestamp", now_utc())
        else:
            for key in ("uid", "creationTimestamp", "deletionTimestamp"):
                _set(meta, key, _get(_meta(previous), key))
            if kind.model is not None:
                self._keep_server_fields(kind, new, previous)
        if kind == SERVICE:
            self._allocate_node_ports(new, previous)
        self._admitted(kind, new, previous)
        return copy.deepcopy(self._store(kind, new, created=previous is None))

    @staticmethod
    def _keep_server_fields(kind: Kind, new: Any, previous: Any) -> None:
        """What an apply leaves to the server: the status and the allocated cluster IP."""
        if getattr(new, "status", None) is None and hasattr(previous, "status"):
            new.status = previous.status
        if kind == SERVICE and new.spec.cluster_ip is None:
            new.spec.cluster_ip = previous.spec.cluster_ip

    async def apply(self, kind: Kind, obj: Any) -> Any:
        previous = self._objects.get(self._key(kind, obj))
        if previous is not None and kind == POD:
            merged = copy.deepcopy(previous)
            merged.metadata.labels = copy.deepcopy(obj.metadata.labels)
            merged.metadata.annotations = copy.deepcopy(obj.metadata.annotations)
            return copy.deepcopy(self._store(kind, merged, created=False))
        return self._write(kind, obj, previous)

    async def create(self, kind: Kind, obj: Any) -> Any:
        key = self._key(kind, obj)
        if key in self._objects:
            raise KubeError(409, "AlreadyExists", f'{kind.plural} "{key[2]}" already exists')
        return self._write(kind, obj, None)

    async def get(self, kind: Kind, name: str, namespace: str | None = None) -> Any:
        return copy.deepcopy(
            self._objects.get((kind, namespace if kind.namespaced else None, name))
        )

    async def list(
        self,
        kind: Kind,
        *,
        namespace: str | None = None,
        labels: str | None = None,
        fields: str | None = None,
    ) -> list[Any]:
        return [
            copy.deepcopy(obj)
            for (k, ns, _name), obj in self._objects.items()
            if k == kind
            and (namespace is None or ns == namespace)
            and _matches_labels(_get(_meta(obj), "labels") or {}, labels)
            and _matches_fields(obj, fields)
        ]

    async def delete(
        self,
        kind: Kind,
        name: str,
        namespace: str | None = None,
        *,
        grace_seconds: int | None = None,
        propagation: Propagation | None = None,  # noqa: ARG002
    ) -> bool:
        key: Key = (kind, namespace if kind.namespaced else None, name)
        obj = self._objects.get(key)
        if obj is None:
            return False
        waits = self._protected(kind, obj) or (
            kind == POD and self.pod_termination == "manual" and grace_seconds != 0
        )
        if not waits:
            self._remove(key)
            return True
        if not deleting(obj):
            _set(_meta(obj), "deletionTimestamp", now_utc())
            self._terminating(kind, obj)
            self._store(kind, obj, created=False)
        return True

    def _terminating(self, kind: Kind, obj: Any) -> None:
        """Called when an object starts waiting for its deletion."""
        del kind, obj

    async def patch(
        self,
        kind: Kind,
        name: str,
        body: Mapping[str, Any],
        namespace: str | None = None,
        *,
        subresource: Literal["status"] | None = None,
    ) -> Any:
        key: Key = (kind, namespace if kind.namespaced else None, name)
        previous = self._objects.get(key)
        if previous is None:
            raise KubeError(404, "NotFound", f'{kind.plural} "{name}" not found')
        change = {"status": body.get("status")} if subresource == "status" else dict(body)
        merged = from_dict(kind, _merge_patch(to_dict(previous), change))
        meta = _meta(merged)
        for field in ("uid", "creationTimestamp", "deletionTimestamp"):
            _set(meta, field, _get(_meta(previous), field))
        if kind == SERVICE:
            self._allocate_node_ports(merged, previous)
        self._admitted(kind, merged, previous)
        return copy.deepcopy(self._store(kind, merged, created=False))

    async def watch(
        self,
        kind: Kind,
        *,
        namespace: str | None = None,
        labels: str | None = None,
        resource_version: str | None = None,
    ) -> AsyncGenerator[WatchEvent]:
        def accepts(obj: Any) -> bool:
            meta = _meta(obj)
            return (namespace is None or _get(meta, "namespace") == namespace) and _matches_labels(
                _get(meta, "labels") or {}, labels
            )

        queue: asyncio.Queue[WatchEvent] = asyncio.Queue()
        if resource_version is not None:
            since = int(resource_version)
            dropped = len(self._history) == self._history.maxlen
            if dropped and since < self._history[0][0] - 1:
                raise KubeError(410, "Expired", f"too old resource version: {resource_version}")
            for serial, past_kind, event in self._history:
                if serial > since and past_kind == kind and accepts(event.obj):
                    queue.put_nowait(event)
        entry = (kind, accepts, queue)
        self._subscribers.append(entry)
        try:
            while True:
                yield await queue.get()
        finally:
            self._subscribers.remove(entry)

    async def resource_version(self, kind: Kind) -> str:
        del kind
        return str(self._serial)

    async def pod_log(
        self,
        namespace: str,
        name: str,
        *,
        container: str | None = None,
        tail_lines: int,
        timestamps: bool = False,
    ) -> str:
        del container, timestamps
        if (POD, namespace, name) not in self._objects:
            raise KubeError(404, "NotFound", f'pods "{name}" not found')
        lines = self.pod_logs.get((namespace, name), "").splitlines()
        return "\n".join(lines[-tail_lines:])

    async def version(self) -> str:
        return self.git_version

    # --- direct access for simulated controllers and tests ----------------------------------

    def peek(self, kind: Kind, name: str, namespace: str | None = None) -> Any:
        """The stored object itself (not a copy), None when absent; call touch after changing
        it."""
        return self._objects.get((kind, namespace if kind.namespaced else None, name))

    def objects(self, kind: Kind, namespace: str | None = None) -> builtins.list[Any]:
        """The stored objects of a kind (not copies)."""
        return [
            obj
            for (k, ns, _name), obj in self._objects.items()
            if k == kind and (namespace is None or ns == namespace)
        ]

    def touch(self, kind: Kind, obj: Any) -> None:
        """Publish a change made to a stored object."""
        self._store(kind, obj, created=False)

    def put(self, kind: Kind, obj: Any) -> Any:
        """Store an object as the cluster itself would (no namespace check, no controllers)."""
        new = copy.deepcopy(obj)
        key = self._key(kind, new)
        created = key not in self._objects
        if _get(_meta(new), "uid") is None:
            _set(_meta(new), "uid", f"uid-{self._next()}")
        return self._store(kind, new, created=created)

    def drop(self, kind: Kind, name: str, namespace: str | None = None) -> None:
        """Remove an object at once, whatever protects it (its dependents go with it)."""
        self._remove((kind, namespace if kind.namespaced else None, name))

    def finish_pod_delete(self, namespace: str, name: str) -> None:
        """Let a terminating Pod go (manual termination)."""
        self._remove((POD, namespace, name))
