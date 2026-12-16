"""R9 fabric: settings, the NetworkAttachmentDefinition, account / address allocation and the Pod
spec of an instance on the fabric."""

import json
from collections.abc import Iterator

import pytest
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.core.k8s.base import (
    FABRIC_NAD_NAME,
    NAD_RESOURCE_ANNOTATION,
    POD_NETWORKS_ANNOTATION,
    FabricAttach,
    FabricNetwork,
    fabric_nad_body,
    fabric_nad_config,
)
from app.modules.fabric import service as fabric_service
from app.modules.fabric.models import FabricAccount, FabricAddress
from app.modules.orchestrator.service import build_pod_spec
from tests.helpers import gpu_spec, make_instance

_NET = FabricNetwork(
    namespace="tenant-7",
    vlan=2003,
    vlan_qos=3,
    max_tx_mbps=50000,
    mtu=9000,
    vf_resource="nvidia.com/roce_vf",
)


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


class TestSettings:
    def test_defaults_are_off_and_valid(self):
        s = _settings()
        assert s.fabric_enabled is False
        assert s.parsed_fabric_pools() == ("hami",)
        assert s.parsed_fabric_user_ids() == frozenset()
        assert s.parsed_fabric_node_label() == ("superdl.io/fabric", "roce")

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


class TestEligibility:
    def test_off_by_default(self):
        assert not fabric_service.eligible(make_instance())

    @pytest.mark.usefixtures("fabric_on")
    def test_listed_account_gpu_instance_in_an_enabled_pool(self):
        assert fabric_service.eligible(make_instance(user_id=1))
        assert not fabric_service.eligible(make_instance(user_id=3))
        assert not fabric_service.eligible(make_instance(gpu_count=0))
        assert not fabric_service.eligible(make_instance(spec=gpu_spec("dedicated", "kata")))

    @pytest.mark.usefixtures("fabric_on")
    def test_account_subnet_follows_the_vlan(self):
        assert str(fabric_service.account_subnet(2001)) == "172.24.0.0/24"
        assert str(fabric_service.account_subnet(2003)) == "172.24.2.0/24"
        with pytest.raises(ValueError, match="outside"):
            fabric_service.account_subnet(2000)


@pytest.mark.usefixtures("fabric_on")
class TestAllocation:
    async def test_accounts_get_the_lowest_free_vlan_once(self, sm):
        async with sm() as session:
            a = await fabric_service.ensure_account(session, 1)
            b = await fabric_service.ensure_account(session, 2)
            again = await fabric_service.ensure_account(session, 1)
            await session.commit()
        assert (a.vlan, a.subnet) == (2001, "172.24.0.0/24")
        assert (b.vlan, b.subnet) == (2002, "172.24.1.0/24")
        assert again.vlan == 2001

    async def test_addresses_are_kept_and_reclaimed_from_released_instances(self, sm):
        async with sm() as session:
            first = make_instance(uuid="inst-fab-1")
            second = make_instance(uuid="inst-fab-2")
            session.add_all([first, second])
            await session.flush()
            account = await fabric_service.ensure_account(session, 1)
            a1 = await fabric_service.instance_address(session, first, account)
            a2 = await fabric_service.instance_address(session, second, account)
            assert (a1, a2) == ("172.24.0.1/24", "172.24.0.2/24")
            assert await fabric_service.instance_address(session, first, account) == a1
            first.status = "released"
            third = make_instance(uuid="inst-fab-3")
            session.add(third)
            await session.flush()
            assert await fabric_service.instance_address(session, third, account) == a1
            await session.commit()
        async with sm() as session:
            rows = {r.instance_id: r.address for r in (await session.scalars(_all_addresses()))}
        assert rows == {second.id: "172.24.0.2", third.id: "172.24.0.1"}

    async def test_instance_attach_ensures_the_namespace_network(self, sm, fake):
        async with sm() as session:
            inst = make_instance(uuid="inst-fab-4")
            session.add(inst)
            await session.flush()
            attach = await fabric_service.instance_attach(session, inst)
            await session.commit()
        assert attach is not None
        assert attach.address == "172.24.0.1/24"
        assert attach.node_label == ("superdl.io/fabric", "roce")
        assert attach.env == {"NCCL_IB_HCA": "mlx5", "NCCL_IB_GID_INDEX": "3", "NCCL_IB_TC": "106"}
        assert fake.fabric_networks["tenant-1"].vlan == 2001
        assert fake.fabric_networks["tenant-1"].max_tx_mbps == 50000

    async def test_ineligible_instance_gets_nothing(self, sm, fake):
        async with sm() as session:
            inst = make_instance(uuid="inst-fab-5", user_id=3)
            assert await fabric_service.instance_attach(session, inst) is None
            assert await session.get(FabricAccount, 3) is None
        assert fake.fabric_networks == {}


def _all_addresses():
    from sqlalchemy import select

    return select(FabricAddress)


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

    def test_vm_isolated_pod_is_left_alone(self):
        """A Kata Pod (no user namespace) never gets the container-side attachment."""
        pod = build_pod_spec(make_instance(spec=gpu_spec("dedicated", "kata")), fabric=self._ATTACH)
        assert "nvidia.com/roce_vf" not in pod.gpu_resources
        assert POD_NETWORKS_ANNOTATION not in pod.annotations
