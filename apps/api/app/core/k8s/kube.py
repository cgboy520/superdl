"""Generic Kubernetes access: one narrow interface (apply / create / get / list / delete / patch /
watch) over typed models, with custom resources as plain dicts. RealKube talks to the API server,
MemoryKube keeps the objects in process (dev and tests)."""

import json
from collections.abc import AsyncGenerator, Mapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from kubernetes_asyncio import client

FIELD_MANAGER = "superdl"

Propagation = Literal["Background", "Foreground", "Orphan"]
WatchType = Literal["ADDED", "MODIFIED", "DELETED"]


@dataclass(frozen=True)
class Kind:
    """One API resource. model is the client model class name; None marks a custom resource,
    which travels as a dict."""

    group: str
    version: str
    kind: str
    plural: str
    namespaced: bool = True
    model: str | None = None

    @property
    def api_version(self) -> str:
        return f"{self.group}/{self.version}" if self.group else self.version

    def path(self, namespace: str | None = None, name: str | None = None) -> str:
        base = f"/apis/{self.group}/{self.version}" if self.group else f"/api/{self.version}"
        if self.namespaced and namespace is not None:
            base += f"/namespaces/{namespace}"
        base += f"/{self.plural}"
        return f"{base}/{name}" if name is not None else base


NAMESPACE = Kind("", "v1", "Namespace", "namespaces", namespaced=False, model="V1Namespace")
NODE = Kind("", "v1", "Node", "nodes", namespaced=False, model="V1Node")
POD = Kind("", "v1", "Pod", "pods", model="V1Pod")
SERVICE = Kind("", "v1", "Service", "services", model="V1Service")
SECRET = Kind("", "v1", "Secret", "secrets", model="V1Secret")
CONFIG_MAP = Kind("", "v1", "ConfigMap", "configmaps", model="V1ConfigMap")
EVENT = Kind("", "v1", "Event", "events", model="CoreV1Event")
PERSISTENT_VOLUME = Kind(
    "", "v1", "PersistentVolume", "persistentvolumes", namespaced=False, model="V1PersistentVolume"
)
PERSISTENT_VOLUME_CLAIM = Kind(
    "", "v1", "PersistentVolumeClaim", "persistentvolumeclaims", model="V1PersistentVolumeClaim"
)
RESOURCE_QUOTA = Kind("", "v1", "ResourceQuota", "resourcequotas", model="V1ResourceQuota")
LIMIT_RANGE = Kind("", "v1", "LimitRange", "limitranges", model="V1LimitRange")
NETWORK_POLICY = Kind(
    "networking.k8s.io", "v1", "NetworkPolicy", "networkpolicies", model="V1NetworkPolicy"
)
ROLE = Kind("rbac.authorization.k8s.io", "v1", "Role", "roles", model="V1Role")
ROLE_BINDING = Kind(
    "rbac.authorization.k8s.io", "v1", "RoleBinding", "rolebindings", model="V1RoleBinding"
)
JOB = Kind("batch", "v1", "Job", "jobs", model="V1Job")
DEPLOYMENT = Kind("apps", "v1", "Deployment", "deployments", model="V1Deployment")
DAEMON_SET = Kind("apps", "v1", "DaemonSet", "daemonsets", model="V1DaemonSet")
STATEFUL_SET = Kind("apps", "v1", "StatefulSet", "statefulsets", model="V1StatefulSet")
RUNTIME_CLASS = Kind(
    "node.k8s.io", "v1", "RuntimeClass", "runtimeclasses", namespaced=False, model="V1RuntimeClass"
)
CSI_DRIVER = Kind(
    "storage.k8s.io", "v1", "CSIDriver", "csidrivers", namespaced=False, model="V1CSIDriver"
)
HTTP_ROUTE = Kind("gateway.networking.k8s.io", "v1", "HTTPRoute", "httproutes")
GATEWAY = Kind("gateway.networking.k8s.io", "v1", "Gateway", "gateways")
NETWORK_ATTACHMENT = Kind(
    "k8s.cni.cncf.io", "v1", "NetworkAttachmentDefinition", "network-attachment-definitions"
)
CILIUM_NETWORK_POLICY = Kind("cilium.io", "v2", "CiliumNetworkPolicy", "ciliumnetworkpolicies")
EGRESS_GATEWAY_POLICY = Kind(
    "cilium.io", "v2", "CiliumEgressGatewayPolicy", "ciliumegressgatewaypolicies", namespaced=False
)
CERTIFICATE = Kind("cert-manager.io", "v1", "Certificate", "certificates")
ADMISSION_POLICY = Kind(
    "admissionregistration.k8s.io",
    "v1",
    "ValidatingAdmissionPolicy",
    "validatingadmissionpolicies",
    namespaced=False,
)
ADMISSION_BINDING = Kind(
    "admissionregistration.k8s.io",
    "v1",
    "ValidatingAdmissionPolicyBinding",
    "validatingadmissionpolicybindings",
    namespaced=False,
)


