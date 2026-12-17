"""Shared test data builders, API request helpers and outbox / reconciler drivers."""

# pyright: reportPrivateUsage=false

import asyncio
import base64
import json
import os
import secrets
import struct
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import httpx
import pyotp
from httpx import AsyncClient, Response
from kubernetes_asyncio.config import kube_config
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import outbox
from app.core.crypto import hash_verification_code
from app.core.handles import parse_handle
from app.core.k8s.fake import FakeOrchestrator
from app.core.k8s.kube import PERSISTENT_VOLUME_CLAIM, Kube
from app.core.platform_config import set_platform_settings
from app.core.timeutil import now_utc
from app.modules.account import kycflow
from app.modules.account.kyc import KycDevice, KycOutcome, KycStart, KycState, KycSubject
from app.modules.account.models import User, VerificationCode
from app.modules.adminapi.auth_service import create_admin
from app.modules.billing import service as billing_service, wallet
from app.modules.catalog.models import PlatformImage, Sku
from app.modules.orchestrator.access import encode_token
from app.modules.orchestrator.models import DataDisk, Instance, InstanceEvent, NodeAllocation
from app.modules.orchestrator.reconciler import reconcile_once

IMAGE_PYTORCH = "registry.superdl.local/pytorch:2.9.0-cu128"


class FakeKyc:
    """KYC provider double: `start` hands out ref-<n>, `check` answers `state`."""

    name = "fake"

    def __init__(self, state: KycState = "passed") -> None:
        self.state: KycState = state
        self.started: list[KycSubject] = []
        self.start_args: list[dict[str, str]] = []
        self.checked: list[str] = []

    async def start(
        self, subject: KycSubject, *, meta_info: str, device: KycDevice, return_url: str
    ) -> KycStart:
        self.started.append(subject)
        self.start_args.append({"meta_info": meta_info, "device": device, "return_url": return_url})
        return KycStart(ref=f"ref-{len(self.started)}", url="https://kyc.test/verify")

    async def check(self, ref: str) -> KycOutcome:
        self.checked.append(ref)
        return KycOutcome(self.state)


def scan_token(scan_url: str) -> str:
    """The QR token: the fragment of the scan URL."""
    return scan_url.split("#", 1)[1]


async def verify_kyc(
    session: AsyncSession, user: User, full_name: str, identity_number: str
) -> None:
    """QR start, phone start and console confirm through the flow (a provider must be
    injected)."""
    url, _ = await kycflow.start_kyc(
        session, user, full_name=full_name, identity_number=identity_number
    )
    await kycflow.scan_start(session, token=scan_token(url), meta_info="{}", ip=None)
    await kycflow.finish_kyc(session, user)


def use_kubeconfig(path: str) -> None:
    """Set the KUBECONFIG environment variable and the Kubernetes client default path."""
    os.environ["KUBECONFIG"] = path
    kube_config.KUBE_CONFIG_DEFAULT_LOCATION = path


PVC_BOUND_TIMEOUT = 30.0


async def wait_pvc_bound(kube: Kube, namespace: str, name: str) -> None:
    """Wait for the PVC to become Bound (the apiserver only grows bound PVCs)."""
    deadline = asyncio.get_running_loop().time() + PVC_BOUND_TIMEOUT
    while True:
        pvc = await kube.get(PERSISTENT_VOLUME_CLAIM, name, namespace)
        if pvc is not None and pvc.status is not None and pvc.status.phase == "Bound":
            return
        if asyncio.get_running_loop().time() > deadline:
            raise TimeoutError(f"pvc {name} not bound within {PVC_BOUND_TIMEOUT}s")
        await asyncio.sleep(0.5)


async def drain(
    sm: async_sessionmaker[AsyncSession],
    *,
    limit: int = 100,
    task_types: frozenset[str] | None = None,
) -> int:
    """Process up to limit runnable outbox tasks, returning the number processed."""
    n = 0
    while n < limit and await outbox.process_one(sm, task_types=task_types):
        n += 1
    return n


async def drain_strict(
    sm: async_sessionmaker[AsyncSession], *, limit: int = 100
) -> tuple[int, int]:
    """Process up to limit tasks; any failure raises RuntimeError, otherwise returns (done, 0)."""
    done = failed = 0
    while done + failed < limit:
        result = await outbox._process_one(sm)
        if result is None:
            break
        if result == "done":
            done += 1
        else:
            failed += 1
    if failed:
        raise RuntimeError(f"outbox drain not fully successful: done={done}, failed={failed}")
    return done, failed


