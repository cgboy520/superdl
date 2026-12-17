"""R9 fabric: settings, the NetworkAttachmentDefinition, account / address allocation and
reclaim, and the Pod spec of an instance on the fabric."""

import dataclasses
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
import yaml
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.k8s.base import (
    FABRIC_NAD_NAME,
    FABRIC_SETUP_CONTAINER,
    FABRIC_VM_NAD_NAME,
    KATA_RUNTIME_CLASS,
    NAD_RESOURCE_ANNOTATION,
    POD_NETWORKS_ANNOTATION,
    FabricAttach,
    FabricNetwork,
    FabricSetup,
    fabric_nad_body,
    fabric_nad_config,
)
from app.modules.fabric import service as fabric_service
from app.modules.fabric.models import FabricAccount, FabricAddress
from app.modules.fabric.patrol import fabric_patrol
from app.modules.orchestrator.models import Instance
from app.modules.orchestrator.podspec import build_pod_spec
from tests.helpers import gpu_spec, make_instance, provision_running, seed_node_spec

_NET = FabricNetwork(
    namespace="tenant-7",
    vlan=2003,
    vlan_qos=3,
    max_tx_mbps=50000,
    mtu=9000,
    vf_resource="nvidia.com/roce_vf",
)


_VM_NET = FabricNetwork(
    namespace="tenant-7",
    vlan=2003,
    vlan_qos=3,
    max_tx_mbps=50000,
    mtu=9000,
    vf_resource="superdl.io/net-pci",
    vm=True,
)
_NETGW = "registry.example/superdl/superdl-netgw@sha256:" + "a" * 64


def _settings(**overrides: object) -> Settings:
    """Settings from the process environment plus overrides (dict form, as elsewhere in tests)."""
    kwargs: dict[str, object] = dict(overrides)
    return Settings(**kwargs)  # type: ignore[arg-type]


@pytest.fixture
def fabric_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("SUPERDL_FABRIC_ENABLED", "true")
    monkeypatch.setenv("SUPERDL_FABRIC_USER_IDS", "1,2")
    get_settings.cache_clear()
    yield
    monkeypatch.delenv("SUPERDL_FABRIC_ENABLED")
    monkeypatch.delenv("SUPERDL_FABRIC_USER_IDS")
    get_settings.cache_clear()


@pytest.fixture
def kata_fabric_on(monkeypatch: pytest.MonkeyPatch, fabric_on: None) -> Iterator[None]:
    monkeypatch.setenv("SUPERDL_FABRIC_POOLS", "hami,kata")
    monkeypatch.setenv("SUPERDL_NETGW_IMAGE", _NETGW)
    get_settings.cache_clear()
    yield
    monkeypatch.delenv("SUPERDL_FABRIC_POOLS")
    monkeypatch.delenv("SUPERDL_NETGW_IMAGE")
    get_settings.cache_clear()


class TestSettings:
    def test_defaults_are_off_and_valid(self):
        s = _settings()
        assert s.fabric_enabled is False
        assert s.parsed_fabric_pools() == ("hami",)
        assert s.parsed_fabric_user_ids() == frozenset()
        assert s.parsed_fabric_node_label() == ("superdl.io/fabric", "roce")
        assert s.parsed_fabric_vm_node_label() == ("superdl.io/fabric", "roce-vm")
        assert s.fabric_vm_vf_resource == "superdl.io/net-pci"

    def test_kata_on_the_fabric_needs_the_setup_image(self):
        with pytest.raises(ValidationError, match="netgw_image"):
            _settings(fabric_enabled=True, fabric_pools="hami,kata", netgw_image="")
        assert _settings(fabric_enabled=True, fabric_pools="hami,kata", netgw_image=_NETGW)

    def test_vlan_range_must_fit_the_subnet_pool(self):
        with pytest.raises(ValidationError, match="fewer /24"):
            _settings(
                fabric_subnet_pool="172.24.0.0/23", fabric_vlan_min=2001, fabric_vlan_max=2003
            )
        _settings(fabric_subnet_pool="172.24.0.0/23", fabric_vlan_min=2001, fabric_vlan_max=2002)

    def test_bad_values_are_refused(self):
        with pytest.raises(ValidationError, match="fabric_vlan_max"):
            _settings(fabric_vlan_min=3000, fabric_vlan_max=2001)
        with pytest.raises(ValidationError, match="KEY=VALUE"):
            _settings(fabric_node_label="superdl.io/fabric")
        with pytest.raises(ValidationError, match="not a user id"):
            _settings(fabric_user_ids="1,abc")
        with pytest.raises(ValidationError, match="/24 or larger"):
            _settings(
                fabric_subnet_pool="172.24.0.0/25", fabric_vlan_min=2001, fabric_vlan_max=2001
            )
        with pytest.raises(ValidationError, match="at least one pool"):
            _settings(fabric_enabled=True, fabric_pools=" , ")


