"""The in-memory object store behaves like the API server where the platform depends on it."""

import asyncio

import pytest
from kubernetes_asyncio import client

from app.core.k8s.kube import (
    HTTP_ROUTE,
    NAMESPACE,
    PERSISTENT_VOLUME,
    PERSISTENT_VOLUME_CLAIM,
    POD,
    SECRET,
    SERVICE,
    KubeError,
    deleting,
)
from app.core.k8s.kube_memory import MemoryKube

NS = "tenant-1"


def _pod(name: str = "p1", *, claim: str | None = None, labels: dict | None = None) -> client.V1Pod:
    volumes = (
        [
            client.V1Volume(
                name="v",
                persistent_volume_claim=client.V1PersistentVolumeClaimVolumeSource(
                    claim_name=claim
                ),
            )
        ]
        if claim
        else None
    )
    return client.V1Pod(
        metadata=client.V1ObjectMeta(name=name, namespace=NS, labels=labels),
        spec=client.V1PodSpec(
            containers=[client.V1Container(name="c", image="i")], volumes=volumes
        ),
    )


def _service(name: str, *, node_port: int | None = None) -> client.V1Service:
    return client.V1Service(
        metadata=client.V1ObjectMeta(name=name, namespace=NS),
        spec=client.V1ServiceSpec(
            type="NodePort",
            ports=[client.V1ServicePort(name="ssh", port=22, node_port=node_port)],
        ),
    )


@pytest.fixture
async def kube() -> MemoryKube:
    store = MemoryKube()
    await store.apply(NAMESPACE, client.V1Namespace(metadata=client.V1ObjectMeta(name=NS)))
    return store


async def test_namespaced_writes_need_the_namespace():
    """A write into a namespace nobody created must fail as it does on a cluster."""
    with pytest.raises(KubeError) as exc:
        await MemoryKube().create(POD, _pod())
    assert exc.value.not_found


async def test_create_conflicts_and_apply_converges(kube: MemoryKube):
    """create refuses an existing object; apply replaces what it owns and keeps the uid."""
    secret = client.V1Secret(
        metadata=client.V1ObjectMeta(name="s", namespace=NS), string_data={"a": "1"}
    )
    first = await kube.create(SECRET, secret)
    with pytest.raises(KubeError) as exc:
        await kube.create(SECRET, secret)
    assert exc.value.conflict
    secret.string_data = {"b": "2"}
    second = await kube.apply(SECRET, secret)
    assert second.string_data == {"b": "2"}
    assert second.metadata.uid == first.metadata.uid


async def test_reads_are_copies(kube: MemoryKube):
    """Changing a returned object must not change the store."""
    await kube.create(POD, _pod(labels={"a": "1"}))
    got = await kube.get(POD, "p1", NS)
    got.metadata.labels["a"] = "changed"
    assert (await kube.get(POD, "p1", NS)).metadata.labels == {"a": "1"}


async def test_list_selectors(kube: MemoryKube):
    """Label and field selectors filter as the API server does."""
    await kube.create(POD, _pod("a", labels={"superdl.io/managed": "true", "tier": "x"}))
    await kube.create(POD, _pod("b", labels={"tier": "y"}))
    kube.peek(POD, "b", NS).status = client.V1PodStatus(phase="Failed")

    async def names(**kwargs: str) -> list[str]:
        return [p.metadata.name for p in await kube.list(POD, **kwargs)]

    assert await names(labels="superdl.io/managed") == ["a"]
    assert await names(labels="tier=y") == ["b"]
    assert await names(labels="tier!=y") == ["a"]
    assert await names(fields="status.phase!=Failed") == ["a"]
    assert await names(namespace="other") == []


async def test_owned_objects_go_with_their_owner(kube: MemoryKube):
    """Deleting a Pod removes the objects that name it as owner."""
    pod = await kube.create(POD, _pod())
    owner = client.V1OwnerReference(
        api_version="v1", kind="Pod", name="p1", uid=pod.metadata.uid, controller=True
    )
    await kube.apply(
        SERVICE,
        client.V1Service(
            metadata=client.V1ObjectMeta(name="svc", namespace=NS, owner_references=[owner]),
            spec=client.V1ServiceSpec(ports=[client.V1ServicePort(port=80)]),
        ),
    )
    await kube.apply(
        HTTP_ROUTE,
        {
            "metadata": {
                "name": "r",
                "namespace": NS,
                "ownerReferences": [{"kind": "Pod", "name": "p1", "uid": pod.metadata.uid}],
            }
        },
    )
    assert await kube.delete(POD, "p1", NS)
    assert await kube.get(SERVICE, "svc", NS) is None
    assert await kube.get(HTTP_ROUTE, "r", NS) is None
    assert not await kube.delete(POD, "p1", NS)


