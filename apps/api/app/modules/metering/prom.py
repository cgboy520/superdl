"""Prometheus query client: query templates live here, injected per tenant namespace, arbitrary
PromQL is never accepted."""

from dataclasses import dataclass
from typing import Any, Literal

import httpx

from app.core.config import get_settings
from app.core.gpu_adapter import POOL_HAMI

DCGM_NODE_LABEL = "hostname"
DCGM_GPU_LABEL = "gpu"
HAMI_NS_LABEL = "namespace"
HAMI_POD_LABEL = "pod"

QUERIES = {
    "gpu_util": 'avg(DCGM_FI_DEV_GPU_UTIL{{namespace="{ns}",pod="{pod}"}})',
    "vram_used_mb": 'sum(DCGM_FI_DEV_FB_USED{{namespace="{ns}",pod="{pod}"}})',
    "cpu_pct": (
        'sum(rate(container_cpu_usage_seconds_total{{namespace="{ns}",pod="{pod}",'
        'container!=""}}[2m])) * 100'
    ),
    "mem_used_mb": (
        'sum(container_memory_working_set_bytes{{namespace="{ns}",pod="{pod}",'
        'container!=""}}) / 1024 / 1024'
    ),
}

HAMI_QUERIES = {
    "gpu_util": (
        "sum(hami_container_device_utilization_ratio"
        f'{{{{{HAMI_NS_LABEL}="{{ns}}",{HAMI_POD_LABEL}="{{pod}}"}}}})'
    ),
    "vram_used_mb": (
        f'sum(hami_vgpu_memory_used_bytes{{{{{HAMI_NS_LABEL}="{{ns}}",{HAMI_POD_LABEL}="{{pod}}"}}}})'
        " / 1024 / 1024"
    ),
}

_NODE_SEL = f'{{{{{DCGM_NODE_LABEL}="{{node}}"}}}}'
NODE_QUERIES = {
    "util": f"DCGM_FI_DEV_GPU_UTIL{_NODE_SEL}",
    "mem_used_mb": f"DCGM_FI_DEV_FB_USED{_NODE_SEL}",
    "temp": f"DCGM_FI_DEV_GPU_TEMP{_NODE_SEL}",
}
NODE_XID_QUERY = f"sum(changes(DCGM_FI_DEV_XID_ERRORS{_NODE_SEL}[24h]))"

COMPONENT_QUERIES = {
    "dcgm_sample_age": f'time() - max(timestamp(DCGM_FI_DEV_GPU_UTIL{{{DCGM_NODE_LABEL}=~".+"}}))',
    "scrape_up": "count(up == 1)",
    "scrape_total": "count(up)",
    "alerts_firing": 'count(ALERTS{alertstate="firing"})',
}

#: Instant queries the health sweep reads; each mirrors the alert rule named in the comment.
HEALTH_QUERIES = {
    # ApiHighErrorRate, narrowed to the sign-in and sign-up routes
    "auth_requests_15m": (
        'sum(increase(superdl_http_request_duration_seconds_count{route=~"/api/v1/auth/.*"}[15m]))'
    ),
    "auth_errors_15m": (
        "sum(increase(superdl_http_request_duration_seconds_count"
        '{route=~"/api/v1/auth/.*",status=~"5.."}[15m]))'
    ),
    # VerificationSendFailing
    "verification_send_failed_15m": "sum(increase(superdl_verification_send_failed_total[15m]))",
    # PlatformCertExpiringSoon / PlatformCertExpiringCritical
    "cert_min_days": "(min(superdl_cert_not_after_seconds) - time()) / 86400",
    # PgBaseBackupStale / PgWalSyncStale / K3sStateBackupStale
    "pg_base_age": "time() - max(superdl_pg_basebackup_last_success_timestamp_seconds)",
    "pg_wal_age": "time() - max(superdl_pg_wal_sync_last_success_timestamp_seconds)",
    "cluster_state_age": "time() - max(superdl_k3s_state_backup_last_success_timestamp_seconds)",
    "loki_up": 'count(up{job=~".*loki.*"} == 1)',
    "api_up": 'count(up{job=~".*superdl-api.*"} == 1)',
}

RANGE_STEPS = {"1h": "60s", "6h": "300s", "24h": "1200s", "7d": "3600s"}
#: Rate window of the monitoring panels per range; bucketed panels also step by it.
RANGE_WINDOWS = {"1h": "5m", "6h": "15m", "24h": "1h", "7d": "6h"}
_SECONDS = {"s": 1, "m": 60, "h": 3600}


def duration_seconds(value: str) -> int:
    """Seconds of a `60s` / `5m` / `6h` duration."""
    return int(value[:-1]) * _SECONDS[value[-1]]


