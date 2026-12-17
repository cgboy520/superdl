"""Node enrollment (admin side + state machine): token lifecycle, role matrix, tokens never in the
audit."""

import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.audit import AuditLog
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.platform_config import set_platform_settings
from app.core.timeutil import now_utc
from app.modules.nodes import service as nodes_service
from app.modules.nodes.models import NodeEnrollment, NodeRemoval
from app.modules.nodes.schemas import EnrollmentCreate
from tests.helpers import CREATE_BODY, admin_headers, drain, drain_strict, seed_node_spec

GPU = [{"name": "NVIDIA GeForce RTX 4090", "memory_mib": 24564}]


async def set_cluster_config(sm: async_sessionmaker[AsyncSession]) -> None:
    """Write the cluster configuration nodes join with (server_url + join_token)."""
    async with sm() as session:
        await set_platform_settings(
            session,
            {
                "cluster_server_url": "https://10.0.0.10:9345",
                "cluster_join_token": "agent-fixture-0123456789-secrettoken",
            },
            updated_by=None,
        )
        await session.commit()


async def enrollment_rows(sm: async_sessionmaker[AsyncSession]) -> list[NodeEnrollment]:
    async with sm() as session:
        return list((await session.execute(select(NodeEnrollment))).scalars())


class TestAdminEnrollments:
    async def test_create_requires_cluster_config(self, client, sm) -> None:
        ah = await admin_headers(sm, client, role="ops")
        resp = await client.post("/api/admin/v1/node-enrollments", json=CREATE_BODY, headers=ah)
        assert resp.status_code == 409
        assert resp.json()["message_key"] == "nodes.clusterNotConfigured"

    async def test_create_returns_token_once_and_audits(self, client, sm) -> None:
        await set_cluster_config(sm)
        ah = await admin_headers(sm, client, role="ops")
        resp = await client.post("/api/admin/v1/node-enrollments", json=CREATE_BODY, headers=ah)
        assert resp.status_code == 201, resp.text
        body = resp.json()
        token = body["token"]
        assert token.startswith("sdln_") and len(token) > 40
        assert token in body["curl_command"] and token in body["wget_command"]
        assert "/api/v1/node-enroll/script" in body["curl_command"]
        assert body["enrollment"]["status"] == "pending"

        rows = (await client.get("/api/admin/v1/node-enrollments", headers=ah)).json()
        assert token not in str(rows)
        async with sm() as session:
            logs = list(
                (
                    await session.execute(
                        select(AuditLog).where(
                            AuditLog.target == f"node_enrollment:{body['enrollment']['id']}"
                        )
                    )
                ).scalars()
            )
            assert logs and all(token not in str(log.detail) for log in logs)

    async def test_idempotency_key_replay_no_duplicate(self, client, sm) -> None:
        await set_cluster_config(sm)
        ah = await admin_headers(sm, client, role="ops")
        headers = {**ah, "Idempotency-Key": "idem-node-1"}
        r1 = await client.post("/api/admin/v1/node-enrollments", json=CREATE_BODY, headers=headers)
        r2 = await client.post("/api/admin/v1/node-enrollments", json=CREATE_BODY, headers=headers)
        assert r1.status_code == 201 and r2.status_code == 201
        assert r1.json()["enrollment"]["id"] == r2.json()["enrollment"]["id"]
        assert len(await enrollment_rows(sm)) == 1
        assert r1.json()["token"] != r2.json()["token"]

    async def test_idempotency_replay_guarded_when_inflight(self, client, sm) -> None:
        """Replay token rotation shares the regenerate guard: installing replay → 409."""
        await set_cluster_config(sm)
        ah = await admin_headers(sm, client, role="ops")
        headers = {**ah, "Idempotency-Key": "idem-node-2"}
        r1 = await client.post("/api/admin/v1/node-enrollments", json=CREATE_BODY, headers=headers)
        assert r1.status_code == 201
        token = r1.json()["token"]
        resp = await client.post(
            "/api/v1/node-enroll/bootstrap",
            json={"hostname": "gpu-node-7", "gpu_details": GPU},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200
        r2 = await client.post("/api/admin/v1/node-enrollments", json=CREATE_BODY, headers=headers)
        assert r2.status_code == 409
        assert r2.json()["message_key"] == "nodes.regenerateNotAllowed"

    async def test_revoke_and_regenerate(self, client, sm) -> None:
        await set_cluster_config(sm)
        ah = await admin_headers(sm, client, role="ops")
        created = (
            await client.post("/api/admin/v1/node-enrollments", json=CREATE_BODY, headers=ah)
        ).json()
        eid = created["enrollment"]["id"]

        regen = await client.post(
            f"/api/admin/v1/node-enrollments/{eid}/regenerate", json={}, headers=ah
        )
        assert regen.status_code == 200
        assert regen.json()["token"] != created["token"]

        resp = await client.post(f"/api/admin/v1/node-enrollments/{eid}/revoke", headers=ah)
        assert resp.status_code == 200 and resp.json()["status"] == "revoked"
        assert (
            await client.post(f"/api/admin/v1/node-enrollments/{eid}/revoke", headers=ah)
        ).status_code == 409
        assert (
            await client.post(
                f"/api/admin/v1/node-enrollments/{eid}/regenerate", json={}, headers=ah
            )
        ).status_code == 409

    async def test_regenerate_audited_without_token(self, client, sm) -> None:
        """Regenerating writes one audit row that never carries the token."""
        await set_cluster_config(sm)
        ah = await admin_headers(sm, client, role="ops")
        created = (
            await client.post("/api/admin/v1/node-enrollments", json=CREATE_BODY, headers=ah)
        ).json()
        eid = created["enrollment"]["id"]
        resp = await client.post(
            f"/api/admin/v1/node-enrollments/{eid}/regenerate", json={}, headers=ah
        )
        assert resp.status_code == 200, resp.text
        token = resp.json()["token"]
        async with sm() as session:
            logs = list(
                (
                    await session.execute(
                        select(AuditLog).where(AuditLog.target == f"node_enrollment:{eid}")
                    )
                ).scalars()
            )
        regen = [log for log in logs if log.detail and log.detail.get("action") == "regenerate"]
        assert len(regen) == 1
        assert token not in str(regen[0].detail)


class TestEnrollmentStateMachine:
    async def test_illegal_transition_rejected(self, sm) -> None:
        await set_cluster_config(sm)
        async with sm() as session:
            enrollment, _token = await nodes_service.create_enrollment(
                session,
                EnrollmentCreate(tier="dedicated", hostname="kata-node-1"),
                created_by=1,
                idempotency_key=None,
            )
            with pytest.raises(AppError) as exc:
                nodes_service.transition_enrollment(enrollment, "joined")
            assert exc.value.http_status == 409

    async def test_bootstrap_flow_and_hostname_guard(self, sm) -> None:
        await set_cluster_config(sm)
        async with sm() as session:
            _e, token = await nodes_service.create_enrollment(
                session,
                EnrollmentCreate(tier="shared", hostname="gpu-node-7"),
                created_by=1,
                idempotency_key=None,
            )
        async with sm() as session:
            row, cfg, progress, guard = await nodes_service.bootstrap(
                session,
                token,
                hostname="gpu-node-7",
                os_info={"os_release": "Ubuntu 24.04"},
                gpu_details=[{"name": "RTX 4090"}],
                client_ip="10.0.0.77",
            )
            assert row.status == "installing"
            assert cfg.cluster_join_token.endswith("secrettoken")
            assert progress is not None and progress.startswith("sdlp_")
            assert guard.startswith("sdlg_") and row.guard_token_hash

        async with sm() as session:
            _e2, token2 = await nodes_service.create_enrollment(
                session,
                EnrollmentCreate(tier="shared", hostname="expected-host"),
                created_by=1,
                idempotency_key=None,
            )
        async with sm() as session:
            with pytest.raises(AppError) as exc:
                await nodes_service.bootstrap(
                    session,
                    token2,
                    hostname="other-host",
                    os_info={},
                    gpu_details=GPU,
                    client_ip=None,
                )
            assert exc.value.http_status == 409
        async with sm() as session:
            with pytest.raises(AppError) as exc:
                await nodes_service.bootstrap(
                    session,
                    token2,
                    hostname="expected-host",
                    os_info={},
                    gpu_details=GPU,
                    client_ip=None,
                )
            assert exc.value.http_status == 404

    async def test_concurrent_bootstrap_consumes_token_once(self, sm) -> None:
        """Concurrent bootstraps with one enrollment token: under the row lock only one succeeds,
        the other gets 404; a failure means a token can be consumed twice."""
        await set_cluster_config(sm)
        async with sm() as session:
            _e, token = await nodes_service.create_enrollment(
                session,
                EnrollmentCreate(tier="shared", hostname="gpu-race-1"),
                created_by=1,
                idempotency_key=None,
            )

        async def attempt():
            async with sm() as session:
                return await nodes_service.bootstrap(
                    session,
                    token,
                    hostname="gpu-race-1",
                    os_info={},
                    gpu_details=GPU,
                    client_ip=None,
                )

        results = await asyncio.gather(attempt(), attempt(), return_exceptions=True)
        ok = [r for r in results if not isinstance(r, BaseException)]
        failed = [r for r in results if isinstance(r, BaseException)]
        assert len(ok) == 1 and len(failed) == 1
        assert isinstance(failed[0], AppError) and failed[0].http_status == 404
        rows = await enrollment_rows(sm)
        assert [r.status for r in rows] == ["installing"]

    async def test_absolute_expiry_kills_inflight_token(self, sm) -> None:
        """Absolute token expiry: installing is bound by expires_at too, expired → 404."""
        await set_cluster_config(sm)
        async with sm() as session:
            _e, token = await nodes_service.create_enrollment(
                session,
                EnrollmentCreate(tier="shared", hostname="gpu-ttl-1"),
                created_by=1,
                idempotency_key=None,
            )
        async with sm() as session:
            _row, _cfg, progress, _guard = await nodes_service.bootstrap(
                session, token, hostname="gpu-ttl-1", os_info={}, gpu_details=GPU, client_ip=None
            )
            assert progress is not None
        async with sm() as session:
            await session.execute(
                update(NodeEnrollment)
                .where(NodeEnrollment.progress_token_hash.is_not(None))
                .values(expires_at=now_utc() - timedelta(minutes=1))
            )
            await session.commit()
        async with sm() as session:
            with pytest.raises(AppError) as exc:
                await nodes_service.report_progress(
                    session, progress, phase="driver", state="ok", message=None
                )
            assert exc.value.http_status == 404

    async def test_progress_drives_status(self, sm) -> None:
        await set_cluster_config(sm)
        async with sm() as session:
            _e, token = await nodes_service.create_enrollment(
                session,
                EnrollmentCreate(tier="shared", hostname="mig-node-1"),
                created_by=1,
                idempotency_key=None,
            )
        async with sm() as session:
            _r, _c, progress, _g = await nodes_service.bootstrap(
                session, token, hostname="mig-node-1", os_info={}, gpu_details=GPU, client_ip=None
            )
            assert progress is not None
        async with sm() as session:
            row = await nodes_service.report_progress(
                session, progress, phase="reboot", state="rebooting", message=None
            )
            assert row.status == "rebooting"
        async with sm() as session:
            row = await nodes_service.report_progress(
                session, progress, phase="registries", state="ok", message=None
            )
            assert row.status == "installing"
        async with sm() as session:
            _e2, token2 = await nodes_service.create_enrollment(
                session,
                EnrollmentCreate(tier="shared", hostname="hami-node-9"),
                created_by=1,
                idempotency_key=None,
            )
        async with sm() as session:
            _r2, _c2, progress2, _g2 = await nodes_service.bootstrap(
                session, token2, hostname="hami-node-9", os_info={}, gpu_details=GPU, client_ip=None
            )
            assert progress2 is not None
        async with sm() as session:
            row = await nodes_service.report_progress(
                session, progress2, phase="driver", state="failed", message="apt install failed"
            )
            assert row.status == "failed" and row.error is not None
            assert "apt" in row.error
            assert row.error_code == "step_failed"
        async with sm() as session:
            with pytest.raises(AppError) as exc:
                await nodes_service.report_progress(
                    session, progress2, phase="driver", state="ok", message=None
                )
            assert exc.value.http_status == 404


class TestEnrollmentPool:
    """The operator picks the type; the pool is fixed when the node reports its cards."""

    @staticmethod
    async def _bootstrap(sm, tier: str, gpu_details: list[dict]) -> NodeEnrollment:
        await set_cluster_config(sm)
        async with sm() as session:
            enrollment, token = await nodes_service.create_enrollment(
                session,
                EnrollmentCreate(tier=tier, hostname="pool-node"),  # type: ignore[arg-type]
                created_by=1,
                idempotency_key=None,
            )
            assert (enrollment.tier, enrollment.pool) == (tier, None)
        async with sm() as session:
            row, _cfg, _progress, _guard = await nodes_service.bootstrap(
                session,
                token,
                hostname="pool-node",
                os_info={},
                gpu_details=gpu_details,
                client_ip=None,
            )
            return row

    @pytest.mark.parametrize(
        ("tier", "gpu_details", "pool"),
        [
            ("shared", [{"name": "NVIDIA A100-SXM4-80GB", "memory_mib": 81920}] * 8, "mig"),
            ("shared", [{"name": "NVIDIA A100", "memory_mib": 40960}], "mig"),
            ("shared", [{"name": "GA100-PCIE-64GB", "memory_mib": 65536}] * 8, "hami"),
            ("shared", [{"name": "Mystery-9000"}], "hami"),
            ("dedicated", [{"name": "NVIDIA A100-SXM4-80GB", "memory_mib": 81920}], "kata"),
            ("dedicated", [{"name": "Tesla V100-SXM2-32GB"}, {"name": "Matrox G200"}], "kata"),
            (
                "dedicated",
                [{"name": "NVIDIA Corporation GA100 [A100 SXM4 80GB] (rev a1)"}] * 4
                + [{"name": "NVIDIA Corporation GA100 [A100 NVSwitch] (rev a1)"}] * 4,
                "kata",
            ),
            ("cpu", [], "cpu"),
        ],
    )
    async def test_pool_follows_type_and_reported_model(self, sm, tier, gpu_details, pool) -> None:
        row = await self._bootstrap(sm, tier, gpu_details)
        assert (row.status, row.tier, row.pool) == ("installing", tier, pool)

    @pytest.mark.parametrize(
        ("tier", "gpu_details", "key"),
        [
            ("shared", [], "nodes.enrollNoGpu"),
            ("dedicated", [], "nodes.enrollNoGpu"),
            (
                "shared",
                [{"name": "NVIDIA GeForce RTX 4090"}, {"name": "Tesla V100-SXM2-32GB"}],
                "nodes.enrollMixedModels",
            ),
            ("dedicated", [{"name": "Mystery-9000"}], "nodes.enrollModelUnknown"),
            ("dedicated", [{"name": "GA100-PCIE-64GB"}], "nodes.enrollPassthroughUnsupported"),
        ],
    )
    async def test_cards_that_cannot_serve_the_type_fail_the_join(
        self, sm, tier, gpu_details, key
    ) -> None:
        """The join fails with the reason stored on the enrollment, and the token is spent."""
        with pytest.raises(AppError) as exc:
            await self._bootstrap(sm, tier, gpu_details)
        assert (exc.value.http_status, exc.value.message_key) == (409, key)
        async with sm() as session:
            row = (await session.execute(select(NodeEnrollment))).scalar_one()
        assert (row.status, row.pool) == ("failed", None)
        assert row.error == exc.value.message
        assert row.error_code == "type_unsupported"


class TestEnrollRouterAnonymous:
    async def test_script_served_with_api_base(self, client, sm) -> None:
        resp = await client.get("/api/v1/node-enroll/script")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/x-shellscript")
        base = get_settings().public_base_url.rstrip("/")
        assert f'API_BASE="{base}"' in resp.text
        assert resp.text.count("__API_BASE__") == 1
        assert '!= "__API_BASE__"' in resp.text
        assert "/api/v1/node-enroll/bootstrap" in resp.text

    async def test_bootstrap_and_progress_http_flow(self, client, sm) -> None:
        await set_cluster_config(sm)
        ah = await admin_headers(sm, client, role="ops")
        created = (
            await client.post(
                "/api/admin/v1/node-enrollments",
                json={"tier": "shared", "hostname": "gpu-a3-01"},
                headers=ah,
            )
        ).json()
        token = created["token"]
        bearer = {"Authorization": f"Bearer {token}"}

        assert (
            await client.post(
                "/api/v1/node-enroll/bootstrap", json={"hostname": "n1", "gpu_details": GPU}
            )
        ).status_code == 401
        assert (
            await client.post(
                "/api/v1/node-enroll/bootstrap",
                json={"hostname": "n1", "gpu_details": GPU},
                headers={"Authorization": "Bearer sdln_forged"},
            )
        ).status_code == 404

        resp = await client.post(
            "/api/v1/node-enroll/bootstrap",
            json={
                "hostname": "gpu-a3-01",
                "os_info": {"os_release": "Ubuntu 24.04", "kernel": "6.8", "arch": "x86_64"},
                "gpu_details": [{"name": "NVIDIA RTX4090"}],
            },
            headers=bearer,
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["cluster_join_token"].endswith("secrettoken")
        assert body["pool"] == "hami"
        assert body["cluster_server_url"] == "https://10.0.0.10:9345"
        assert body["progress_token"].startswith("sdlp_")
        assert len(body["script_sha256"]) == 64
        progress_bearer = {"Authorization": f"Bearer {body['progress_token']}"}

        assert (
            await client.post(
                "/api/v1/node-enroll/bootstrap",
                json={"hostname": "gpu-a3-01", "gpu_details": GPU},
                headers=bearer,
            )
        ).status_code == 404
        assert (
            await client.post(
                "/api/v1/node-enroll/progress",
                json={"phase": "driver", "state": "ok"},
                headers=bearer,
            )
        ).status_code == 404

        for phase, state in [("driver", "ok"), ("agent_install", "ok"), ("agent_start", "ok")]:
            resp = await client.post(
                "/api/v1/node-enroll/progress",
                json={"phase": phase, "state": state},
                headers=progress_bearer,
            )
            assert resp.status_code == 204, resp.text
        rows = (await client.get("/api/admin/v1/node-enrollments?active=true", headers=ah)).json()
        assert rows[0]["status"] == "joining" and rows[0]["node_name"] == "gpu-a3-01"
        assert token not in str(rows) and body["progress_token"] not in str(rows)

    async def test_bootstrap_rate_limited(self, client, sm) -> None:
        statuses = []
        for _ in range(31):
            r = await client.post(
                "/api/v1/node-enroll/bootstrap",
                json={"hostname": "n3", "gpu_details": GPU},
                headers={"Authorization": "Bearer sdln_bogus"},
            )
            statuses.append(r.status_code)
        assert statuses[:30] == [404] * 30
        assert statuses[30] == 429


class TestJoin:
    async def test_platform_labels_node_then_joins(self, client, sm) -> None:
        """Pool labels are written by the platform at join: the node registers without one, takes
        the pool its install resolved and is joined only after the full label set is written."""
        from app.core.k8s import set_orchestrator
        from app.core.k8s.base import POOL_NODE_LABEL, NodeInfo
        from app.core.k8s.fake import FakeOrchestrator
        from app.modules.nodes.patrol import node_pass

        fake = FakeOrchestrator()
        set_orchestrator(fake)
        try:
            await set_cluster_config(sm)
            ah = await admin_headers(sm, client, role="ops")
            created = (
                await client.post(
                    "/api/admin/v1/node-enrollments",
                    json={"tier": "shared", "hostname": "gpu-b1-02"},
                    headers=ah,
                )
            ).json()
            token = created["token"]
            bearer = {"Authorization": f"Bearer {token}"}
            boot = await client.post(
                "/api/v1/node-enroll/bootstrap",
                json={"hostname": "gpu-b1-02", "gpu_details": GPU},
                headers=bearer,
            )
            progress_bearer = {"Authorization": f"Bearer {boot.json()['progress_token']}"}
            await client.post(
                "/api/v1/node-enroll/progress",
                json={"phase": "agent_start", "state": "ok"},
                headers=progress_bearer,
            )

            assert (await node_pass(sm))["joined"] == 0

            fake.inject_node(
                NodeInfo(
                    name="gpu-b1-02",
                    pool_label="",
                    gpu_model_label="RTX4090",
                    gpu_total=8,
                    status="Ready",
                )
            )
            assert (await node_pass(sm))["joined"] == 1
            labels = fake.node_labels["gpu-b1-02"]
            assert labels[POOL_NODE_LABEL] == "hami"
            assert labels["nvidia.com/gpu.deploy.device-plugin"] == "false"
            rows = (await client.get("/api/admin/v1/node-enrollments", headers=ah)).json()
            assert rows[0]["status"] == "joined" and rows[0]["joined_at"] is not None

            assert (await node_pass(sm))["joined"] == 0
            nodes = (await client.get("/api/admin/v1/nodes", headers=ah)).json()
            node = next(n for n in nodes if n["name"] == "gpu-b1-02")
            assert (node["pool"], node["tier"]) == ("hami", "shared")
        finally:
            set_orchestrator(None)

    async def test_a_node_that_is_not_ready_stays_installing(self, client, sm) -> None:
        """Only a Ready node joins: an install whose node registered but never became Ready is
        not reported as done."""
        from app.core.k8s import set_orchestrator
        from app.core.k8s.base import POOL_NODE_LABEL, NodeInfo
        from app.core.k8s.fake import FakeOrchestrator
        from app.modules.nodes.patrol import node_pass

        fake = FakeOrchestrator()
        set_orchestrator(fake)
        try:
            await set_cluster_config(sm)
            ah = await admin_headers(sm, client, role="ops")
            created = (
                await client.post(
                    "/api/admin/v1/node-enrollments",
                    json={"tier": "shared", "hostname": "slow-node"},
                    headers=ah,
                )
            ).json()
            await client.post(
                "/api/v1/node-enroll/bootstrap",
                json={"hostname": "slow-node", "gpu_details": GPU},
                headers={"Authorization": f"Bearer {created['token']}"},
            )
            fake.inject_node(
                NodeInfo(name="slow-node", pool_label="", gpu_total=8, status="NotReady")
            )

            assert (await node_pass(sm))["joined"] == 0
            assert fake.node_labels["slow-node"][POOL_NODE_LABEL] == "hami"
            rows = (await client.get("/api/admin/v1/node-enrollments", headers=ah)).json()
            assert rows[0]["status"] == "installing"
        finally:
            set_orchestrator(None)

    async def test_node_self_declared_pool_is_overwritten(self, client, sm) -> None:
        """The pool the install resolved wins over a label the node arrived with; the node joins
        normally."""
        from app.core.k8s import set_orchestrator
        from app.core.k8s.base import POOL_NODE_LABEL, NodeInfo
        from app.core.k8s.fake import FakeOrchestrator
        from app.modules.nodes.patrol import node_pass

        fake = FakeOrchestrator()
        set_orchestrator(fake)
        try:
            await set_cluster_config(sm)
            ah = await admin_headers(sm, client, role="ops")
            created = (
                await client.post(
                    "/api/admin/v1/node-enrollments",
                    json={"tier": "dedicated", "hostname": "wrong-pool-node"},
                    headers=ah,
                )
            ).json()
            bearer = {"Authorization": f"Bearer {created['token']}"}
            await client.post(
                "/api/v1/node-enroll/bootstrap",
                json={"hostname": "wrong-pool-node", "gpu_details": GPU},
                headers=bearer,
            )
            fake.inject_node(
                NodeInfo(
                    name="wrong-pool-node",
                    pool_label="hami",
                    gpu_model_label="RTX4090",
                    gpu_total=8,
                    status="Ready",
                )
            )
            assert (await node_pass(sm))["joined"] == 1
            assert fake.node_labels["wrong-pool-node"][POOL_NODE_LABEL] == "kata"
            rows = (await client.get("/api/admin/v1/node-enrollments", headers=ah)).json()
            assert rows[0]["status"] == "joined"
        finally:
            set_orchestrator(None)

    async def test_expired_and_stale_heartbeat(self, client, sm) -> None:
        from datetime import timedelta

        from sqlalchemy import update

        from app.core.k8s import set_orchestrator
        from app.core.k8s.fake import FakeOrchestrator
        from app.core.timeutil import now_utc
        from app.modules.nodes.reconciler import reconcile_enrollments_once

        set_orchestrator(FakeOrchestrator())
        try:
            await set_cluster_config(sm)
            ah = await admin_headers(sm, client, role="ops")
            e1 = (
                await client.post(
                    "/api/admin/v1/node-enrollments",
                    json={"tier": "shared", "hostname": "mig-stale-1"},
                    headers=ah,
                )
            ).json()
            async with sm() as session:
                await session.execute(
                    update(NodeEnrollment)
                    .where(NodeEnrollment.id == e1["enrollment"]["id"])
                    .values(expires_at=now_utc() - timedelta(minutes=1))
                )
                await session.commit()
            e2 = (
                await client.post(
                    "/api/admin/v1/node-enrollments",
                    json={"tier": "shared", "hostname": "stale-node"},
                    headers=ah,
                )
            ).json()
            await client.post(
                "/api/v1/node-enroll/bootstrap",
                json={"hostname": "stale-node", "gpu_details": GPU},
                headers={"Authorization": f"Bearer {e2['token']}"},
            )
            async with sm() as session:
                await session.execute(
                    update(NodeEnrollment)
                    .where(NodeEnrollment.id == e2["enrollment"]["id"])
                    .values(last_report_at=now_utc() - timedelta(hours=3))
                )
                await session.commit()

            counts = await reconcile_enrollments_once(sm)
            assert counts == {"expired": 1, "failed": 1}
        finally:
            set_orchestrator(None)

    async def test_a_silent_install_whose_node_is_ready_is_not_timed_out(self, client, sm) -> None:
        """The heartbeat timeout is for machines that never arrived: a node Ready in the
        inventory keeps its install open for the join."""
        from datetime import timedelta

        from sqlalchemy import update

        from app.core.timeutil import now_utc
        from app.modules.nodes.reconciler import reconcile_enrollments_once

        await set_cluster_config(sm)
        ah = await admin_headers(sm, client, role="ops")
        created = (
            await client.post(
                "/api/admin/v1/node-enrollments",
                json={"tier": "shared", "hostname": "quiet-node"},
                headers=ah,
            )
        ).json()
        await client.post(
            "/api/v1/node-enroll/bootstrap",
            json={"hostname": "quiet-node", "gpu_details": GPU},
            headers={"Authorization": f"Bearer {created['token']}"},
        )
        await seed_node_spec(sm, node_name="quiet-node", pool="hami", status="Ready")
        async with sm() as session:
            await session.execute(
                update(NodeEnrollment)
                .where(NodeEnrollment.id == created["enrollment"]["id"])
                .values(last_report_at=now_utc() - timedelta(hours=3))
            )
            await session.commit()

        assert await reconcile_enrollments_once(sm) == {"expired": 0, "failed": 0}

    async def test_skip_locked_row_never_clobbers_concurrent_revoke(self, client, sm) -> None:
        """Reconciler FOR UPDATE SKIP LOCKED: a locked row is skipped this round; a committed
        revocation is not overwritten back to a non-terminal state."""
        from app.core.k8s import set_orchestrator
        from app.core.k8s.fake import FakeOrchestrator
        from app.modules.nodes.reconciler import reconcile_enrollments_once

        set_orchestrator(FakeOrchestrator())
        try:
            await set_cluster_config(sm)
            ah = await admin_headers(sm, client, role="ops")
            created = (
                await client.post(
                    "/api/admin/v1/node-enrollments",
                    json={"tier": "shared", "hostname": "lock-node"},
                    headers=ah,
                )
            ).json()
            eid = created["enrollment"]["id"]
            await client.post(
                "/api/v1/node-enroll/bootstrap",
                json={"hostname": "lock-node", "gpu_details": GPU},
                headers={"Authorization": f"Bearer {created['token']}"},
            )
            async with sm() as session:
                await session.execute(
                    update(NodeEnrollment)
                    .where(NodeEnrollment.id == eid)
                    .values(expires_at=now_utc() - timedelta(minutes=1))
                )
                await session.commit()

            async with sm() as locker:
                row = (
                    await locker.execute(
                        select(NodeEnrollment).where(NodeEnrollment.id == eid).with_for_update()
                    )
                ).scalar_one()
                row.status = "revoked"
                counts = await reconcile_enrollments_once(sm)
                assert counts == {"failed": 0, "expired": 0}
                await locker.commit()

            counts = await reconcile_enrollments_once(sm)
            assert counts == {"failed": 0, "expired": 0}
            rows = (await client.get("/api/admin/v1/node-enrollments", headers=ah)).json()
            assert rows[0]["status"] == "revoked"
        finally:
            set_orchestrator(None)


class TestNodeCordon:
    async def test_cordon_via_outbox_and_uncordon(self, client, sm) -> None:
        from app.core.k8s import set_orchestrator
        from app.core.k8s.fake import FakeOrchestrator
        from app.modules.nodes.patrol import node_spec_patrol

        fake = FakeOrchestrator()
        set_orchestrator(fake)
        try:
            ah = await admin_headers(sm, client, role="ops")
            await node_spec_patrol(sm)
            assert (
                await client.post(
                    "/api/admin/v1/nodes/no-such-node/cordon",
                    headers=ah,
                )
            ).status_code == 404

            resp = await client.post(
                "/api/admin/v1/nodes/fake-hami-node-1/cordon",
                headers=ah,
            )
            assert resp.status_code == 200 and resp.json()["queued"] is True
            assert "fake-hami-node-1" not in fake.cordoned_nodes
            assert await drain_strict(sm) == (1, 0)
            assert "fake-hami-node-1" in fake.cordoned_nodes
            from app.modules.nodes.patrol import node_spec_patrol

            await node_spec_patrol(sm)
            nodes = (await client.get("/api/admin/v1/nodes", headers=ah)).json()
            assert next(n for n in nodes if n["name"] == "fake-hami-node-1")["status"] == "Cordoned"

            await client.post(
                "/api/admin/v1/nodes/fake-hami-node-1/cordon",
                headers=ah,
            )
            await drain(sm)
            assert "fake-hami-node-1" in fake.cordoned_nodes
            await client.post(
                "/api/admin/v1/nodes/fake-hami-node-1/uncordon",
                headers=ah,
            )
            await drain(sm)
            assert "fake-hami-node-1" not in fake.cordoned_nodes
        finally:
            set_orchestrator(None)

    async def test_out_of_order_replay_converges_to_latest_intent(self, client, sm) -> None:
        """Out-of-order safety: the handler follows the inventory desired state, not the payload;
        the end result is still uncordon."""
        from app.core.k8s import set_orchestrator
        from app.core.k8s.fake import FakeOrchestrator
        from app.core.outbox import OutboxTask
        from app.modules.nodes.models import NodeSpec
        from app.modules.nodes.patrol import node_spec_patrol

        fake = FakeOrchestrator()
        set_orchestrator(fake)
        try:
            ah = await admin_headers(sm, client, role="ops")
            await node_spec_patrol(sm)
            await client.post(
                "/api/admin/v1/nodes/fake-hami-node-1/cordon",
                headers=ah,
            )
            async with sm() as session:
                cordon_task = (
                    await session.execute(
                        select(OutboxTask).where(OutboxTask.type == "node.cordon")
                    )
                ).scalar_one()
                cordon_task.next_retry_at = now_utc() + timedelta(hours=1)
                await session.commit()
                cordon_id = cordon_task.id
            await client.post(
                "/api/admin/v1/nodes/fake-hami-node-1/uncordon",
                headers=ah,
            )
            assert await drain(sm) == 1
            assert "fake-hami-node-1" not in fake.cordoned_nodes
            async with sm() as session:
                await session.execute(
                    update(OutboxTask)
                    .where(OutboxTask.id == cordon_id)
                    .values(next_retry_at=now_utc())
                )
                await session.commit()
            assert await drain(sm) == 1
            assert "fake-hami-node-1" not in fake.cordoned_nodes
            async with sm() as session:
                row = (
                    await session.execute(
                        select(NodeSpec).where(NodeSpec.node_name == "fake-hami-node-1")
                    )
                ).scalar_one()
                assert row.desired_unschedulable is False
        finally:
            set_orchestrator(None)


class TestNodeDecommission:
    """Node decommissioning: the node is removed for good, tokens cannot be reused."""

    @staticmethod
    async def _joined_node(client, sm, *, hostname: str, pool: str = "hami") -> dict:
        """Advance the enrollment to joined, returning the admin headers, the progress token and
        the machine's guard token."""
        from app.core.k8s import get_orchestrator
        from app.core.k8s.base import NodeInfo
        from app.modules.nodes.patrol import node_pass

        await set_cluster_config(sm)
        ah = await admin_headers(sm, client, role="ops")
        created = (
            await client.post(
                "/api/admin/v1/node-enrollments",
                json={"tier": "shared", "hostname": hostname},
                headers=ah,
            )
        ).json()
        boot = await client.post(
            "/api/v1/node-enroll/bootstrap",
            json={"hostname": hostname, "gpu_details": GPU},
            headers={"Authorization": f"Bearer {created['token']}"},
        )
        get_orchestrator().inject_node(  # type: ignore[attr-defined]
            NodeInfo(
                name=hostname,
                pool_label=pool,
                gpu_model_label="RTX4090",
                gpu_total=8,
                status="Ready",
            )
        )
        await node_pass(sm)
        return {
            "headers": ah,
            "progress_token": boot.json()["progress_token"],
            "guard": {"Authorization": f"Bearer {boot.json()['guard_token']}"},
        }

    @staticmethod
    async def _removed(sm) -> set[str]:
        async with sm() as session:
            return set((await session.execute(select(NodeRemoval.node_name))).scalars())

    async def test_decommission_revokes_token_and_deletes_node(self, client, sm) -> None:
        """Decommission: cordon desired state in the inventory, tokens void, Node deleted from the
        cluster via outbox."""
        from app.core.k8s import get_orchestrator, set_orchestrator
        from app.core.k8s.fake import FakeOrchestrator
        from app.core.outbox import OutboxTask
        from app.modules.nodes.models import NodeSpec
        from app.modules.nodes.patrol import node_spec_patrol

        fake = FakeOrchestrator()
        set_orchestrator(fake)
        try:
            ctx = await self._joined_node(client, sm, hostname="sold-node-1")
            ah = ctx["headers"]
            await node_spec_patrol(sm)

            resp = await client.post(
                "/api/admin/v1/nodes/sold-node-1/decommission",
                headers=ah,
            )
            assert resp.status_code == 200
            assert resp.json() == {
                "node_name": "sold-node-1",
                "revoked_enrollments": 1,
                "queued": True,
            }
            assert "sold-node-1" not in fake.deleted_nodes
            async with sm() as session:
                enrollment = (
                    await session.execute(
                        select(NodeEnrollment).where(NodeEnrollment.node_name == "sold-node-1")
                    )
                ).scalar_one()
                assert enrollment.status == "revoked"
                row = (
                    await session.execute(
                        select(NodeSpec).where(NodeSpec.node_name == "sold-node-1")
                    )
                ).scalar_one()
                assert row.desired_unschedulable is True and row.removed_at is not None
                types = [t.type for t in (await session.execute(select(OutboxTask))).scalars()]
                assert "node.decommission" in types
            listed = (await client.get("/api/admin/v1/nodes", headers=ah)).json()
            assert all(n["name"] != "sold-node-1" for n in listed)

            assert (
                await client.post(
                    "/api/v1/node-enroll/progress",
                    json={"phase": "waiting_node", "state": "ok"},
                    headers={"Authorization": f"Bearer {ctx['progress_token']}"},
                )
            ).status_code == 404

            assert await drain_strict(sm) == (1, 0)
            assert "sold-node-1" in fake.deleted_nodes
            assert fake.barred_node_names == {"sold-node-1"}
            assert await self._removed(sm) == {"sold-node-1"}
            assert all(n.name != "sold-node-1" for n in await get_orchestrator().list_nodes())
            await node_spec_patrol(sm)
            async with sm() as session:
                gone = await session.execute(
                    select(NodeSpec).where(NodeSpec.node_name == "sold-node-1")
                )
                assert gone.scalar_one_or_none() is None
        finally:
            set_orchestrator(None)

    async def test_decommission_replay_on_absent_node_succeeds(self, client, sm) -> None:
        """Replaying the delete on a node already gone succeeds, no dead letter."""
        from app.core.k8s import set_orchestrator
        from app.core.k8s.fake import FakeOrchestrator
        from app.core.outbox import enqueue
        from app.modules.nodes.patrol import node_spec_patrol

        fake = FakeOrchestrator()
        set_orchestrator(fake)
        try:
            ctx = await self._joined_node(client, sm, hostname="seized-node-1")
            await node_spec_patrol(sm)
            await client.post(
                "/api/admin/v1/nodes/seized-node-1/decommission",
                headers=ctx["headers"],
            )
            assert await drain_strict(sm) == (1, 0)
            async with sm() as session:
                enqueue(session, "node.decommission", {"node_name": "seized-node-1"})
                await session.commit()
            assert await drain_strict(sm) == (1, 0)
        finally:
            set_orchestrator(None)

    async def test_decommission_unknown_node_404(self, client, sm) -> None:
        """A node name missing from the inventory produces no delete task."""
        from app.core.k8s import set_orchestrator
        from app.core.k8s.fake import FakeOrchestrator

        set_orchestrator(FakeOrchestrator())
        try:
            ah = await admin_headers(sm, client, role="ops")
            resp = await client.post(
                "/api/admin/v1/nodes/no-such-node/decommission",
                headers=ah,
            )
            assert resp.status_code == 404
            assert resp.json()["message_key"] == "nodes.nodeNotFound"
            assert await drain(sm) == 0
        finally:
            set_orchestrator(None)

    async def test_removed_machine_is_told_to_uninstall(self, client, sm) -> None:
        """Fails when a removed machine never learns it must uninstall, or a machine still in
        service is told to."""
        from app.core.k8s import set_orchestrator
        from app.core.k8s.fake import FakeOrchestrator
        from app.modules.nodes.patrol import node_spec_patrol

        set_orchestrator(FakeOrchestrator())
        try:
            ctx = await self._joined_node(client, sm, hostname="guarded-node-1")
            await node_spec_patrol(sm)
            before = await client.get("/api/v1/node-enroll/state", headers=ctx["guard"])
            assert before.status_code == 200
            assert before.json() == {"node_name": "guarded-node-1", "removed": False}

            await client.post(
                "/api/admin/v1/nodes/guarded-node-1/decommission", headers=ctx["headers"]
            )
            after = await client.get("/api/v1/node-enroll/state", headers=ctx["guard"])
            assert after.json() == {"node_name": "guarded-node-1", "removed": True}

            created = (
                await client.post(
                    "/api/admin/v1/node-enrollments",
                    json={"tier": "shared", "hostname": "guarded-node-1"},
                    headers=ctx["headers"],
                )
            ).json()
            waiting = await client.get("/api/v1/node-enroll/state", headers=ctx["guard"])
            assert waiting.json()["removed"] is True
            boot = await client.post(
                "/api/v1/node-enroll/bootstrap",
                json={"hostname": "guarded-node-1", "gpu_details": GPU},
                headers={"Authorization": f"Bearer {created['token']}"},
            )
            assert boot.status_code == 200
            reinstalling = await client.get("/api/v1/node-enroll/state", headers=ctx["guard"])
            assert reinstalling.json()["removed"] is False

            for headers in (
                {"Authorization": "Bearer sdlg_not-a-token"},
                {"Authorization": f"Bearer {ctx['progress_token']}"},
                {},
            ):
                unknown = await client.get("/api/v1/node-enroll/state", headers=headers)
                assert unknown.status_code in (401, 404)
        finally:
            set_orchestrator(None)

    async def test_new_install_admits_the_node_and_a_command_alone_does_not(
        self, client, sm
    ) -> None:
        """Fails when a removed machine cannot be added back, or comes back before a new install
        command ran on it."""
        from app.core.k8s import set_orchestrator
        from app.core.k8s.fake import FakeOrchestrator
        from app.modules.nodes.patrol import node_spec_patrol

        fake = FakeOrchestrator()
        set_orchestrator(fake)
        try:
            ctx = await self._joined_node(client, sm, hostname="back-node-1")
            await node_spec_patrol(sm)
            await client.post(
                "/api/admin/v1/nodes/back-node-1/decommission", headers=ctx["headers"]
            )
            assert await drain_strict(sm) == (1, 0)
            assert fake.barred_node_names == {"back-node-1"}

            again = await client.post(
                "/api/admin/v1/node-enrollments",
                json={"tier": "shared", "hostname": "back-node-1"},
                headers=ctx["headers"],
            )
            assert again.status_code == 201
            assert await self._removed(sm) == {"back-node-1"}
            assert await drain(sm) == 0
            assert fake.barred_node_names == {"back-node-1"}

            boot = await client.post(
                "/api/v1/node-enroll/bootstrap",
                json={"hostname": "back-node-1", "gpu_details": GPU},
                headers={"Authorization": f"Bearer {again.json()['token']}"},
            )
            assert boot.status_code == 200
            assert await self._removed(sm) == set()
            assert await drain_strict(sm) == (1, 0)
            assert fake.barred_node_names == set()
        finally:
            set_orchestrator(None)

    async def test_bar_follows_the_ledger_whatever_order_tasks_replay_in(self, client, sm) -> None:
        """Fails when a replayed task re-admits a removed node, or bars or deletes one installed
        again."""
        from app.core.k8s import set_orchestrator
        from app.core.k8s.fake import FakeOrchestrator
        from app.core.outbox import enqueue
        from app.modules.nodes.patrol import node_spec_patrol

        fake = FakeOrchestrator()
        set_orchestrator(fake)
        try:
            ctx = await self._joined_node(client, sm, hostname="replay-node-1")
            await node_spec_patrol(sm)
            await client.post(
                "/api/admin/v1/nodes/replay-node-1/decommission", headers=ctx["headers"]
            )
            async with sm() as session:
                enqueue(session, "node.admit", {"node_name": "replay-node-1"})
                await session.commit()
            assert await drain_strict(sm) == (2, 0)
            assert fake.barred_node_names == {"replay-node-1"}

            again = await client.post(
                "/api/admin/v1/node-enrollments",
                json={"tier": "shared", "hostname": "replay-node-1"},
                headers=ctx["headers"],
            )
            await client.post(
                "/api/v1/node-enroll/bootstrap",
                json={"hostname": "replay-node-1", "gpu_details": GPU},
                headers={"Authorization": f"Bearer {again.json()['token']}"},
            )
            fake.deleted_nodes.clear()
            async with sm() as session:
                enqueue(session, "node.decommission", {"node_name": "replay-node-1"})
                await session.commit()
            assert await drain_strict(sm) == (2, 0)
            assert fake.barred_node_names == set()
            assert fake.deleted_nodes == set()
        finally:
            set_orchestrator(None)

    async def test_patrol_repairs_the_refusal_list(self, client, sm) -> None:
        """Fails when a refusal list that was lost or edited in the cluster stays wrong."""
        from app.core.k8s import set_orchestrator
        from app.core.k8s.fake import FakeOrchestrator
        from app.modules.nodes.patrol import node_spec_patrol

        fake = FakeOrchestrator()
        set_orchestrator(fake)
        try:
            ctx = await self._joined_node(client, sm, hostname="kept-out-node-1")
            await node_spec_patrol(sm)
            await client.post(
                "/api/admin/v1/nodes/kept-out-node-1/decommission", headers=ctx["headers"]
            )
            assert await drain_strict(sm) == (1, 0)
            fake.barred_node_names = {"never-removed-node"}

            counts = await node_spec_patrol(sm)
            assert fake.barred_node_names == {"kept-out-node-1"}
            assert counts["bar_converged"] == 2
            assert (await node_spec_patrol(sm))["bar_converged"] == 0
        finally:
            set_orchestrator(None)

    async def test_removal_voids_an_install_command_waiting_for_the_same_host(
        self, client, sm
    ) -> None:
        """Fails when an install command issued before the removal can still bring the machine
        to a cluster that refuses it."""
        from app.core.k8s import set_orchestrator
        from app.core.k8s.fake import FakeOrchestrator
        from app.modules.nodes.patrol import node_spec_patrol

        set_orchestrator(FakeOrchestrator())
        try:
            ctx = await self._joined_node(client, sm, hostname="reinstall-node-1")
            await node_spec_patrol(sm)
            waiting = (
                await client.post(
                    "/api/admin/v1/node-enrollments",
                    json={"tier": "shared", "hostname": "reinstall-node-1"},
                    headers=ctx["headers"],
                )
            ).json()
            resp = await client.post(
                "/api/admin/v1/nodes/reinstall-node-1/decommission", headers=ctx["headers"]
            )
            assert resp.json()["revoked_enrollments"] == 2
            boot = await client.post(
                "/api/v1/node-enroll/bootstrap",
                json={"hostname": "reinstall-node-1", "gpu_details": GPU},
                headers={"Authorization": f"Bearer {waiting['token']}"},
            )
            assert boot.status_code == 404
        finally:
            set_orchestrator(None)

    async def test_node_running_the_platform_cannot_be_removed(self, client, sm) -> None:
        """Fails when removing the control plane is accepted: the cluster refuses the delete and
        the node would only vanish from the list."""
        from app.core.k8s import set_orchestrator
        from app.core.k8s.base import NodeInfo
        from app.core.k8s.fake import FakeOrchestrator
        from app.modules.nodes.patrol import node_spec_patrol

        fake = FakeOrchestrator()
        set_orchestrator(fake)
        try:
            fake.inject_node(
                NodeInfo(
                    name="control-plane-1",
                    pool_label="",
                    gpu_total=0,
                    status="Ready",
                    infra=True,
                )
            )
            await node_spec_patrol(sm)
            ah = await admin_headers(sm, client, role="ops")
            listed = (await client.get("/api/admin/v1/nodes", headers=ah)).json()
            assert next(n for n in listed if n["name"] == "control-plane-1")["infra"] is True

            resp = await client.post("/api/admin/v1/nodes/control-plane-1/decommission", headers=ah)
            assert resp.status_code == 409
            assert resp.json()["message_key"] == "nodes.infraNode"
            forced = await client.post(
                "/api/admin/v1/nodes/control-plane-1/decommission?force=true", headers=ah
            )
            assert forced.status_code == 409
            assert await self._removed(sm) == set()
            assert await drain(sm) == 0
        finally:
            set_orchestrator(None)

    async def test_failed_install_can_be_dismissed(self, client, sm) -> None:
        """Fails when a failed install stays in the list of nodes being added with no way to
        clear it, or clearing it makes the machine uninstall itself."""
        await set_cluster_config(sm)
        ah = await admin_headers(sm, client, role="ops")
        created = (
            await client.post(
                "/api/admin/v1/node-enrollments",
                json={"tier": "shared", "hostname": "broken-node-1"},
                headers=ah,
            )
        ).json()
        boot = await client.post(
            "/api/v1/node-enroll/bootstrap",
            json={"hostname": "broken-node-1", "gpu_details": GPU},
            headers={"Authorization": f"Bearer {created['token']}"},
        )
        await client.post(
            "/api/v1/node-enroll/progress",
            json={"phase": "driver", "state": "failed", "message": "apt failed"},
            headers={"Authorization": f"Bearer {boot.json()['progress_token']}"},
        )
        active = (await client.get("/api/admin/v1/node-enrollments?active=true", headers=ah)).json()
        assert [e["status"] for e in active] == ["failed"]

        resp = await client.post(
            f"/api/admin/v1/node-enrollments/{created['enrollment']['id']}/revoke", headers=ah
        )
        assert resp.status_code == 200
        active = (await client.get("/api/admin/v1/node-enrollments?active=true", headers=ah)).json()
        assert active == []
        state = await client.get(
            "/api/v1/node-enroll/state",
            headers={"Authorization": f"Bearer {boot.json()['guard_token']}"},
        )
        assert state.json() == {"node_name": "broken-node-1", "removed": False}

    async def test_manual_revoke_still_rejects_terminal(self, client, sm) -> None:
        """A joined enrollment ends only with the removal of its node: a manual admin revoke is
        409."""
        from app.core.k8s import set_orchestrator
        from app.core.k8s.fake import FakeOrchestrator

        fake = FakeOrchestrator()
        set_orchestrator(fake)
        try:
            ctx = await self._joined_node(client, sm, hostname="joined-node-1")
            rows = await enrollment_rows(sm)
            resp = await client.post(
                f"/api/admin/v1/node-enrollments/{rows[0].id}/revoke",
                headers=ctx["headers"],
            )
            assert resp.status_code == 409
            assert resp.json()["message_key"] == "nodes.alreadyTerminal"
        finally:
            set_orchestrator(None)
