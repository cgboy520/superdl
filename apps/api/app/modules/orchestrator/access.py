"""Instance access: the Jupyter and service hostnames, the token and environment secrets kept
on the row, the access view and the output of the workspace container.
"""

import hashlib
import hmac
import json
import secrets
import time

from fastapi import status as http_status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import logquery, loki
from app.core.config import Settings, get_settings
from app.core.crypto import decrypt_str, encrypt_str
from app.core.errors import AppError, ErrorCode
from app.core.k8s.base import WORKSPACE_CONTAINER
from app.core.logging import get_logger
from app.core.ratelimit import check_rate_limit
from app.core.timeutil import now_utc
from app.modules.orchestrator import statemachine as sm_def
from app.modules.orchestrator.models import Instance
from app.modules.orchestrator.queries import get_instance, reject_service_instance
from app.modules.orchestrator.schemas import WORKLOAD_DEV, InstanceAccessOut, InstanceLogsOut
from app.modules.orchestrator.transitions import enqueue_converge, transition
from app.modules.publicip import service as publicip_service

logger = get_logger(__name__)


def jupyter_host(instance_uuid: str, settings: Settings | None = None) -> str:
    """Instance Jupyter hostname: <jupyter_host_prefix><uuid>.<jupyter_domain_suffix>."""
    s = settings or get_settings()
    return f"{s.jupyter_host_prefix}{instance_uuid}.{s.jupyter_domain_suffix}"


def jupyter_origin(instance_uuid: str, settings: Settings | None = None) -> str:
    """Browser origin of the instance's Jupyter (with port); the HTTPRoute hostname and the SSH
    connection string use jupyter_host."""
    s = settings or get_settings()
    host = jupyter_host(instance_uuid, s)
    return (
        f"https://{host}" if s.jupyter_url_port == 443 else f"https://{host}:{s.jupyter_url_port}"
    )


def service_endpoint_host(slug: str, settings: Settings | None = None) -> str:
    """Service endpoint hostname: <slug>.<service_domain_suffix>."""
    s = settings or get_settings()
    return f"{slug}.{s.service_domain_suffix}"


def encode_token(plaintext: str, *, instance_uuid: str) -> str:
    """Stored form: AES-GCM ciphertext, AAD bound to the instance uuid."""
    return encrypt_str(plaintext, aad=f"jupyter-token:{instance_uuid}")


def token_plain(instance: Instance) -> str:
    """Read the plaintext (see encode_token)."""
    return decrypt_str(instance.jupyter_token, aad=f"jupyter-token:{instance.uuid}")


def _env_aad(instance_uuid: str) -> str:
    return f"instance-env:{instance_uuid}"


def encode_env(env: dict[str, str], secret_keys: set[str], *, instance_uuid: str) -> str:
    """Stored form of user environment variables: AES-GCM ciphertext of the JSON bundle of plaintext
    and secret entries, AAD bound to the instance uuid."""
    payload = {
        "plain": {k: v for k, v in env.items() if k not in secret_keys},
        "secret": {k: v for k, v in env.items() if k in secret_keys},
    }
    return encrypt_str(json.dumps(payload, ensure_ascii=False), aad=_env_aad(instance_uuid))


def instance_env(instance: Instance) -> tuple[dict[str, str], dict[str, str]]:
    """Read the user environment variables, returning (plaintext entries, secret entries). Two empty
    dicts when unset."""
    if not instance.env_encrypted:
        return {}, {}
    data = json.loads(decrypt_str(instance.env_encrypted, aad=_env_aad(instance.uuid)))
    return dict(data.get("plain") or {}), dict(data.get("secret") or {})


def _new_jupyter_ticket(instance: Instance, token_plain: str) -> str:
    """One-off entry ticket: code (single use) + TTL + HMAC signature (key = the Jupyter token
    itself).
    The in-image bootstrap handler verifies, redeems and sets the cookie; a token rotation voids
    every old ticket.
    """
    settings = get_settings()
    code = secrets.token_urlsafe(12)
    exp = int(time.time()) + settings.jupyter_ticket_ttl_seconds
    sig = hmac.new(token_plain.encode(), f"{code}.{exp}".encode(), hashlib.sha256).hexdigest()
    return (
        f"{jupyter_origin(instance.uuid, settings)}"
        f"/superdl-bootstrap?code={code}&exp={exp}&sig={sig}"
    )