class TestNetworkAttachmentDefinition:
    def test_config_chains_sriov_tuning_rdma(self):
        cfg = fabric_nad_config(_NET)
        assert [p["type"] for p in cfg["plugins"]] == ["sriov", "tuning", "rdma"]
        sriov = cfg["plugins"][0]
        assert sriov["vlan"] == 2003 and sriov["vlanQoS"] == 3
        assert sriov["spoofchk"] == "on" and sriov["trust"] == "off"
        assert sriov["max_tx_rate"] == 50000
        assert sriov["ipam"] == {"type": "static"} and sriov["capabilities"] == {"ips": True}
        assert cfg["plugins"][1]["mtu"] == 9000

    def test_body_names_the_vf_resource(self):
        body = fabric_nad_body(_NET)
        assert body["metadata"]["name"] == FABRIC_NAD_NAME
        assert body["metadata"]["namespace"] == "tenant-7"
        assert body["metadata"]["annotations"] == {NAD_RESOURCE_ANNOTATION: "nvidia.com/roce_vf"}
        assert json.loads(body["spec"]["config"]) == fabric_nad_config(_NET)

    def test_vm_form_programs_the_pf_side_only(self):
        """Fails when the Kata form tries IPAM / tuning / rdma on a vfio-pci VF (no netdev on the
        host) or loses the VLAN, priority, spoof check, trust or rate cap."""
        cfg = fabric_nad_config(_VM_NET)
        assert cfg["name"] == FABRIC_VM_NAD_NAME
        assert [p["type"] for p in cfg["plugins"]] == ["sriov"]
        sriov = cfg["plugins"][0]
        assert (sriov["vlan"], sriov["vlanQoS"], sriov["max_tx_rate"]) == (2003, 3, 50000)
        assert sriov["spoofchk"] == "on" and sriov["trust"] == "off"
        assert "ipam" not in sriov
        body = fabric_nad_body(_VM_NET)
        assert body["metadata"]["name"] == FABRIC_VM_NAD_NAME
        assert body["metadata"]["annotations"] == {NAD_RESOURCE_ANNOTATION: "superdl.io/net-pci"}


class TestEligibility:
    def test_off_by_default(self):
        assert not fabric_service.eligible(make_instance())

    @pytest.mark.usefixtures("fabric_on")
    def test_listed_account_gpu_instance_in_an_enabled_pool(self):
        assert fabric_service.eligible(make_instance(user_id=1))
        assert not fabric_service.eligible(make_instance(user_id=3))
        assert not fabric_service.eligible(make_instance(gpu_count=0))
        assert not fabric_service.eligible(make_instance(spec=gpu_spec("dedicated", "kata")))

    @pytest.mark.usefixtures("kata_fabric_on")
    def test_kata_pool_once_enabled(self):
        assert fabric_service.eligible(make_instance(spec=gpu_spec("dedicated", "kata")))

    @pytest.mark.usefixtures("fabric_on")
    def test_account_subnet_follows_the_vlan(self):
        assert str(fabric_service.account_subnet(2001)) == "172.24.0.0/24"
        assert str(fabric_service.account_subnet(2003)) == "172.24.2.0/24"
        with pytest.raises(ValueError, match="outside"):
            fabric_service.account_subnet(2000)