class KubeError(Exception):
    """A failed API call. status is the HTTP status (0 = no response: connection or timeout)."""

    def __init__(self, status: int, reason: str = "", message: str = "") -> None:
        super().__init__(f"kubernetes api {status} {reason}: {message}".strip())
        self.status = status
        self.reason = reason
        self.message = message

    @property
    def not_found(self) -> bool:
        return self.status == 404

    @property
    def conflict(self) -> bool:
        return self.status == 409

    @property
    def invalid(self) -> bool:
        return self.status == 422


@dataclass(frozen=True)
class WatchEvent:
    type: WatchType
    obj: Any


class Kube(Protocol):
    """Typed kinds take and return client models, custom kinds dicts. Selectors use the API
    server's string syntax."""

    async def apply(self, kind: Kind, obj: Any) -> Any:
        """Server-side apply as FIELD_MANAGER, taking over conflicting fields: creates the object
        or makes the fields this manager owns match obj."""
        ...

    async def create(self, kind: Kind, obj: Any) -> Any:
        """Create; KubeError.conflict when the object exists."""
        ...

    async def get(self, kind: Kind, name: str, namespace: str | None = None) -> Any:
        """The object, None when it does not exist."""
        ...

    async def list(
        self,
        kind: Kind,
        *,
        namespace: str | None = None,
        labels: str | None = None,
        fields: str | None = None,
    ) -> list[Any]:
        """Every matching object (all namespaces when namespace is None), paginated inside."""
        ...

    async def delete(
        self,
        kind: Kind,
        name: str,
        namespace: str | None = None,
        *,
        grace_seconds: int | None = None,
        propagation: Propagation | None = None,
    ) -> bool:
        """Request deletion; False when the object does not exist."""
        ...

    async def patch(
        self,
        kind: Kind,
        name: str,
        body: Mapping[str, Any],
        namespace: str | None = None,
        *,
        subresource: Literal["status"] | None = None,
    ) -> Any:
        """JSON merge patch (a null value removes the key); KubeError.not_found when absent."""
        ...

    def watch(
        self,
        kind: Kind,
        *,
        namespace: str | None = None,
        labels: str | None = None,
        resource_version: str | None = None,
    ) -> AsyncGenerator[WatchEvent]:
        """Changes after resource_version (from now on when None), until the server closes the
        stream; the caller watches again from version_of of the last event. KubeError 410 = the
        version is too old: read resource_version again and reconcile from a list."""
        ...

    async def resource_version(self, kind: Kind) -> str:
        """The collection's current version: a list read after it sees at least that state, and
        a watch from it misses nothing since."""
        ...

    async def version(self) -> str:
        """gitVersion of the API server."""
        ...


def name_of(obj: Any) -> str:
    return _meta(obj, "name") or ""


def namespace_of(obj: Any) -> str | None:
    return _meta(obj, "namespace")


def labels_of(obj: Any) -> dict[str, str]:
    return dict(_meta(obj, "labels") or {})


def annotations_of(obj: Any) -> dict[str, str]:
    return dict(_meta(obj, "annotations") or {})


def deleting(obj: Any) -> bool:
    """Deletion was requested and the object still exists."""
    key = "deletionTimestamp" if isinstance(obj, dict) else "deletion_timestamp"
    return _meta(obj, key) is not None


def _meta(obj: Any, key: str) -> Any:
    if isinstance(obj, dict):
        return (obj.get("metadata") or {}).get(key)
    meta = getattr(obj, "metadata", None)
    return getattr(meta, key, None) if meta is not None else None


def version_of(obj: Any) -> str | None:
    key = "resourceVersion" if isinstance(obj, dict) else "resource_version"
    return _meta(obj, key)


def selector(labels: Mapping[str, str | None]) -> str:
    """Label selector string; a None value selects on the key's existence."""
    return ",".join(k if v is None else f"{k}={v}" for k, v in labels.items())


class _Payload:
    """What ApiClient.deserialize reads a model from."""

    def __init__(self, obj: Any) -> None:
        self.data = json.dumps(obj)


#: (De)serialises models without a transport.
_codec: Any = object.__new__(client.ApiClient)


def to_dict(obj: Any) -> dict[str, Any]:
    """Wire form of a model (camelCase keys, unset fields left out); dicts pass through."""
    return obj if isinstance(obj, dict) else _codec.sanitize_for_serialization(obj)


def from_dict(kind: Kind, data: dict[str, Any]) -> Any:
    """The model of a wire-form dict; custom kinds stay dicts."""
    return _codec.deserialize(_Payload(data), kind.model) if kind.model else data