def panel_query(template: str, window: str) -> str:
    """A panel's PromQL with its rate window filled in."""
    return template.replace("{window}", window)


@dataclass(frozen=True)
class Panel:
    """One chart of the admin monitoring page. queries: series key → PromQL where the literal
    {window} stands for the rate window (panel_query fills it in). group_by turns every returned
    series into its own series keyed by those label values. fold collapses per-node series into
    one per node type. top keeps the series with the highest latest values. bucketed steps by
    the window, so every point counts one window."""

    unit: Literal["percent", "count", "seconds", "celsius", "per_second"]
    queries: dict[str, str]
    group_by: tuple[str, ...] = ()
    fold: Literal["avg", "sum"] | None = None
    top: int | None = None
    bucketed: bool = False


_HTTP = "superdl_http_request_duration_seconds"

PANELS: dict[str, Panel] = {
    "gpu_util_by_tier": Panel(
        unit="percent",
        queries={"": f"avg by ({DCGM_NODE_LABEL}) (DCGM_FI_DEV_GPU_UTIL)"},
        group_by=(DCGM_NODE_LABEL,),
        fold="avg",
    ),
    "gpu_mem_by_tier": Panel(
        unit="percent",
        queries={
            "": (
                f"100 * sum by ({DCGM_NODE_LABEL}) (DCGM_FI_DEV_FB_USED) / sum by"
                f" ({DCGM_NODE_LABEL}) (DCGM_FI_DEV_FB_USED + DCGM_FI_DEV_FB_FREE)"
            )
        },
        group_by=(DCGM_NODE_LABEL,),
        fold="avg",
    ),
    "gpu_temp_top": Panel(
        unit="celsius",
        queries={"": f"max by ({DCGM_NODE_LABEL}, {DCGM_GPU_LABEL}) (DCGM_FI_DEV_GPU_TEMP)"},
        group_by=(DCGM_NODE_LABEL, DCGM_GPU_LABEL),
        top=5,
    ),
    "capacity_by_tier": Panel(
        unit="count",
        queries={"": "max by (tier, state) (superdl_capacity_slots)"},
        group_by=("tier", "state"),
    ),
    "nodes_ready": Panel(
        unit="count",
        queries={
            "ready": 'sum(kube_node_status_condition{condition="Ready",status="true"})',
            "total": "count(kube_node_info)",
        },
    ),
    "instances_by_status": Panel(
        unit="count",
        queries={"": "max by (status) (superdl_instances)"},
        group_by=("status",),
    ),
    "instance_create_outcomes": Panel(
        unit="count",
        queries={"": "sum by (outcome) (increase(superdl_instance_create_total[{window}]))"},
        group_by=("outcome",),
        bucketed=True,
    ),
    "instance_create_duration_p95": Panel(
        unit="seconds",
        queries={
            "p95": (
                "histogram_quantile(0.95, sum by (le)"
                " (rate(superdl_instance_create_duration_seconds_bucket[{window}])))"
            )
        },
    ),
    "signups": Panel(
        unit="count",
        queries={"signups": "sum(increase(superdl_user_signup_total[{window}]))"},
        bucketed=True,
    ),
    "verification_sends": Panel(
        unit="count",
        queries={
            "sent": "sum(increase(superdl_verification_sent_total[{window}]))",
            "failed": "sum(increase(superdl_verification_send_failed_total[{window}]))",
        },
        bucketed=True,
    ),
    "api_request_rate": Panel(
        unit="per_second", queries={"requests": f"sum(rate({_HTTP}_count[{{window}}]))"}
    ),
    "api_error_ratio": Panel(
        unit="percent",
        queries={
            "errors": (
                f'100 * sum(rate({_HTTP}_count{{status=~"5.."}}[{{window}}]))'
                f" / sum(rate({_HTTP}_count[{{window}}]))"
            )
        },
    ),
    "api_latency_p95": Panel(
        unit="seconds",
        queries={
            "p95": f"histogram_quantile(0.95, sum by (le) (rate({_HTTP}_bucket[{{window}}])))"
        },
    ),
    "queue_backlog": Panel(
        unit="count",
        queries={"": "sum by (status) (max by (task_type, status) (superdl_outbox_tasks))"},
        group_by=("status",),
    ),
    "queue_oldest_age": Panel(
        unit="seconds",
        queries={"oldest": "max(superdl_outbox_pending_oldest_age_seconds)"},
    ),
    "ssh_port_pool": Panel(
        unit="count",
        queries={"": "max by (state) (superdl_ssh_port_pool_ports)"},
        group_by=("state",),
    ),
    "settlement_lag": Panel(
        unit="count",
        queries={"": "max by (kind) (superdl_settlement_lag_windows)"},
        group_by=("kind",),
    ),
}