@pytest.mark.usefixtures("fabric_on")
class TestAllocation:
    async def test_accounts_get_the_lowest_free_vlan_once(self, sm):
        """Fails when two accounts share a VLAN or an account's second instance opens another."""
        async with sm() as session:
            mine = [make_instance(uuid=f"inst-fab-a{i}") for i in range(2)]
            other = make_instance(uuid="inst-fab-b", user_id=2, k8s_namespace="tenant-2")
            session.add_all([*mine, other])
            await session.flush()
            attached = [await fabric_service.instance_attach(session, i) for i in (*mine, other)]
            await session.commit()
        networks = [a.network.vlan for a in attached if a is not None]
        assert networks == [2001, 2001, 2002]
        async with sm() as session:
            slots = {r.user_id: r.subnet for r in await session.scalars(select(FabricAccount))}
        assert slots == {1: "172.24.0.0/24", 2: "172.24.1.0/24"}

    async def test_an_address_is_kept_until_the_instance_is_released(self, sm):
        """Fails when a restart moves an instance, when two instances share an address, or when
        the address of a released instance is never handed out again."""
        async with sm() as session:
            first = make_instance(uuid="inst-fab-1")
            second = make_instance(uuid="inst-fab-2")
            session.add_all([first, second])
            await session.flush()
            a1 = await _address(session, first)
            assert (a1, await _address(session, second)) == ("172.24.0.1/24", "172.24.0.2/24")
            assert await _address(session, first) == a1
            first.status = "released"
            third = make_instance(uuid="inst-fab-3")
            session.add(third)
            await session.flush()
            assert await _address(session, third) == "172.24.0.3/24"
            assert await fabric_service.free_released(session) == 1
            fourth = make_instance(uuid="inst-fab-4a")
            session.add(fourth)
            await session.flush()
            assert await _address(session, fourth) == a1
            await session.commit()
        async with sm() as session:
            rows = {r.instance_id: r.address for r in await session.scalars(select(FabricAddress))}
        assert rows == {second.id: "172.24.0.2", third.id: "172.24.0.3", fourth.id: "172.24.0.1"}

    async def test_instance_attach_allocates_and_leaves_the_cluster_to_the_caller(self, sm, fake):
        """Allocation must not write to the cluster: resolving a Pod spec would create objects."""
        async with sm() as session:
            inst = make_instance(uuid="inst-fab-4")
            session.add(inst)
            await session.flush()
            await fake.ensure_namespace(inst.k8s_namespace)
            attach = await fabric_service.instance_attach(session, inst)
            await session.commit()
        assert attach is not None
        assert attach.address == "172.24.0.1/24"
        assert attach.node_label == ("superdl.io/fabric", "roce")
        assert attach.env == {"NCCL_IB_HCA": "mlx5", "NCCL_IB_GID_INDEX": "3", "NCCL_IB_TC": "106"}
        assert (attach.network.nad_name, attach.network.vlan) == (FABRIC_NAD_NAME, 2001)
        assert attach.network.max_tx_mbps == 50000
        assert fake.fabric_networks == {}
        await fake.ensure_fabric_network(attach.network)
        assert fake.fabric_networks[("tenant-1", FABRIC_NAD_NAME)] == attach.network
        assert attach.setup_image is None and not attach.network.vm
        assert "NCCL_NET_GDR_LEVEL" not in attach.env

    async def test_provisioning_ensures_the_network_before_the_pod(self, client, sm, fake):
        """A fabric instance whose namespace lacks the network definition never gets its VF:
        provisioning must write it and annotate the Pod."""
        await seed_node_spec(sm, fabric_vfs=4)
        _headers, uuid, user_id = await provision_running(client, sm, fake)
        ns = f"tenant-{user_id}"
        assert (ns, FABRIC_NAD_NAME) in fake.fabric_networks
        assert POD_NETWORKS_ANNOTATION in fake.pods[(ns, uuid)].spec.annotations

    @pytest.mark.usefixtures("kata_fabric_on")
    async def test_kata_instance_gets_the_vm_network(self, sm, fake):
        """Same account slot and address pool as the shared tier, the VM network form, the Kata
        fabric nodes and the guest-side setup image."""
        async with sm() as session:
            inst = make_instance(uuid="inst-fab-6", spec=gpu_spec("dedicated", "kata"))
            session.add(inst)
            await session.flush()
            await fake.ensure_namespace(inst.k8s_namespace)
            attach = await fabric_service.instance_attach(session, inst)
            await session.commit()
        assert attach is not None and attach.network.vm
        assert attach.network.vf_resource == "superdl.io/net-pci"
        assert attach.node_label == ("superdl.io/fabric", "roce-vm")
        assert attach.setup_image == _NETGW
        assert attach.env["NCCL_NET_GDR_LEVEL"] == "SYS" and attach.env["NCCL_IB_TC"] == "106"
        assert attach.address.endswith("/24")
        assert (attach.network.nad_name, attach.network.vlan) == (FABRIC_VM_NAD_NAME, 2001)

    async def test_ineligible_instance_gets_nothing(self, sm, fake):
        async with sm() as session:
            inst = make_instance(uuid="inst-fab-5", user_id=3)
            assert await fabric_service.instance_attach(session, inst) is None
            assert await session.get(FabricAccount, 3) is None
        assert fake.fabric_networks == {}


