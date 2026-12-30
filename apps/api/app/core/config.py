import base64
import ipaddress
import os
import re
from functools import lru_cache
from typing import Literal
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.currencies import SUPPORTED_CURRENCIES
from app.core.gpu_models import canonical_gpu_model
from app.core.registry import is_valid_image_ref

_DEV_JWT_SECRET = "dev-secret-change-me"

_URL_PATTERN = (
    r"https?://"
    r"[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*"
    r"(:\d{1,5})?"
    r"(/[A-Za-z0-9._~/-]*)?"
)
_URL_RE = re.compile(rf"^{_URL_PATTERN}$")
_NETGW_IMAGE_RE = re.compile(r"[^@\s]+/superdl-netgw@sha256:[0-9a-f]{64}")
# Kubernetes object name (RFC 1123 label), the form of a RuntimeClass name
_DNS_LABEL_RE = re.compile(r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")
# Every kata RuntimeClass starts with this: deploy/cluster/admission/tenant-restrictions.yaml admits
# tenant Pods on `nvidia` and on runtimeClassName.startsWith(KATA_RUNTIME_CLASS_PREFIX) only.
KATA_RUNTIME_CLASS_PREFIX = "kata-qemu-nvidia-gpu"
#: Most destinations of tenant_egress_allow: the node deny of the tenant policy holds one port
#: range per listed port plus two, and a Cilium port rule holds 40.
TENANT_EGRESS_ALLOW_MAX = 16
#: A certificate's common name holds 64 characters; the instance label is 32 and one dot follows.
_INSTANCE_SUFFIX_MAX = 31
_HOSTNAME_RE = re.compile(
    r"^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*(:\d{1,5})?$"
)


def decode_master_key(raw: str, *, label: str) -> bytes:
    """Decode the master key (urlsafe-base64, 32 bytes decoded); label goes into the error
    message."""
    try:
        key = base64.urlsafe_b64decode(raw)
    except ValueError as exc:
        raise ValueError(f"{label} is not valid urlsafe-base64") from exc
    if len(key) != 32:
        raise ValueError(f"{label} must decode to 32 bytes")
    return key


_WORKER_SECRET_DOMAINS: dict[str, frozenset[str]] = {
    "all": frozenset({"crypto", "cloud", "payment", "registry"}),
    "core": frozenset({"crypto", "cloud", "payment"}),
    "cluster": frozenset({"crypto", "registry"}),
    "image-ops": frozenset({"crypto", "registry"}),
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SUPERDL_", env_file=".env", extra="ignore")

    environment: Literal["dev", "test", "prod"]
    compliance_profile: Literal["none", "cn"] | None = None
    platform_currency: str = "USD"
    billing_timezone: str = "UTC"
    billing_identity_rekey: bool = False

    database_url: str = "postgresql+asyncpg://superdl:superdl@localhost:5432/superdl"
    db_pool_size: int = 10
    db_max_overflow: int = 10
    db_pool_timeout_seconds: int = 10

    jwt_secret: str = _DEV_JWT_SECRET
    jwt_issuer: str = "superdl"
    jwt_user_audience: str = "superdl:user"
    jwt_admin_audience: str = "superdl:admin"
    access_token_ttl_seconds: int = 3600
    refresh_token_ttl_seconds: int = 7 * 24 * 3600
    bcrypt_rounds: int = Field(default=12, ge=4, le=31)

    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:5174"]

    sms_code_ttl_seconds: int = 300
    sms_send_interval_seconds: int = 60

    image_upload_dir: str = "/var/lib/superdl/uploads"

    real_name_max_accounts_per_identity: int = 3

    config_encryption_key: str | None = None
    config_encryption_key_previous: str | None = None

    tenant_egress_bandwidth_mbps: int = 200
    tenant_ingress_bandwidth_mbps: int = 0

    creating_timeout_seconds: int = 300
    running_unready_timeout_seconds: int = 600
    stopping_timeout_seconds: int = 600
    releasing_timeout_seconds: int = 600
    leak_reclaim_abort_ratio: float = 0.5
    failed_retention_days: int = 7
    stopped_retention_days: int = 30
    stopped_retention_warn_days: int = 7
    jupyter_ticket_ttl_seconds: int = 60

    # Kata guest per GPU model, "MODEL=RuntimeClass[,...]" with canonical model names (e.g.
    # RTX6000D=kata-qemu-nvidia-gpu-open): a site whose kata-deploy carries more than one NVIDIA
    # guest (the closed R580 modules for Volta, the open modules for Turing and newer) names the
    # extra RuntimeClass here; models not listed run on KATA_RUNTIME_CLASS.
    kata_runtime_classes: str = ""

    k8s_backend: Literal["fake", "real"] = "fake"
    tenant_pod_cidr: str = "10.42.0.0/16"
    tenant_service_cidr: str = "10.43.0.0/16"
    # Destinations inside the private ranges that every instance may open TCP connections to (a
    # package mirror), "address[/prefix]:port[,...]"; an address may be a cluster node's.
    tenant_egress_allow: str = ""
    hami_use_gputype: bool = False
    k8s_namespace_prefix: str = "tenant-"
    k8s_platform_namespace: str = "superdl"
    k8s_connect_timeout_seconds: float = 5.0
    k8s_read_timeout_seconds: float = 30.0
    admin_host: str = "admin.superdl.example.com"
    # Further hostnames the admin console answers on, comma separated.
    admin_extra_hosts: str = ""
    admin_edge_token: str = ""
    process_role: Literal["api", "worker"] = "api"
    # Instances are <uuid>.<suffix>, service endpoints svc-<slug>.<suffix>; the TLS entry issues
    # one certificate per hostname under it.
    instance_domain_suffix: str = "app.superdl.example.com"
    # host:port of the TLS entry inside the cluster; empty = no certificate warm-up and no expiry
    # probe of the platform certificates.
    tls_edge_addr: str = ""

    netgw_image: str = ""
    netgw_max_per_user: int = Field(default=2, ge=0, le=20)
    netgw_max_per_org: int = Field(default=4, ge=0, le=20)
    netgw_max_forwards: int = Field(default=16, ge=1, le=64)
    netgw_bandwidth_mbps: int = Field(default=100, ge=0, le=10000)
    netgw_egress_ips: str = ""
    # Ports closed on every public IP, TCP and UDP (comma-separated; empty closes none).
    public_ip_blocked_ports: str = "53,80,443,445,8080,8443"

    # R9 high-speed fabric: one SR-IOV VF per GPU instance on the storage NIC, in its account's
    # VLAN (one VLAN + one /24 of fabric_subnet_pool per account, the /24 index = vlan -
    # fabric_vlan_min). Off unless fabric_enabled; fabric_user_ids limits it to the listed accounts
    # (empty = every account) while only part of the nodes carry the fabric (fabric_node_label).
    fabric_enabled: bool = False
    fabric_pools: str = "hami"
    fabric_user_ids: str = ""
    fabric_vf_resource: str = "nvidia.com/roce_vf"
    fabric_node_label: str = "superdl.io/fabric=roce"
    fabric_vlan_min: int = Field(default=2001, ge=2, le=4094)
    fabric_vlan_max: int = Field(default=3000, ge=2, le=4094)
    fabric_subnet_pool: str = "172.24.0.0/14"
    fabric_vf_max_tx_mbps: int = Field(default=50000, ge=0, le=400000)
    fabric_vlan_qos: int = Field(default=3, ge=0, le=7)
    fabric_mtu: int = Field(default=9000, ge=1280, le=9216)
    fabric_nccl_ib_tc: int = Field(default=106, ge=0, le=255)
    fabric_nccl_gid_index: int = Field(default=3, ge=0, le=255)
    # Kata pool on the fabric (pool "kata" in fabric_pools): its VFs are bound to vfio-pci on
    # nodes labelled fabric_vm_node_label and advertised as fabric_vm_vf_resource by a device
    # plugin in CDI mode (Kata cold plug looks the device up as the CDI id
    # `<resource>=<device id>`, so the resource name must equal the plugin's CDI kind
    # `<prefix>/net-pci`); the guest-side setup runs netgw_image.
    fabric_vm_vf_resource: str = "superdl.io/net-pci"
    fabric_vm_node_label: str = "superdl.io/fabric=roce-vm"

    org_max_members: int = Field(default=50, ge=2, le=500)
    org_max_pending_invitations: int = Field(default=50, ge=1, le=500)
    org_max_mounts: int = Field(default=8, ge=0, le=64)

    alertmanager_token: str | None = None

    metrics_token: str | None = None

    worker_outbox_concurrency: int = 4
    worker_heartbeat: str | None = None
    worker_metrics_port: int = 9000
    worker_component: str = "all"

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    audit_retention_days: int = 365

    prometheus_url: str = "http://localhost:9090"
    prometheus_timeout_seconds: float = 5.0
    #: Log service (Loki) the admin console reads through the API; empty = runtime logs are off.
    loki_url: str = ""
    loki_timeout_seconds: float = 10.0
    #: Days of health state history kept.
    health_history_retention_days: int = 90

    payment_mock: bool = True
    public_base_url: str = "https://api.superdl.example.com"
    web_base_url: str = "http://localhost:5173"
    recharge_order_ttl_seconds: int = 2 * 3600

    @model_validator(mode="after")
    def _validate_invariants(self) -> "Settings":
        """Validate the deployment identity, CORS, shared pools, addresses, CIDR and key formats;
        the master key and the previous key must differ."""
        self._validate_deployment_identity()
        if "*" in self.cors_origins:
            raise ValueError(
                "cors_origins must not contain the wildcard *"
                " (with allow_credentials=true it means any origin)"
            )
        if not _URL_RE.match(self.public_base_url):
            raise ValueError(
                "public_base_url is malformed: must be http(s)://<host>[:port][/path] without"
                " whitespace or shell metacharacters (pasted verbatim into node-join.sh, run as"
                " root)"
            )
        if not _URL_RE.match(self.web_base_url):
            raise ValueError("web_base_url must be http(s)://<host>[:port][/path]")
        self._validate_hostnames()
        if self.tenant_pod_cidr:
            try:
                ipaddress.ip_network(self.tenant_pod_cidr, strict=False)
            except ValueError as exc:
                raise ValueError(
                    f"tenant_pod_cidr is not a valid network: {self.tenant_pod_cidr}"
                ) from exc
        self._validate_netgw()
        self.parsed_public_ip_blocked_ports()
        self.parsed_tenant_egress_allow()
        self._validate_fabric()
        self.parsed_kata_runtime_classes()
        for name in ("config_encryption_key", "config_encryption_key_previous"):
            raw = getattr(self, name)
            if raw is not None:
                decode_master_key(raw, label=name)
        if (
            self.config_encryption_key
            and self.config_encryption_key_previous
            and self.config_encryption_key == self.config_encryption_key_previous
        ):
            raise ValueError(
                "config_encryption_key_previous equals the current master key: the rotation window"
                " must carry the OLD key; identical keys mean no rotation happened"
            )
        return self

    def _validate_hostnames(self) -> None:
        """Hostname shapes, and no browser origin under the instance suffix among the CORS origins:
        tenants serve their own pages there."""
        for name in ("instance_domain_suffix", "admin_host", "tls_edge_addr"):
            value = getattr(self, name)
            if value and not _HOSTNAME_RE.match(value):
                raise ValueError(
                    f"{name} is malformed: must be a bare hostname (port allowed),"
                    " no scheme or metacharacters"
                )
        for host in self.admin_hosts():
            if not _HOSTNAME_RE.match(host):
                raise ValueError(f"admin_extra_hosts has a malformed hostname: {host}")
        if ":" in self.instance_domain_suffix:
            raise ValueError("instance_domain_suffix takes no port: the entry serves it on 443")
        if len(self.instance_domain_suffix) > _INSTANCE_SUFFIX_MAX:
            raise ValueError(
                f"instance_domain_suffix is longer than {_INSTANCE_SUFFIX_MAX} characters:"
                " <uuid>.<suffix> must fit the 64 characters of a certificate's common name"
            )
        if self.tls_edge_addr and ":" not in self.tls_edge_addr:
            raise ValueError("tls_edge_addr must be host:port")
        suffix = f".{self.instance_domain_suffix.lower()}"
        for origin in self.cors_origins:
            host = origin.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0].lower()
            if host.endswith(suffix):
                raise ValueError(
                    f"cors_origins lists {origin}, a host under instance_domain_suffix: a tenant"
                    " page there could renew a user's session"
                )

    def _validate_netgw(self) -> None:
        """Service CIDR, gateway image shape and the displayed egress addresses."""
        try:
            ipaddress.IPv4Network(self.tenant_service_cidr, strict=False)
        except ValueError as exc:
            raise ValueError(
                f"tenant_service_cidr is not a valid IPv4 network: {self.tenant_service_cidr}"
            ) from exc
        if self.netgw_image and not is_valid_image_ref(self.netgw_image):
            raise ValueError(f"netgw_image is not a valid image reference: {self.netgw_image}")
        for ip in self.parsed_netgw_egress_ips():
            try:
                ipaddress.IPv4Address(ip)
            except ValueError as exc:
                raise ValueError(f"netgw_egress_ips has an invalid IPv4 address: {ip}") from exc

    def _validate_fabric(self) -> None:
        """VLAN range inside the subnet pool (one /24 per VLAN), node label shape, pools, ids."""
        if self.fabric_vlan_max < self.fabric_vlan_min:
            raise ValueError("fabric_vlan_max must not be below fabric_vlan_min")
        try:
            pool = ipaddress.IPv4Network(self.fabric_subnet_pool, strict=True)
        except ValueError as exc:
            raise ValueError(
                f"fabric_subnet_pool is not an IPv4 network: {self.fabric_subnet_pool}"
            ) from exc
        if pool.prefixlen > 24:
            raise ValueError("fabric_subnet_pool must be /24 or larger (one /24 per account)")
        if self.fabric_vlan_max - self.fabric_vlan_min + 1 > 2 ** (24 - pool.prefixlen):
            raise ValueError("fabric_subnet_pool holds fewer /24 networks than the VLAN range")
        self.parsed_fabric_node_label()
        self.parsed_fabric_vm_node_label()
        self.parsed_fabric_user_ids()
        if self.fabric_enabled and not self.parsed_fabric_pools():
            raise ValueError("fabric_enabled needs at least one pool in fabric_pools")
        if self.fabric_enabled and "kata" in self.parsed_fabric_pools() and not self.netgw_image:
            raise ValueError("the kata pool on the fabric needs netgw_image (its guest-side setup)")

    def parsed_fabric_pools(self) -> tuple[str, ...]:
        return tuple(p.strip() for p in self.fabric_pools.split(",") if p.strip())

    def parsed_fabric_user_ids(self) -> frozenset[int]:
        """fabric_user_ids as ids; empty = every account."""
        out: set[int] = set()
        for item in (p.strip() for p in self.fabric_user_ids.split(",")):
            if not item:
                continue
            if not item.isdigit():
                raise ValueError(f"fabric_user_ids: {item!r} is not a user id")
            out.add(int(item))
        return frozenset(out)

    def parsed_fabric_node_label(self) -> tuple[str, str]:
        """fabric_node_label as (key, value)."""
        key, sep, value = (s.strip() for s in self.fabric_node_label.partition("="))
        if not sep or not key or not value:
            raise ValueError(f"fabric_node_label is not KEY=VALUE: {self.fabric_node_label!r}")
        return key, value

    def parsed_fabric_vm_node_label(self) -> tuple[str, str]:
        """fabric_vm_node_label as (key, value)."""
        key, sep, value = (s.strip() for s in self.fabric_vm_node_label.partition("="))
        if not sep or not key or not value:
            raise ValueError(
                f"fabric_vm_node_label is not KEY=VALUE: {self.fabric_vm_node_label!r}"
            )
        return key, value

    def parsed_kata_runtime_classes(self) -> dict[str, str]:
        """kata_runtime_classes as {canonical model: RuntimeClass}; ValueError when malformed."""
        out: dict[str, str] = {}
        for item in (p.strip() for p in self.kata_runtime_classes.split(",")):
            if not item:
                continue
            model, sep, runtime_class = (s.strip() for s in item.partition("="))
            if not sep or canonical_gpu_model(model) != model:
                raise ValueError(
                    f"kata_runtime_classes: {item!r} is not MODEL=RuntimeClass with a canonical"
                    " model name"
                )
            if not _DNS_LABEL_RE.match(runtime_class) or not runtime_class.startswith(
                KATA_RUNTIME_CLASS_PREFIX
            ):
                raise ValueError(
                    f"kata_runtime_classes: {runtime_class!r} is not a RuntimeClass name starting"
                    f" with {KATA_RUNTIME_CLASS_PREFIX} (the admission policies admit only those)"
                )
            if model in out:
                raise ValueError(f"kata_runtime_classes: {model} is listed twice")
            out[model] = runtime_class
        return out

    def parsed_public_ip_blocked_ports(self) -> tuple[int, ...]:
        """public_ip_blocked_ports as sorted, distinct port numbers."""
        out: set[int] = set()
        for item in (p.strip() for p in self.public_ip_blocked_ports.split(",")):
            if not item:
                continue
            if not item.isdigit() or not 1 <= int(item) <= 65535:
                raise ValueError(f"public_ip_blocked_ports: {item!r} is not a port")
            out.add(int(item))
        return tuple(sorted(out))

    def parsed_tenant_egress_allow(self) -> tuple[tuple[str, int], ...]:
        """tenant_egress_allow as sorted, distinct (network, TCP port) pairs."""
        out: set[tuple[str, int]] = set()
        for item in (p.strip() for p in self.tenant_egress_allow.split(",")):
            if not item:
                continue
            address, _, port = item.rpartition(":")
            try:
                network = ipaddress.IPv4Network(address)
            except ValueError as exc:
                raise ValueError(
                    f"tenant_egress_allow: {item!r} is not address[/prefix]:port"
                ) from exc
            if not port.isdigit() or not 1 <= int(port) <= 65535:
                raise ValueError(f"tenant_egress_allow: {item!r} names no port")
            out.add((str(network), int(port)))
        if len(out) > TENANT_EGRESS_ALLOW_MAX:
            raise ValueError(
                f"tenant_egress_allow lists more than {TENANT_EGRESS_ALLOW_MAX} destinations"
            )
        return tuple(sorted(out))

    def admin_hosts(self) -> tuple[str, ...]:
        """Every hostname of the admin console, lower-cased, without a port."""
        listed = (self.admin_host, *self.admin_extra_hosts.split(","))
        return tuple(h.strip().split(":")[0].lower() for h in listed if h.strip())

    def parsed_netgw_egress_ips(self) -> tuple[str, ...]:
        """Public egress addresses of the gateway nodes, shown to tenants for their allow-lists."""
        return tuple(p.strip() for p in self.netgw_egress_ips.split(",") if p.strip())

    def _validate_deployment_identity(self) -> None:
        """Currency must be in the supported table; the billing timezone must be an IANA zone."""
        if self.platform_currency not in SUPPORTED_CURRENCIES:
            raise ValueError(
                f"platform_currency {self.platform_currency!r} is not supported "
                f"(one of {', '.join(sorted(SUPPORTED_CURRENCIES))})"
            )
        try:
            ZoneInfo(self.billing_timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(
                f"billing_timezone {self.billing_timezone!r} is not an IANA zone name "
                "(e.g. UTC, Asia/Shanghai, America/New_York)"
            ) from exc

    def secret_domains(self) -> frozenset[str]:
        """Secret domains mounted into this process."""
        if self.process_role == "api":
            return frozenset({"auth", "crypto", "edge", "cloud", "payment", "registry"})
        return _WORKER_SECRET_DOMAINS.get(self.worker_component, _WORKER_SECRET_DOMAINS["all"])

    @model_validator(mode="after")
    def _validate_prod(self) -> "Settings":
        """prod configuration fail-fast on the infrastructure items of this class; the platform
        settings are checked by `platform_config.assert_env_layer`.
        Four groups: process secrets / stand-ins (only the Secret domains mounted into this
        component) / database / public addresses."""
        if self.environment != "prod":
            return self
        problems = [
            *self._prod_deployment_problems(),
            *self._prod_secret_problems(),
            *self._prod_provider_problems(),
            *self._prod_database_problems(),
            *self._prod_endpoint_problems(),
        ]
        if problems:
            raise ValueError("production configuration check failed: " + "; ".join(problems))
        return self

    def _prod_deployment_problems(self) -> list[str]:
        if self.compliance_profile is None:
            return [
                "compliance_profile must be set explicitly in prod "
                "(SUPERDL_COMPLIANCE_PROFILE=none|cn; it selects which regional gates apply)"
            ]
        return []

    def _prod_secret_problems(self) -> list[str]:
        out: list[str] = []
        domains = self.secret_domains()
        if self.process_role == "api" and (
            self.jwt_secret == _DEV_JWT_SECRET
            or "change_me" in self.jwt_secret.lower()
            or len(self.jwt_secret) < 32
            or len(set(self.jwt_secret)) < 16
        ):
            out.append(
                "jwt_secret is still the development default / a placeholder / low-entropy"
                " (needs >= 32 characters with >= 16 distinct ones; generate: openssl rand -hex 32)"
            )
        if self.access_token_ttl_seconds > 3600:
            out.append("access_token_ttl_seconds exceeds the 1-hour cap")
        if self.refresh_token_ttl_seconds > 7 * 24 * 3600:
            out.append("refresh_token_ttl_seconds exceeds the 7-day cap")
        if self.bcrypt_rounds < 12:
            out.append("bcrypt_rounds below 12 (password hash too weak)")
        if not self.metrics_token:
            out.append("metrics_token unset (/metrics would be exposed without auth)")
        if self.process_role == "api" and not self.admin_edge_token:
            out.append(
                "admin_edge_token unset (admin edge shared secret: one of the two /api/admin gates)"
            )
        if "crypto" in domains and not self.config_encryption_key:
            out.append("config_encryption_key unset (master key for sensitive platform settings)")
        return out

    def _prod_provider_problems(self) -> list[str]:
        out: list[str] = []
        domains = self.secret_domains()
        if self.k8s_backend == "fake":
            out.append("k8s_backend must not be fake")
        if "payment" in domains and self.payment_mock:
            out.append("payment_mock must be false")
        if "payment" in domains and not self.web_base_url.startswith("https://"):
            out.append("web_base_url must be an https URL in prod (payment return URLs)")
        return out

    def _prod_database_problems(self) -> list[str]:
        out: list[str] = []
        if "superdl:superdl@localhost" in self.database_url:
            out.append("database_url is still the local development default")
        parsed = urlparse(self.database_url)
        if (parsed.hostname or "") not in ("localhost", "127.0.0.1", "::1"):
            sslmode = parse_qs(parsed.query).get("sslmode", [""])[0]
            if sslmode not in ("require", "verify-ca", "verify-full"):
                out.append(
                    "database_url points at a non-local PG without TLS:"
                    " add ?sslmode=require (or verify-ca/verify-full)"
                )
        return out

    def _prod_endpoint_problems(self) -> list[str]:
        out: list[str] = []
        if any("localhost" in o or "127.0.0.1" in o for o in self.cors_origins):
            out.append("cors_origins contains localhost")
        out.extend(
            f"{name} is still a placeholder domain"
            for name in (
                "instance_domain_suffix",
                "public_base_url",
                "web_base_url",
                "admin_host",
                "admin_extra_hosts",
            )
            if "example.com" in getattr(self, name)
        )
        if not self.public_base_url.startswith("https://"):
            out.append(
                "public_base_url must start with https://"
                " (the install script and enrollment tokens use it)"
            )
        if self.netgw_image and not _NETGW_IMAGE_RE.fullmatch(self.netgw_image):
            out.append(
                "netgw_image must be <registry>/<project>/superdl-netgw@sha256:<digest> in prod"
                " (the admission policy admits no other gateway image)"
            )
        return out


@lru_cache
def get_settings() -> Settings:
    return Settings()  # pyright: ignore[reportCallIssue]


def unknown_superdl_env_keys() -> list[str]:
    """SUPERDL_-prefixed environment variables matching no Settings field (WARNING only at boot)."""
    known = {f"SUPERDL_{name.upper()}" for name in Settings.model_fields}
    return sorted(k for k in os.environ if k.startswith("SUPERDL_") and k.upper() not in known)