_client: httpx.AsyncClient | None = None


def get_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        settings = get_settings()
        _client = httpx.AsyncClient(
            base_url=settings.prometheus_url, timeout=settings.prometheus_timeout_seconds
        )
    return _client


def set_client(client: httpx.AsyncClient | None) -> None:
    """Replace the global HTTP client; after None the next access rebuilds it."""
    global _client
    _client = client


async def close_client() -> None:
    """lifespan teardown: close the global client's connection pool."""
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


class PrometheusUnavailable(Exception):
    pass


def _extract_result(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Validate and extract data.result; malformed shapes become PrometheusUnavailable."""
    if data.get("status") != "success":
        raise PrometheusUnavailable(str(data))
    try:
        return list(data["data"]["result"])
    except (KeyError, TypeError) as exc:
        raise PrometheusUnavailable(f"malformed prometheus response: {exc}") from exc


def _extract_points(series: dict[str, Any]) -> list[tuple[float, float]]:
    """Extract a single series [(unix_ts, value)]; malformed shapes become PrometheusUnavailable."""
    try:
        return [(float(ts), float(v)) for ts, v in series["values"]]
    except (KeyError, TypeError, ValueError) as exc:
        raise PrometheusUnavailable(f"malformed prometheus series: {exc}") from exc


async def _get(path: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    """GET the Prometheus HTTP API and extract data.result;
    network / status / payload-shape errors all become PrometheusUnavailable."""
    try:
        resp = await get_client().get(path, params=params)
        resp.raise_for_status()
        data: dict[str, Any] = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise PrometheusUnavailable(str(exc)) from exc
    return _extract_result(data)


async def query_range(
    metric: str, ns: str, pod: str, *, start: float, end: float, step: str
) -> list[tuple[float, float]]:
    """Return [(unix_ts, value)]; Prometheus unavailable raises PrometheusUnavailable."""
    results = await query_range_raw(
        QUERIES[metric].format(ns=ns, pod=pod), start=start, end=end, step=step
    )
    return _extract_points(results[0]) if results else []


async def query_range_raw(
    promql: str, *, start: float, end: float, step: str
) -> list[dict[str, Any]]:
    """Raw query_range result list (allow-listed templates, already formatted)."""
    return await _get(
        "/api/v1/query_range", {"query": promql, "start": start, "end": end, "step": step}
    )


async def query_range_multi(
    promql: str, *, start: float, end: float, step: str, group_label: str = DCGM_GPU_LABEL
) -> list[tuple[str, list[tuple[float, float]]]]:
    """group_label and data points per series, sorted by label string length then
    lexicographically."""
    results = await query_range_raw(promql, start=start, end=end, step=step)
    out: list[tuple[str, list[tuple[float, float]]]] = []
    for r in results:
        label = str(r.get("metric", {}).get(group_label, ""))
        out.append((label, [(float(ts), float(v)) for ts, v in r.get("values", [])]))
    out.sort(key=lambda x: (len(x[0]), x[0]))
    return out


async def query_range_series(
    promql: str, *, start: float, end: float, step: str, labels: tuple[str, ...]
) -> list[tuple[tuple[str, ...], list[tuple[float, float]]]]:
    """Every returned series with the values of `labels`, in the order Prometheus sent them."""
    results = await query_range_raw(promql, start=start, end=end, step=step)
    return [
        (tuple(str(r.get("metric", {}).get(label, "")) for label in labels), _extract_points(r))
        for r in results
    ]


async def query_instant(promql: str) -> float | None:
    """Scalar value of the first series of an instant query; None without data."""
    results = await _get("/api/v1/query", {"query": promql})
    if not results:
        return None
    try:
        return float(results[0]["value"][1])
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise PrometheusUnavailable(f"malformed prometheus response: {exc}") from exc


async def query_instance_metric(
    metric: str, ns: str, pod: str, *, pool_label: str | None, start: float, end: float, step: str
) -> list[tuple[float, float]]:
    """Query instance metrics; in the hami pool GPU metrics prefer the HAMi templates and fall back
    to the defaults when empty."""
    if pool_label == POOL_HAMI and metric in HAMI_QUERIES:
        promql = HAMI_QUERIES[metric].format(ns=ns, pod=pod)
        results = await query_range_raw(promql, start=start, end=end, step=step)
        if results:
            return _extract_points(results[0])
    return await query_range(metric, ns, pod, start=start, end=end, step=step)