async def _address(session: AsyncSession, instance: Instance) -> str:
    attach = await fabric_service.instance_attach(session, instance)
    assert attach is not None
    return attach.address


@pytest.mark.usefixtures("fabric_on")
class TestPatrol:
    async def test_an_account_without_instances_gives_its_slot_back(self, sm, fake):
        """Fails when a VLAN stays taken after its account's last instance is released (the range
        runs out) or when the network definitions of the old VLAN stay in the namespace."""
        async with sm() as session:
            inst = make_instance(uuid="inst-fab-p1")
            session.add(inst)
            await session.flush()
            await fake.ensure_namespace(inst.k8s_namespace)
            attach = await fabric_service.instance_attach(session, inst)
            assert attach is not None
            await fake.ensure_fabric_network(attach.network)
            await session.commit()
        assert await fabric_patrol(sm) == {"addresses_freed": 0, "accounts_released": 0}
        assert ("tenant-1", FABRIC_NAD_NAME) in fake.fabric_networks
        async with sm() as session:
            row = await session.get(Instance, inst.id)
            assert row is not None
            row.status = "released"
            await session.commit()
        assert await fabric_patrol(sm) == {"addresses_freed": 1, "accounts_released": 1}
        assert fake.fabric_networks == {}
        async with sm() as session:
            assert await session.get(FabricAccount, 1) is None
            other = make_instance(uuid="inst-fab-p2", user_id=2, k8s_namespace="tenant-2")
            session.add(other)
            await session.flush()
            attach = await fabric_service.instance_attach(session, other)
        assert attach is not None and attach.network.vlan == 2001

    async def test_a_slot_with_an_address_is_never_taken_back(self, sm, fake):
        """Fails when the patrol frees the slot of an account whose stopped instance keeps its
        address: the instance would come back in another account's VLAN."""
        async with sm() as session:
            inst = make_instance(uuid="inst-fab-p3", status="stopped")
            session.add(inst)
            await session.flush()
            assert await fabric_service.instance_attach(session, inst) is not None
            await session.commit()
        assert await fabric_patrol(sm) == {"addresses_freed": 0, "accounts_released": 0}
        async with sm() as session:
            assert await fabric_service.lock_idle_account(session, 1) is None
            assert await session.get(FabricAccount, 1) is not None

    async def test_off_does_nothing(self, sm, monkeypatch):
        monkeypatch.setenv("SUPERDL_FABRIC_ENABLED", "false")
        get_settings.cache_clear()
        assert await fabric_patrol(sm) == {}