def build_access(instance: Instance) -> InstanceAccessOut:
    """Access information: fields by form, missing entries left empty."""
    settings = get_settings()
    if instance.status != sm_def.RUNNING:
        raise AppError(ErrorCode.INSTANCE_INVALID_TRANSITION, key="orchestrator.accessNeedsRunning")
    out = InstanceAccessOut(internal_ip=instance.internal_ip)
    out.port_host = jupyter_host(instance.uuid, settings)
    if instance.with_ssh:
        out.ssh_host = out.port_host
        out.ssh_port = instance.ssh_port
        out.ssh_command = f"ssh root@{out.ssh_host} -p {instance.ssh_port}"
    if instance.workload_type == WORKLOAD_DEV:
        out.jupyter_url = _new_jupyter_ticket(instance, token_plain(instance))
    if instance.service_slug:
        out.endpoint_url = f"https://{service_endpoint_host(instance.service_slug, settings)}"
    return out


async def get_access(session: AsyncSession, user_id: int, uuid: str) -> InstanceAccessOut:
    """Fetch the instance (owner check) and assemble the access information."""
    instance = await get_instance(session, user_id, uuid)
    out = build_access(instance)
    if instance.with_ssh:
        address = await publicip_service.ssh_address(session, instance)
        if address is not None:
            out.public_ssh_command = f"ssh root@{address}"
    return out


async def strip_ssh_key_from_instances(session: AsyncSession, user_id: int, public_key: str) -> int:
    """Remove the key from the authorized_keys snapshot of every unreleased instance of the user,
    returning the instance count;
    running Pods pick it up on their next rebuild."""
    rows = list(
        (
            await session.execute(
                select(Instance).where(
                    Instance.user_id == user_id,
                    Instance.status != sm_def.RELEASED,
                )
            )
        )
        .scalars()
        .all()
    )
    stripped = 0
    for inst in rows:
        if public_key in inst.authorized_keys:
            inst.authorized_keys = [k for k in inst.authorized_keys if k != public_key]
            stripped += 1
    return stripped


async def reset_jupyter_token(session: AsyncSession, user_id: int, uuid: str) -> Instance:
    instance = await get_instance(session, user_id, uuid)
    reject_service_instance(instance)
    instance.jupyter_token = encode_token(secrets.token_urlsafe(24), instance_uuid=instance.uuid)
    if instance.status == sm_def.RUNNING:
        await transition(
            session, instance, sm_def.STOPPING, reason=sm_def.REASON_RESTART, actor="user"
        )
        enqueue_converge(session, instance)
    await session.commit()
    return instance


#: Three open log views at the console's 10 s refresh, with room for manual refreshes.
LOGS_PER_MINUTE_MAX = 20


async def read_instance_logs(
    session: AsyncSession, user_id: int, uuid: str, *, tail_lines: int
) -> "InstanceLogsOut":
    """Output of the caller's instance from the log store, in any status (read-only, not
    audited): the newest lines since the instance was created; non-owner 404."""
    instance = await get_instance(session, user_id, uuid)
    await check_rate_limit(
        f"instance-logs:{user_id}", max_attempts=LOGS_PER_MINUTE_MAX, window_seconds=60.0
    )
    try:
        lines, truncated = await logquery.tail(
            logquery.container_selector(instance.k8s_namespace, instance.uuid, WORKSPACE_CONTAINER),
            org=loki.ORG_TENANT,
            since=instance.created_at,
            now=now_utc(),
            lines=tail_lines,
        )
    except loki.LokiUnavailable as exc:
        logger.warning("instance_logs_read_failed", instance_uuid=uuid, error=str(exc))
        raise AppError(
            ErrorCode.INTERNAL,
            key="orchestrator.logsUnavailable",
            http_status=http_status.HTTP_503_SERVICE_UNAVAILABLE,
        ) from exc
    return InstanceLogsOut(lines=lines, truncated=truncated)
