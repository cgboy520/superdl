"""The in-memory object store and the API server answer the same calls the same way. The real
case needs SUPERDL_TEST_KUBECONFIG."""

import asyncio
import os
import uuid
from collections.abc import AsyncIterator

import pytest
from kubernetes_asyncio import client

from app.core.k8s.kube import NAMESPACE, POD, SECRET, SERVICE, Kube, KubeError
from app.core.k8s.kube_memory import MemoryKube
from app.core.k8s.kube_real import RealKube
from tests.helpers import use_kubeconfig


@pytest.fixture(
    params=[
        pytest.param("memory", id="memory"),
        pytest.param("real", id="real", marks=pytest.mark.real_k8s),
    ]
)
async def kube(request: pytest.FixtureRequest) -> AsyncIterator[Kube]:
    if request.param == "memory":
        yield MemoryKube()
        return
    if not os.environ.get("SUPERDL_TEST_KUBECONFIG"):
        pytest.skip("SUPERDL_TEST_KUBECONFIG unset, skipping the real conformance")
    use_kubeconfig(os.environ["SUPERDL_TEST_KUBECONFIG"])
    real = RealKube(connect_timeout=5, read_timeout=30)
    yield real
    await real.close()


@pytest.fixture
async def ns(kube: Kube) -> AsyncIterator[str]:
    name = f"tenant-conf-{uuid.uuid4().hex[:8]}"
    await kube.apply(NAMESPACE, client.V1Namespace(metadata=client.V1ObjectMeta(name=name)))
    yield name
    await kube.delete(NAMESPACE, name)


def _secret(ns: str, data: dict[str, str], labels: dict[str, str] | None = None) -> client.V1Secret:
    return client.V1Secret(
        metadata=client.V1ObjectMeta(name="s", namespace=ns, labels=labels), string_data=data
    )


def _node_port_service(ns: str, name: str, node_port: int | None = None) -> client.V1Service:
    return client.V1Service(
        metadata=client.V1ObjectMeta(name=name, namespace=ns),
        spec=client.V1ServiceSpec(
            type="NodePort",
            selector={"app": "none"},
            ports=[client.V1ServicePort(name="ssh", port=22, target_port=22, node_port=node_port)],
        ),
    )


async def test_apply_converges_and_create_conflicts(kube: Kube, ns: str):
    """apply creates, then replaces the labels it owns and keeps the uid; create refuses an
    existing object."""
    first = await kube.apply(SECRET, _secret(ns, {"a": "1"}, {"x": "1"}))
    second = await kube.apply(SECRET, _secret(ns, {"a": "1"}, {"y": "2"}))
    assert second.metadata.uid == first.metadata.uid
    assert second.metadata.labels == {"y": "2"}
    with pytest.raises(KubeError) as exc:
        await kube.create(SECRET, _secret(ns, {}))
    assert exc.value.conflict


async def test_missing_objects(kube: Kube, ns: str):
    """get answers None, delete False and patch a 404 for what does not exist."""
    assert await kube.get(SECRET, "absent", ns) is None
    assert await kube.delete(SECRET, "absent", ns) is False
    with pytest.raises(KubeError) as exc:
        await kube.patch(SECRET, "absent", {"metadata": {"labels": {"a": "b"}}}, ns)
    assert exc.value.not_found


async def test_label_selectors(kube: Kube, ns: str):
    """Equality, inequality and existence selectors pick the same objects."""
    for name, labels in (("a", {"tier": "x", "mark": "1"}), ("b", {"tier": "y"})):
        secret = _secret(ns, {}, labels)
        secret.metadata.name = name
        await kube.apply(SECRET, secret)

    async def names(selector: str) -> list[str]:
        found = await kube.list(SECRET, namespace=ns, labels=selector)
        return sorted(s.metadata.name for s in found)

    assert await names("tier=x") == ["a"]
    assert await names("tier!=x,tier") == ["b"]
    assert await names("mark") == ["a"]


async def test_merge_patch_sets_and_removes(kube: Kube, ns: str):
    """A null in a merge patch removes the key."""
    await kube.apply(SECRET, _secret(ns, {}, {"a": "1", "b": "2"}))
    patched = await kube.patch(SECRET, "s", {"metadata": {"labels": {"a": None, "c": "3"}}}, ns)
    assert patched.metadata.labels == {"b": "2", "c": "3"}


async def test_node_port_is_allocated_kept_and_exclusive(kube: Kube, ns: str):
    """The server picks a free port, keeps it across applies and refuses a port in use."""
    first = await kube.apply(SERVICE, _node_port_service(ns, "a"))
    port = first.spec.ports[0].node_port
    assert port
    again = await kube.apply(SERVICE, _node_port_service(ns, "a"))
    assert again.spec.ports[0].node_port == port
    with pytest.raises(KubeError) as exc:
        await kube.apply(SERVICE, _node_port_service(ns, "b", port))
    assert exc.value.invalid and "already allocated" in exc.value.message


async def test_owned_objects_go_with_their_owner(kube: Kube, ns: str):
    """An object naming a Pod as owner is removed once the Pod is deleted."""
    pod = await kube.create(
        POD,
        client.V1Pod(
            metadata=client.V1ObjectMeta(name="owner", namespace=ns),
            spec=client.V1PodSpec(
                containers=[client.V1Container(name="c", image="registry.k8s.io/pause:3.10")],
                termination_grace_period_seconds=0,
            ),
        ),
    )
    owned = _secret(ns, {})
    owned.metadata.owner_references = [
        client.V1OwnerReference(api_version="v1", kind="Pod", name="owner", uid=pod.metadata.uid)
    ]
    await kube.apply(SECRET, owned)
    assert await kube.delete(POD, "owner", ns, grace_seconds=0)
    for _ in range(100):
        if await kube.get(SECRET, "s", ns) is None:
            return
        await asyncio.sleep(0.2)
    pytest.fail("the owned Secret outlived its Pod")