async def test_claim_in_use_waits_for_its_pod(kube: MemoryKube):
    """A claim mounted by a Pod only terminates; it and its volume go once the Pod is gone."""
    await kube.apply(
        PERSISTENT_VOLUME,
        client.V1PersistentVolume(
            metadata=client.V1ObjectMeta(name="pv"),
            spec=client.V1PersistentVolumeSpec(
                claim_ref=client.V1ObjectReference(namespace=NS, name="claim")
            ),
        ),
    )
    await kube.apply(
        PERSISTENT_VOLUME_CLAIM,
        client.V1PersistentVolumeClaim(metadata=client.V1ObjectMeta(name="claim", namespace=NS)),
    )
    await kube.create(POD, _pod(claim="claim"))
    await kube.delete(PERSISTENT_VOLUME_CLAIM, "claim", NS)
    await kube.delete(PERSISTENT_VOLUME, "pv")
    assert deleting(await kube.get(PERSISTENT_VOLUME_CLAIM, "claim", NS))
    assert deleting(await kube.get(PERSISTENT_VOLUME, "pv"))
    await kube.delete(POD, "p1", NS)
    assert await kube.get(PERSISTENT_VOLUME_CLAIM, "claim", NS) is None
    assert await kube.get(PERSISTENT_VOLUME, "pv") is None


async def test_node_ports_are_allocated_kept_and_exclusive(kube: MemoryKube):
    """The server picks a free port, keeps it across applies and refuses a port in use."""
    first = await kube.apply(SERVICE, _service("a"))
    port = first.spec.ports[0].node_port
    assert port is not None
    assert (await kube.apply(SERVICE, _service("a"))).spec.ports[0].node_port == port
    assert (await kube.apply(SERVICE, _service("b"))).spec.ports[0].node_port != port
    with pytest.raises(KubeError) as exc:
        await kube.apply(SERVICE, _service("c", node_port=port))
    assert exc.value.invalid and "already allocated" in exc.value.message


async def test_manual_pod_termination(kube: MemoryKube):
    """With manual termination a deleted Pod stays terminating; a forced delete removes it."""
    kube.pod_termination = "manual"
    await kube.create(POD, _pod("a"))
    await kube.create(POD, _pod("b"))
    await kube.delete(POD, "a", NS)
    assert deleting(await kube.get(POD, "a", NS))
    kube.finish_pod_delete(NS, "a")
    assert await kube.get(POD, "a", NS) is None
    await kube.delete(POD, "b", NS, grace_seconds=0)
    assert await kube.get(POD, "b", NS) is None


async def test_merge_patch_and_status_subresource(kube: MemoryKube):
    """A merge patch sets and removes keys; the status subresource touches the status only."""
    await kube.apply(
        NAMESPACE,
        client.V1Namespace(metadata=client.V1ObjectMeta(name="n2", labels={"a": "1", "b": "2"})),
    )
    patched = await kube.patch(NAMESPACE, "n2", {"metadata": {"labels": {"a": None, "c": "3"}}})
    assert patched.metadata.labels == {"b": "2", "c": "3"}
    await kube.apply(SERVICE, _service("lb"))
    status = {"status": {"loadBalancer": {"ingress": [{"ip": "203.0.113.9"}]}}, "spec": {"x": 1}}
    out = await kube.patch(SERVICE, "lb", status, NS, subresource="status")
    assert out.status.load_balancer.ingress[0].ip == "203.0.113.9"
    assert out.spec.type == "NodePort"
    with pytest.raises(KubeError) as exc:
        await kube.patch(NAMESPACE, "missing", {})
    assert exc.value.not_found


async def test_watch_reports_changes(kube: MemoryKube):
    """A watcher sees creation, change and deletion of matching objects only."""
    events = kube.watch(POD, labels="superdl.io/managed")

    async def take() -> tuple[str, str]:
        event = await asyncio.wait_for(anext(events), timeout=2)
        return event.type, event.obj.metadata.name

    pending = asyncio.ensure_future(take())
    await asyncio.sleep(0)
    await kube.create(POD, _pod("other"))
    await kube.create(POD, _pod("mine", labels={"superdl.io/managed": "true"}))
    assert await pending == ("ADDED", "mine")
    kube.touch(POD, kube.peek(POD, "mine", NS))
    assert await take() == ("MODIFIED", "mine")
    await kube.delete(POD, "mine", NS)
    assert await take() == ("DELETED", "mine")
    await events.aclose()


async def test_watch_from_a_version_replays_what_happened_since(kube: MemoryKube):
    """A watch that names a version must deliver the changes made between that read and the
    stream, including a deletion; otherwise a reconnect loses events."""
    await kube.create(POD, _pod("before"))
    version = await kube.resource_version(POD)
    await kube.create(POD, _pod("after"))
    await kube.delete(POD, "before", NS)
    events = kube.watch(POD, resource_version=version)
    seen = [await asyncio.wait_for(anext(events), timeout=2) for _ in range(2)]
    assert [(e.type, e.obj.metadata.name) for e in seen] == [
        ("ADDED", "after"),
        ("DELETED", "before"),
    ]
    await events.aclose()


async def test_watch_from_a_forgotten_version_expires(kube: MemoryKube, monkeypatch):
    """A version older than the kept history must fail with 410 so the caller lists again."""
    from collections import deque

    monkeypatch.setattr(kube, "_history", deque(maxlen=2))
    version = await kube.resource_version(POD)
    for name in ("a", "b", "c"):
        await kube.create(POD, _pod(name))
    with pytest.raises(KubeError) as exc:
        await anext(kube.watch(POD, resource_version=version))
    assert exc.value.status == 410