class TestPodSpec:
    _ATTACH = FabricAttach(
        network=_NET,
        address="172.24.2.5/24",
        node_label=("superdl.io/fabric", "roce"),
        env={"NCCL_IB_HCA": "mlx5", "NCCL_IB_GID_INDEX": "3", "NCCL_IB_TC": "106"},
    )

    def test_hami_pod_gets_vf_network_node_and_nccl_env(self):
        pod = build_pod_spec(make_instance(), fabric=self._ATTACH)
        assert pod.gpu_resources["nvidia.com/roce_vf"] == "1"
        assert pod.gpu_resources["nvidia.com/gpu"] == "1"
        assert pod.node_selector["superdl.io/fabric"] == "roce"
        assert json.loads(pod.annotations[POD_NETWORKS_ANNOTATION]) == [
            {"name": "fabric", "interface": "net1", "ips": ["172.24.2.5/24"]}
        ]
        assert pod.env["NCCL_IB_TC"] == "106" and pod.env["NCCL_IB_GID_INDEX"] == "3"
        assert "JUPYTER_ALLOW_ORIGIN" in pod.env

    def test_without_fabric_nothing_changes(self):
        pod = build_pod_spec(make_instance())
        assert "nvidia.com/roce_vf" not in pod.gpu_resources
        assert POD_NETWORKS_ANNOTATION not in pod.annotations
        assert "superdl.io/fabric" not in pod.node_selector
        assert "NCCL_IB_TC" not in pod.env

    _VM_ATTACH = FabricAttach(
        network=_VM_NET,
        address="172.24.2.6/24",
        node_label=("superdl.io/fabric", "roce-vm"),
        env={"NCCL_IB_HCA": "mlx5", "NCCL_IB_GID_INDEX": "3", "NCCL_IB_TC": "106"},
        setup_image=_NETGW,
    )

    def test_kata_pod_gets_the_vf_the_vm_network_and_the_guest_setup(self):
        pod = build_pod_spec(
            make_instance(spec=gpu_spec("dedicated", "kata")), fabric=self._VM_ATTACH
        )
        assert pod.runtime_class == KATA_RUNTIME_CLASS
        assert pod.gpu_resources["superdl.io/net-pci"] == "1"
        assert pod.node_selector["superdl.io/fabric"] == "roce-vm"
        assert json.loads(pod.annotations[POD_NETWORKS_ANNOTATION]) == [{"name": "fabric-vm"}]
        assert pod.env["NCCL_IB_TC"] == "106"
        assert pod.fabric_setup == FabricSetup(image=_NETGW, address="172.24.2.6/24", mtu=9000)

    def test_shared_tier_pod_never_takes_the_vm_form(self):
        pod = build_pod_spec(make_instance(), fabric=self._VM_ATTACH)
        assert "superdl.io/net-pci" not in pod.gpu_resources
        assert POD_NETWORKS_ANNOTATION not in pod.annotations and pod.fabric_setup is None

    def test_vm_isolated_pod_is_left_alone(self):
        """A Kata Pod (no user namespace) never gets the container-side attachment."""
        pod = build_pod_spec(make_instance(spec=gpu_spec("dedicated", "kata")), fabric=self._ATTACH)
        assert "nvidia.com/roce_vf" not in pod.gpu_resources
        assert POD_NETWORKS_ANNOTATION not in pod.annotations


class TestGuestSetupContainer:
    """The fabric-setup init container of a Kata Pod and the admission rule that admits it."""

    _SETUP = FabricSetup(image=_NETGW, address="172.24.2.6/24", mtu=9000)

    def _pod(self, setup: FabricSetup | None) -> Any:
        from app.core.k8s.orchestrator import build_instance_pod

        spec = build_pod_spec(make_instance(spec=gpu_spec("dedicated", "kata")))
        return cast(Any, build_instance_pod(dataclasses.replace(spec, fabric_setup=setup))).spec

    def test_runs_first_with_net_admin_only(self):
        pod = self._pod(self._SETUP)
        (init,) = pod.init_containers
        assert init.name == FABRIC_SETUP_CONTAINER and init.image == _NETGW
        sc = init.security_context
        assert sc.capabilities.drop == ["ALL"] and sc.capabilities.add == ["NET_ADMIN"]
        assert sc.read_only_root_filesystem is True and sc.allow_privilege_escalation is False
        assert sc.privileged is None and not init.volume_mounts
        assert {e.name: e.value for e in init.env} == {
            "FABRIC_ADDRESS": "172.24.2.6/24",
            "FABRIC_MTU": "9000",
        }
        assert "net1" in init.command[-1] and "mlx5_core" in init.command[-1]

    def test_without_setup_no_init_container(self):
        assert self._pod(None).init_containers is None

    def test_admission_rule_matches_the_builder(self):
        """Fails when the tenant Pod baseline and the builder disagree on the container's name,
        environment or capability: every Kata fabric instance would be refused."""
        path = (
            Path(__file__).resolve().parents[3]
            / "deploy/cluster/admission/tenant-restrictions.yaml"
        )
        policy = next(
            d
            for d in yaml.safe_load_all(path.read_text(encoding="utf-8"))
            if d["kind"] == "ValidatingAdmissionPolicy"
            and d["metadata"]["name"] == "superdl-tenant-pod-baseline"
        )
        rules = "\n".join(v["expression"] for v in policy["spec"]["validations"])
        (envs,) = re.findall(r"e\.name in \[([^\]]+)\]", rules)
        (init,) = self._pod(self._SETUP).init_containers
        # plus the variable the HAMi webhook adds to every container of a GPU Pod
        assert set(re.findall(r"'([A-Z_]+)'", envs)) == {e.name for e in init.env} | {
            "GPU_CORE_UTILIZATION_POLICY"
        }
        assert f"c.name == '{FABRIC_SETUP_CONTAINER}'" in rules
        assert re.match(r"^[^@]+/superdl-netgw@sha256:[0-9a-f]{64}$", _NETGW)
