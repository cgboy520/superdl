"""Admin node list carries each node's type, the types it can switch to and its MIG layout, all
computed by the backend, so the consoles never keep their own GPU family tables (unrecognised
models are fail-closed)."""

from httpx import AsyncClient
from sqlalchemy import update

from app.modules.nodes.models import MigLayout, NodeSpec
from tests.helpers import admin_headers, seed_instance, seed_node_spec


def _options(node: dict) -> dict[str, tuple[str, str | None]]:
    return {o["tier"]: (o["pool"], o["blocked"]) for o in node["type_options"]}


async def test_node_list_reports_type_and_switch_options(client: AsyncClient, sm):
    await seed_node_spec(sm, node_name="gb10-1", gpu_model="GB10", pool_label="hami")
    await seed_node_spec(sm, node_name="h100-1", gpu_model="H100-80G", pool_label="kata")
    await seed_node_spec(sm, node_name="rtx-1", gpu_model="RTX4090", pool_label="hami")
    await seed_node_spec(sm, node_name="mystery-1", gpu_model=None, pool_label="hami")
    ah = await admin_headers(sm, client, role="ops")
    nodes = {n["name"]: n for n in (await client.get("/api/admin/v1/nodes", headers=ah)).json()}

    assert nodes["gb10-1"]["tier"] == "shared"
    assert _options(nodes["gb10-1"]) == {
        "dedicated": ("kata", "passthrough_unsupported"),
        "shared": ("hami", "current"),
    }
    assert nodes["h100-1"]["tier"] == "dedicated"
    assert _options(nodes["h100-1"]) == {"dedicated": ("kata", "current"), "shared": ("mig", None)}
    assert _options(nodes["rtx-1"]) == {"dedicated": ("kata", None), "shared": ("hami", "current")}
    assert _options(nodes["mystery-1"])["dedicated"] == ("kata", "model_unknown")
    assert "supports_mig" not in nodes["rtx-1"]
    assert nodes["rtx-1"]["mig"] is None


async def test_node_list_reports_mig_layout_and_drift(client: AsyncClient, sm):
    """A mig node shows the observed slice against its model's layout; a shared node pinned to
    hami on a MIG model shows the pool it would resolve to today."""
    await seed_node_spec(sm, node_name="mig-1", gpu_model="A100-80G", pool_label="mig", gpu_count=4)
    await seed_node_spec(sm, node_name="drift-1", gpu_model="A100-80G", pool_label="hami")
    async with sm() as session:
        session.add(MigLayout(gpu_model="A100-80G", profile="1g.10gb"))
        await session.execute(
            update(NodeSpec)
            .where(NodeSpec.node_name == "mig-1")
            .values(mig_profile="1g.10gb", mig_slices=28, mig_state="success")
        )
        await session.commit()
    await seed_instance(
        sm,
        status="running",
        gpu_count=3,
        node_name="mig-1",
        spec={"tier": "shared", "pool_label": "mig", "mig_profile": "1g.10gb", "vcpu": 4},
    )
    ah = await admin_headers(sm, client, role="readonly")
    nodes = {n["name"]: n for n in (await client.get("/api/admin/v1/nodes", headers=ah)).json()}

    assert nodes["mig-1"]["mig"] == {
        "profile": "1g.10gb",
        "wanted_profile": "1g.10gb",
        "state": "applied",
        "slices_total": 28,
        "slices_used": 3,
    }
    assert (nodes["mig-1"]["pool_label"], nodes["mig-1"]["expected_pool"]) == ("mig", "mig")
    assert (nodes["drift-1"]["pool_label"], nodes["drift-1"]["expected_pool"]) == ("hami", "mig")