def gen_ed25519_key(comment: str = "t@test") -> str:
    """SSH ed25519 public key text filled with random bytes."""
    blob = struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32) + secrets.token_bytes(32)
    return f"ssh-ed25519 {base64.b64encode(blob).decode()} {comment}"


async def fund_wallet(
    sm: async_sessionmaker[AsyncSession], user_id: int, amount: str = "100.00"
) -> None:
    async with sm() as session:
        await billing_service.credit(
            session, user_id, Decimal(amount), type_="recharge", remark="test-fund"
        )
        await session.commit()


async def create_user_with_key(
    client: AsyncClient, email: str = "u13900000001@test.local"
) -> tuple[dict[str, str], int, int]:
    """Register a user + add an SSH key. Returns (headers, user_id, ssh_key_id)."""
    data = await register(client, email)
    headers = {"Authorization": f"Bearer {data['access_token']}"}
    resp = await client.post(
        "/api/v1/ssh-keys",
        json={"name": "test", "public_key": gen_ed25519_key()},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return headers, data["user"]["id"], resp.json()["id"]


async def create_test_sku(sm: async_sessionmaker[AsyncSession], **overrides) -> int:
    """Reuse or create the SKU by business key; an existing SKU with a different price or max card
    count raises AssertionError."""
    async with sm() as session:
        wanted = make_sku(**overrides)
        existing = (
            await session.execute(
                select(Sku).where(
                    Sku.gpu_model == wanted.gpu_model,
                    Sku.tier == wanted.tier,
                    Sku.mig_profile.is_(None)
                    if wanted.mig_profile is None
                    else Sku.mig_profile == wanted.mig_profile,
                    Sku.gpu_cores_pct == wanted.gpu_cores_pct,
                    Sku.vcpu == wanted.vcpu,
                    Sku.mem_gb == wanted.mem_gb,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            same = (
                existing.price_hourly == wanted.price_hourly
                and existing.max_gpus_per_instance == wanted.max_gpus_per_instance
            )
            if not same:
                raise AssertionError(
                    "an SKU with the same business key exists with different fields: the test"
                    " should"
                    " use another model / share or reuse the existing SKU"
                )
            return existing.id
        session.add(wanted)
        await session.commit()
        return wanted.id


async def seed_cluster_inventory(sm: async_sessionmaker[AsyncSession]) -> None:
    """The node inventory as the node patrol writes it from the fake cluster's own nodes: the
    baseline every test starts from."""
    from app.core.k8s.fake import FakeOrchestrator
    from app.core.timeutil import now_utc
    from app.modules.nodes.models import NodeSpec
    from app.modules.nodes.patrol import _upsert_node_spec

    now = now_utc()
    async with sm() as session:
        for node in await FakeOrchestrator().list_nodes(capacity=True):
            row = NodeSpec(node_name=node.name, status=node.status, last_seen=now)
            session.add(row)
            _upsert_node_spec(row, node, {}, now)
        await session.commit()


async def _drop_baseline_inventory(session: AsyncSession) -> None:
    from app.core.k8s.fake import FakeOrchestrator
    from app.modules.nodes.models import NodeSpec

    names = [f"fake-{pool}-node-1" for pool in FakeOrchestrator().pool_capacity]
    await session.execute(delete(NodeSpec).where(NodeSpec.node_name.in_(names)))


async def clear_cluster_inventory(sm: async_sessionmaker[AsyncSession]) -> None:
    """Start from a cluster without nodes."""
    async with sm() as session:
        await _drop_baseline_inventory(session)
        await session.commit()


async def seed_node_spec(
    sm: async_sessionmaker[AsyncSession],
    *,
    node_name: str = "node-1",
    pool_label: str = "hami",
    gpu_model: str | None = "RTX4090",
    gpu_count: int = 32,
    status: str = "Ready",
    vcpu: int = 1024,
    mem_gb: int = 8192,
    unlabeled: bool = False,
    gpu_model_raw: str | None = None,
    label_synced: bool = False,
    vram_gb: int = 0,
    disk_gb: int = 4096,
    desired_pool: str | None = None,
    mig_profile: str | None = None,
    mig_slices: int = 0,
    arch: str | None = None,
    fabric_vfs: int = 0,
) -> None:
    """Insert one node inventory row seen just now; the whole machine is on offer to instances
    and a shared node registers one card per unit of gpu_count. The baseline inventory is
    dropped first: a test that seeds nodes describes the whole cluster."""
    from app.core.gpu_models import default_vram_gb
    from app.core.timeutil import now_utc
    from app.modules.nodes.models import NodeSpec

    card_mb = (vram_gb or default_vram_gb(gpu_model)) * 1024
    async with sm() as session:
        await _drop_baseline_inventory(session)
        session.add(
            NodeSpec(
                node_name=node_name,
                pool_label=pool_label,
                unlabeled=unlabeled,
                gpu_model_raw=gpu_model_raw,
                gpu_model=gpu_model,
                label_synced=label_synced,
                gpu_count=gpu_count,
                gpu_cards=[
                    {"uuid": f"GPU-{node_name}-{index:02d}", "vram_mb": card_mb, "slots": 10}
                    for index in range(gpu_count if pool_label == "hami" else 0)
                ],
                vram_gb=vram_gb,
                vcpu=vcpu,
                mem_gb=mem_gb,
                disk_gb=disk_gb,
                tenant_cpu_m=vcpu * 1000,
                tenant_mem_mi=mem_gb * 1024,
                tenant_disk_gi=disk_gb,
                fabric_vfs=fabric_vfs,
                mig_profile=mig_profile,
                mig_slices=mig_slices,
                mig_state="success" if mig_profile else None,
                arch=arch,
                status=status,
                desired_pool=desired_pool,
                last_seen=now_utc(),
            )
        )
        await session.commit()


async def send_code(
    client: AsyncClient, handle: str = "u13800000001@test.local", purpose: str = "register"
) -> None:
    resp = await client.post(
        "/api/v1/auth/verification-code",
        json={"handle": handle, "purpose": purpose},
    )
    assert resp.status_code == 204, resp.text


async def age_sms_codes(sm: async_sessionmaker[AsyncSession]) -> None:
    """Backdate every verification code by two minutes."""
    async with sm() as session:
        await session.execute(
            update(VerificationCode).values(created_at=now_utc() - timedelta(minutes=2))
        )
        await session.commit()


async def register(
    client: AsyncClient, handle: str = "u13800000001@test.local", password: str | None = None
) -> dict:
    """Register by email with the mock code."""
    email = handle
    await send_code(client, email, "register")
    body: dict = {"email": email, "email_code": "123456", "accept_terms": True}
    if password:
        body["password"] = password
    resp = await client.post("/api/v1/auth/register", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()


REFRESH_COOKIE = "superdl_refresh"


def current_refresh_token(client: AsyncClient) -> str:
    token = next(
        (c.value for c in client.cookies.jar if c.name == REFRESH_COOKIE),
        None,
    )
    assert token is not None, "no refresh cookie in the jar (register / login sets it)"
    return token


async def refresh_via_cookie(client: AsyncClient, token: str | None = None) -> Response:
    """Refresh via cookie with X-Requested-With; a given token is written into the cookie jar
    first."""
    if token is not None:
        client.cookies.set(REFRESH_COOKIE, token, path="/")
    return await client.post("/api/v1/auth/refresh", headers={"X-Requested-With": "fetch"})


async def issue_code(sm, handle: str, purpose: str, code: str = "123456") -> None:
    """Insert a verification code row (expires in five minutes) for an email or E.164 handle."""
    parsed = parse_handle(handle)
    channel = "email" if parsed.kind == "email" else "sms"
    async with sm() as session:
        session.add(
            VerificationCode(
                channel=channel,
                target=parsed.value,
                code_hash=hash_verification_code(channel, parsed.value, purpose, code),
                purpose=purpose,
                expires_at=now_utc() + timedelta(minutes=5),
            )
        )
        await session.commit()


def make_sku(**overrides) -> Sku:
    defaults = {
        "gpu_model": "RTX4090",
        "tier": "shared",
        "gpu_cores_pct": 50,
        "vram_gb": 8,
        "vcpu": 8,
        "mem_gb": 32,
        "disk_gb": 100,
        "price_hourly": Decimal("1.6800"),
        "max_gpus_per_instance": 1,
        "cuda_max": "12.8",
        "status": "on",
    }
    defaults.update(overrides)
    return Sku(**defaults)


async def seed_bill_hourly(
    sm: async_sessionmaker[AsyncSession],
    user_id: int,
    *,
    rows: list[tuple[int, datetime, str]],
    unit_price: str = "1.0000",
    seconds: int = 3600,
) -> None:
    """Insert hourly bills in bulk; rows are (instance_id, hour_start, amount)."""
    from app.modules.billing.models import BillHourly

    async with sm() as session:
        for instance_id, hour_start, amount in rows:
            session.add(
                BillHourly(
                    user_id=user_id,
                    instance_id=instance_id,
                    hour_start=hour_start,
                    seconds_used=seconds,
                    unit_price=Decimal(unit_price),
                    gpu_count=1,
                    amount=Decimal(amount),
                )
            )
        await session.commit()


async def seed_skus(sm: async_sessionmaker[AsyncSession]) -> None:
    async with sm() as session:
        session.add_all(
            [
                make_sku(),
                make_sku(
                    tier="dedicated",
                    gpu_cores_pct=100,
                    vram_gb=24,
                    price_hourly=Decimal("3.9900"),
                    max_gpus_per_instance=8,
                ),
                make_sku(
                    gpu_model="A100",
                    tier="dedicated",
                    vram_gb=80,
                    price_hourly=Decimal("9.9900"),
                    status="off",
                ),
            ]
        )
        session.add(
            PlatformImage(
                framework="PyTorch",
                framework_version="2.9.0",
                python_version="3.12",
                cuda_version="12.8",
                image_ref=IMAGE_PYTORCH,
            )
        )
        await session.commit()


async def admin_login(client: AsyncClient, username: str, password: str = "pass1234") -> Response:
    """Admin password login, returning the raw response."""
    return await client.post(
        "/api/admin/v1/auth/login", json={"username": username, "password": password}
    )


async def complete_mfa_setup_with_secret(client: AsyncClient, ticket: str) -> tuple[str, str]:
    """mfa_setup ticket → begin → confirm (current TOTP) → (access token, TOTP secret)."""
    begin = await client.post("/api/admin/v1/auth/mfa/setup/begin", json={"ticket": ticket})
    assert begin.status_code == 200, begin.text
    secret = begin.json()["secret"]
    confirm = await client.post(
        "/api/admin/v1/auth/mfa/setup/confirm",
        json={"ticket": ticket, "code": pyotp.TOTP(secret).now()},
    )
    assert confirm.status_code == 200, confirm.text
    return confirm.json()["access_token"], secret


async def complete_mfa_setup(client: AsyncClient, ticket: str) -> str:
    """mfa_setup ticket → begin → confirm (current TOTP) → access token."""
    token, _secret = await complete_mfa_setup_with_secret(client, ticket)
    return token


async def admin_headers(
    sm: async_sessionmaker[AsyncSession],
    client: AsyncClient,
    role: str = "admin",
    *,
    username: str | None = None,
) -> dict[str, str]:
    """Create an admin (default username {role}-user) and complete TOTP enrolment for a real
    token."""
    name = username or f"{role}-user"
    async with sm() as session:
        await create_admin(session, name, "pass1234", role)
    resp = await admin_login(client, name)
    assert resp.status_code == 200, resp.text
    token = await complete_mfa_setup(client, resp.json()["ticket"])
    return {"Authorization": f"Bearer {token}"}


def _with_idem(headers: dict[str, str], idem: str | None) -> dict[str, str]:
    h = dict(headers)
    if idem:
        h["Idempotency-Key"] = idem
    return h


async def create_instance_api(
    client: AsyncClient,
    headers: dict[str, str],
    sku_id: int,
    key_id: int,
    *,
    gpu_count: int = 1,
    idem: str | None = None,
) -> dict:
    resp = await client.post(
        "/api/v1/instances",
        json={
            "sku_id": sku_id,
            "gpu_count": gpu_count,
            "image_ref": IMAGE_PYTORCH,
            "ssh_key_ids": [key_id],
        },
        headers=_with_idem(headers, idem),
    )
    assert resp.status_code == 202, resp.text
    return resp.json()


async def get_instance(client: AsyncClient, headers: dict, uuid: str) -> dict:
    resp = await client.get(f"/api/v1/instances/{uuid}", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def provision_running(
    client, sm, fake, email="u13900000010@test.local"
) -> tuple[dict, str, int]:
    """Bring up a running instance. Returns (headers, uuid, user_id)."""
    headers, user_id, key_id, sku_id = await new_user(client, sm, email)
    data = await create_instance_api(client, headers, sku_id, key_id)
    await drain(sm)
    fake.mark_ready(f"tenant-{user_id}", data["uuid"])
    await reconcile_once(sm)
    return headers, data["uuid"], user_id


async def user_headers(
    client: AsyncClient, email: str = "u13700000001@test.local"
) -> dict[str, str]:
    data = await register(client, email)
    return {"Authorization": f"Bearer {data['access_token']}"}


async def user_headers_with_id(client: AsyncClient, email: str) -> tuple[dict[str, str], int]:
    data = await register(client, email)
    return {"Authorization": f"Bearer {data['access_token']}"}, data["user"]["id"]


async def create_order(client: AsyncClient, headers: dict, amount: str = "50.00") -> dict:
    resp = await client.post(
        "/api/v1/wallet/recharges", json={"amount": amount, "channel": "mock"}, headers=headers
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def pay_mock(client: AsyncClient, order_no: str, amount: str, txn_id: str | None = None):
    return await client.post(
        "/api/v1/webhooks/mock",
        json={"order_no": order_no, "amount": amount, "txn_id": txn_id or f"tx-{order_no}"},
    )


async def paid_order(client: AsyncClient, headers: dict, amount: str = "50.00") -> dict:
    """Create a top-up order and complete the mock payment; returns the order creation response."""
    order = await create_order(client, headers, amount)
    resp = await pay_mock(client, order["order_no"], amount)
    assert resp.status_code == 200, resp.text
    return order


async def apply_refund(
    client: AsyncClient,
    headers: dict,
    order_no: str,
    amount: str = "50.00",
    idem: str | None = None,
):
    return await client.post(
        "/api/v1/wallet/refunds",
        json={"order_no": order_no, "amount": amount, "reason": "unused, requesting a refund"},
        headers=_with_idem(headers, idem),
    )


async def finance_pair(sm, client: AsyncClient) -> tuple[dict, dict]:
    """Auth headers of two different finance admins."""
    reviewer = await admin_headers(sm, client, role="finance")
    payer = await admin_headers(sm, client, role="finance", username="finance-payer")
    return reviewer, payer


async def create_disk(
    client, headers, name="data-1", size_gb=100, mount_path: str | None = None
) -> dict:
    body: dict[str, object] = {"name": name, "size_gb": size_gb}
    if mount_path is not None:
        body["mount_path"] = mount_path
    resp = await client.post("/api/v1/disks", json=body, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def backdate_running_event(
    sm: async_sessionmaker[AsyncSession], uuid: str, minutes: int
) -> int:
    """Move the enter-running event back (clamped to the current calendar hour), returning the
    expected seconds run (approximate)."""
    from app.core.timeutil import hour_floor

    now = now_utc()
    start = max(hour_floor(now), now - timedelta(minutes=minutes))
    async with sm() as session:
        inst = (await session.execute(select(Instance).where(Instance.uuid == uuid))).scalar_one()
        await session.execute(
            update(InstanceEvent)
            .where(InstanceEvent.instance_id == inst.id, InstanceEvent.to_status == "running")
            .values(created_at=start)
        )
        await session.commit()
    return int((now - start).total_seconds())


H = datetime(2026, 8, 19, 10, 0, tzinfo=UTC)
H_END = datetime(2026, 8, 19, 11, 0, tzinfo=UTC)


async def seed_instance(
    sm: async_sessionmaker[AsyncSession],
    user_id: int = 1,
    price: str = "1.6800",
    gpu_count: int = 1,
    events: list[tuple] | None = None,
    status: str = "stopped",
    market: str = "on_demand",
    *,
    wallet_credit: bool = True,
    name: str = "t",
    spec: dict | None = None,
    sku_id: int = 1,
    node_name: str | None = None,
) -> tuple[int, str]:
    """Insert an instance + events directly, returning (instance_id, uuid).
    events items: (ts, from, to) or (ts, from, to, metadata); wallet_credit=True pre-credits
    100.00; node_name also writes the instance's place there into the allocation ledger.
    """
    async with sm() as session:
        inst = Instance(
            uuid=f"u{user_id}i{uuid4().hex[:12]}",
            user_id=user_id,
            name=name,
            sku_id=sku_id,
            spec=spec
            if spec is not None
            else {
                "tier": "shared",
                "gpu_model": "RTX4090",
                "gpu_model_selector": "RTX4090",
                "vram_gb": 8,
                "vcpu": 8,
                "mem_gb": 32,
                "disk_gb": 100,
                "pool_label": "hami",
                "gpu_cores_pct": 50,
            },
            price_hourly=Decimal(price),
            gpu_count=gpu_count,
            market=market,
            image_ref="img",
            status=status,
            k8s_namespace=f"tenant-{user_id}",
            jupyter_token="tok",
            authorized_keys=[],
            node_name=node_name,
        )
        session.add(inst)
        await session.flush()
        if node_name:
            session.add(
                NodeAllocation(
                    instance_id=inst.id,
                    node_name=node_name,
                    pool=inst.spec.get("pool_label") or "hami",
                    gpus=gpu_count,
                    gpu_cores_pct=int(inst.spec.get("gpu_cores_pct") or 100),
                    cpu_m=int(inst.spec.get("vcpu") or 0) * max(1, gpu_count) * 1000,
                    mem_mi=int(inst.spec.get("mem_gb") or 0) * max(1, gpu_count) * 1024,
                )
            )
        for e in events or []:
            ts, from_s, to_s = e[0], e[1], e[2]
            session.add(
                InstanceEvent(
                    instance_id=inst.id,
                    from_status=from_s,
                    to_status=to_s,
                    reason="seed",
                    actor="system",
                    event_metadata=e[3] if len(e) > 3 else None,
                    created_at=ts,
                )
            )
        if wallet_credit:
            await wallet.credit(
                session, user_id, Decimal("100.00"), type_="recharge", remark="seed"
            )
        await session.commit()
        return inst.id, inst.uuid


async def seed_disk(
    sm: async_sessionmaker[AsyncSession],
    user_id: int,
    *,
    status: str = "active",
    size_gb: int = 100,
    price: str = "0.3500",
    created_at: datetime | None = None,
) -> tuple[int, str]:
    """Insert a data disk directly, returning (disk_id, uuid)."""
    async with sm() as session:
        disk = DataDisk(
            uuid=f"d{user_id}{now_utc().timestamp()}".replace(".", ""),
            user_id=user_id,
            name="t",
            size_gb=size_gb,
            price_gb_month=Decimal(price),
            status=status,
            created_at=created_at or now_utc(),
        )
        session.add(disk)
        await session.commit()
        return disk.id, disk.uuid


def prom_mock(values: list[tuple[float, float]] | None = None, *, fail: bool = False):
    """Client returning a fixed Prometheus matrix response; fail=True returns HTTP 500."""

    def handler(request: httpx.Request) -> httpx.Response:
        if fail:
            return httpx.Response(500, text="down")
        body = {
            "status": "success",
            "data": {
                "result": (
                    [{"metric": {}, "values": [[ts, str(v)] for ts, v in values]}] if values else []
                )
            },
        }
        return httpx.Response(200, text=json.dumps(body))

    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://prom")


CREATE_BODY = {"tier": "shared", "hostname": "gpu-node-7", "note": "rack A3", "ttl_hours": 24}


async def set_platform_setting(sm: async_sessionmaker[AsyncSession], key: str, value: str) -> None:
    async with sm() as session:
        await set_platform_settings(session, {key: value}, updated_by=None)
        await session.commit()


def service_body(sku_id: int, **over) -> dict:
    """Online-service request body, no SSH key and service port 8000 by default; over overrides
    fields."""
    body = {
        "sku_id": sku_id,
        "gpu_count": 1,
        "image_ref": "registry.superdl.local/vllm:0.11.0",
        "ssh_key_ids": [],
        "service_port": 8000,
    }
    body.update(over)
    return body


async def funded_user(
    client: AsyncClient, sm, email: str, amount: str = "100.00"
) -> tuple[dict[str, str], int, int]:
    """Register + add an SSH key + top up. Returns (headers, user_id, ssh_key_id)."""
    headers, user_id, key_id = await create_user_with_key(client, email)
    await fund_wallet(sm, user_id, amount)
    return headers, user_id, key_id


async def new_user(client: AsyncClient, sm, email: str) -> tuple[dict[str, str], int, int, int]:
    """funded_user + the default SKU. Returns (headers, user_id, ssh_key_id, sku_id)."""
    headers, user_id, key_id = await funded_user(client, sm, email)
    return headers, user_id, key_id, await create_test_sku(sm)


async def provision_service(
    client: AsyncClient,
    sm: async_sessionmaker[AsyncSession],
    fake: FakeOrchestrator,
    *,
    email: str = "u13900000301@test.local",
    **over,
) -> tuple[dict[str, str], dict, int]:
    """Deploy a running online service. Returns (headers, service output, user_id);
    the revision instance uuid is svc["current_instance"]["uuid"]."""
    headers, user_id, key_id, sku_id = await new_user(client, sm, email)
    over.setdefault("ssh_key_ids", [key_id] if over.get("with_ssh") else [])
    resp = await client.post("/api/v1/services", json=service_body(sku_id, **over), headers=headers)
    assert resp.status_code == 202, resp.text
    svc = resp.json()
    await drain_strict(sm)
    fake.mark_ready(f"tenant-{user_id}", svc["current_instance"]["uuid"])
    await reconcile_once(sm)
    fresh = await client.get(f"/api/v1/services/{svc['slug']}", headers=headers)
    assert fresh.status_code == 200, fresh.text
    return headers, fresh.json(), user_id


def gpu_spec(tier: str, pool: str, **extra):
    base = {
        "tier": tier,
        "pool_label": pool,
        "vram_gb": 24,
        "gpu_cores_pct": 50,
        "mig_profile": "1g.10gb" if pool == "mig" else None,
        "vcpu": 8,
        "mem_gb": 32,
        "disk_gb": 100,
        "gpu_model": "NVIDIA GeForce RTX 4090",
    }
    base.update(extra)
    return base


def make_instance(**overrides) -> Instance:
    """Build an Instance without storing it; a jupyter_token bound to the uuid is issued by default,
    fields may be overridden."""
    uuid = overrides.get("uuid") or f"inst-{uuid4().hex[:8]}"
    defaults: dict = {
        "user_id": 1,
        "uuid": uuid,
        "name": "t",
        "sku_id": 1,
        "spec": gpu_spec("shared", "hami"),
        "price_hourly": Decimal("1.0000"),
        "gpu_count": 1,
        "image_ref": "img:latest",
        "ssh_port": 30022,
        "jupyter_token": encode_token("tok", instance_uuid=uuid),
        "authorized_keys": [],
        "k8s_namespace": "tenant-1",
        "status": "creating",
    }
    defaults.update(overrides)
    return Instance(**defaults)


async def buy_subscription(
    client,
    headers,
    sku_id: int,
    key_id: int,
    *,
    period: str = "month",
    period_count: int = 1,
    idem: str | None = None,
) -> tuple[int, dict]:
    resp = await client.post(
        "/api/v1/instances",
        json={
            "sku_id": sku_id,
            "gpu_count": 1,
            "image_ref": IMAGE_PYTORCH,
            "ssh_key_ids": [key_id],
            "market": "subscription",
            "period": period,
            "period_count": period_count,
        },
        headers=_with_idem(headers, idem),
    )
    return resp.status_code, resp.json()


async def provision_subscription(client, sm, fake, email: str, *, period: str = "month", **kw):
    """Bring up a running subscription instance on a shared node of `cards` cards. Returns
    (headers, uuid, user_id, sku_id, key_id)."""
    headers, user_id, key_id = await create_user_with_key(client, email)
    await fund_wallet(sm, user_id, kw.pop("fund", "5000.00"))
    sku_id = await create_test_sku(sm, **kw.pop("sku", {}))
    await seed_node_spec(sm, node_name=f"node-{user_id}", gpu_count=kw.pop("cards", 32))
    code, data = await buy_subscription(client, headers, sku_id, key_id, period=period)
    assert code == 202, data
    await drain(sm)
    fake.mark_ready(f"tenant-{user_id}", data["uuid"])
    await reconcile_once(sm)
    return headers, data["uuid"], user_id, sku_id, key_id


def data_disk_gb(ceph, user_id: int, disk_uuid: str) -> int | None:
    """Quota of a data disk's subvolume in the fake Ceph cluster (None = no subvolume)."""
    sv = ceph.subvolumes.get(f"u{user_id}-disk-{disk_uuid}")
    return None if sv is None else sv.size_bytes // 1024**3


def system_disk_present(ceph, fake, user_id: int, instance_uuid: str) -> bool:
    """The instance's system-disk subvolume exists and its PVC is bound into the namespace."""
    bound = (f"tenant-{user_id}", f"{instance_uuid}-root") in fake.ceph_volumes
    return bound and f"u{user_id}-sys-{instance_uuid}" in ceph.subvolumes
