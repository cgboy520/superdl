"""The check catalogue: pure functions from gathered facts to verdicts. Thresholds mirror the alert
rule named beside them (deploy/cluster/values/kps.yaml)."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal, cast

from app.core.gpu_adapter import TIERS
from app.core.outbox import TaskTypeStats
from app.core.platform_config import SETTING_SPECS, ConfigWarning
from app.core.workerstate import API_COMPONENT, ComponentLiveness, ScheduledJobRun, job_state
from app.modules.notify.schemas import JOURNEYS, journey_of
from app.workers.components import COMPONENT_OUTBOX_TYPES, SPLIT_COMPONENTS

State = Literal["ok", "degraded", "down", "unknown", "disabled"]
Level = Literal["down", "degraded", "unknown", "info"]
Section = Literal["journey", "component", "background"]

SIGNUP, PAYMENT, CREATE, BILLING, OBSERVABILITY, CERTS = JOURNEYS

SOURCE_CONFIG = "config"
SOURCE_CLUSTER = "cluster_probe"
SOURCE_DATABASE = "database"
SOURCE_PROMETHEUS = "prometheus"
SOURCE_ALERTS = "alertmanager"
SOURCE_HEARTBEAT = "heartbeat"

#: OutboxBacklogStale
QUEUE_STUCK_SECONDS = 600
#: SshPortPoolLow
PORTS_LOW_RATIO = 0.10
#: PlatformCertExpiringSoon / PlatformCertExpiringCritical
CERT_SOON_DAYS = 14
CERT_CRITICAL_DAYS = 3
#: PgBaseBackupStale / PgWalSyncStale / K3sStateBackupStale
BACKUP_MAX_AGE_SECONDS = {
    "pg_base": 8 * 86400,
    "pg_wal": 30 * 60,
    "cluster_state": 13 * 3600,
}
#: ApiHighErrorRate
AUTH_ERROR_RATIO = 0.05
AUTH_MIN_REQUESTS = 20
#: VerificationSendFailing
CODE_SEND_FAILED_MIN = 3
#: Watchdog repeats every 5 minutes.
ALERT_HEARTBEAT_MAX_AGE = timedelta(minutes=15)

SIGNUP_GROUPS = frozenset({"security", "sms", "email", "real_name", "captcha"})
CREATE_GROUPS = frozenset({"registry", "cluster", "storage"})

PAYMENT_JOBS = ("payment_reconcile", "close_expired_orders")
BILLING_JOBS = (
    "hourly_settlement",
    "daily_disk_settlement",
    "usage_aggregation",
    "balance_patrol",
    "subscription_patrol",
    "public_ip_renewal",
    "fund_reconcile",
)

COMPONENT_JOURNEY: dict[str, str] = {
    "core": BILLING,
    "tenant-mgr": CREATE,
    "node-mgr": CREATE,
    "prewarm": CREATE,
    "image-ops": CREATE,
}
CLUSTER_COMPONENT_JOURNEY: dict[str, str] = {"monitoring": OBSERVABILITY, "cert_manager": CERTS}

_RANK: dict[str, int] = {"ok": 0, "disabled": 0, "unknown": 1, "degraded": 2, "down": 3}


@dataclass(frozen=True)
class Cause:
    code: str
    level: Level
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CheckResult:
    key: str
    section: Section
    journeys: tuple[str, ...]
    state: State
    source: str
    observed_at: datetime
    causes: tuple[Cause, ...] = ()
    target: dict[str, str] | None = None


@dataclass(frozen=True)
class TierSale:
    """Sale facts of one type: pools its on-sale SKUs land in, node counts there (offline = not
    ready or lost; a node the operator stopped selling is neither ready nor offline), summed
    stock."""

    on_sale: bool = False
    pools: tuple[str, ...] = ()
    nodes_total: int = 0
    nodes_ready: int = 0
    nodes_offline: int = 0
    stock: int = 0


@dataclass(frozen=True)
class Facts:
    now: datetime
    environment: str = "dev"
    config_warnings: tuple[ConfigWarning, ...] = ()
    payment_warnings: tuple[ConfigWarning, ...] = ()
    payment_channels: int = 0
    gates: dict[str, str | None] = field(default_factory=dict)
    probed_at: datetime | None = None
    tiers: dict[str, TierSale] = field(default_factory=dict)
    components: dict[str, str] = field(default_factory=dict)
    ports_total: int = 0
    ports_free: int = 0
    liveness: dict[str, ComponentLiveness] = field(default_factory=dict)
    queue: dict[str, TaskTypeStats] = field(default_factory=dict)
    jobs: dict[str, ScheduledJobRun] = field(default_factory=dict)
    settlement: dict[str, dict[str, Any]] = field(default_factory=dict)
    firing_rules: dict[str, int] = field(default_factory=dict)
    alert_last_seen: datetime | None = None
    alertmanager_token_set: bool = True
    prometheus_url: str = ""
    signals: dict[str, float | None] | None = None
    oncall_phone: str = ""
    loki_url: str = ""
    api_warnings: tuple[dict[str, Any], ...] = ()


def rank(state: str) -> int:
    return _RANK.get(state, 0)


def worst(states: list[str]) -> State:
    """down > degraded > unknown > ok; disabled never weighs."""
    top = max(states, key=lambda s: _RANK.get(s, 0), default="ok")
    return "ok" if top == "disabled" else cast(State, top)


def _state_of(causes: list[Cause]) -> State:
    levels: list[str] = [c.level for c in causes if c.level != "info"]
    return worst(levels) if levels else "ok"


def _result(
    key: str,
    journeys: tuple[str, ...],
    causes: list[Cause],
    *,
    source: str,
    observed_at: datetime,
    section: Section = "journey",
    target: dict[str, str] | None = None,
    state: State | None = None,
) -> CheckResult:
    ordered = sorted(causes, key=lambda c: -_RANK.get(c.level, 0))
    return CheckResult(
        key=key,
        section=section,
        journeys=journeys,
        state=state or _state_of(ordered),
        source=source,
        observed_at=observed_at,
        causes=tuple(ordered),
        target=target,
    )


def _config_causes(
    warnings: tuple[ConfigWarning, ...], groups: frozenset[str] | None
) -> list[Cause]:
    out: list[Cause] = []
    for w in warnings:
        spec = SETTING_SPECS.get(w.key)
        if groups is not None and (spec is None or spec.group not in groups):
            continue
        out.append(Cause(w.code, "down" if w.level == "error" else "degraded", dict(w.params)))
    return out


def _config_target(warnings: tuple[ConfigWarning, ...], causes: list[Cause]) -> dict[str, str]:
    by_code = {w.code: w.key for w in warnings}
    first = by_code.get(causes[0].code) if causes else None
    spec = SETTING_SPECS.get(first) if first else None
    return {"kind": "platform_config", "id": spec.group if spec else ""}


def config_checks(f: Facts) -> list[CheckResult]:
    signup = _config_causes(f.config_warnings, SIGNUP_GROUPS)
    create = _config_causes(f.config_warnings, CREATE_GROUPS)
    create += [
        Cause(f"env.{w['code']}", "degraded", dict(w.get("params") or {}))
        for w in f.api_warnings
        if w.get("code") == "cluster_config_missing"
    ]
    payment = _config_causes(f.payment_warnings, None)
    if f.payment_channels == 0:
        payment.append(Cause("payment.no_channel", "down"))
    return [
        _result(
            "config.signup",
            (SIGNUP,),
            signup,
            source=SOURCE_CONFIG,
            observed_at=f.now,
            target=_config_target(f.config_warnings, signup),
        ),
        _result(
            "config.payment",
            (PAYMENT,),
            payment,
            source=SOURCE_CONFIG,
            observed_at=f.now,
            target=_config_target(f.payment_warnings, payment),
        ),
        _result(
            "config.create",
            (CREATE,),
            create,
            source=SOURCE_CONFIG,
            observed_at=f.now,
            target=_config_target(f.config_warnings, create) if create else None,
        ),
    ]


def _signal(f: Facts, name: str) -> float | None:
    return None if f.signals is None else f.signals.get(name)


def signup_checks(f: Facts) -> list[CheckResult]:
    if f.signals is None:
        return []
    causes: list[Cause] = []
    requests = _signal(f, "auth_requests_15m") or 0.0
    errors = _signal(f, "auth_errors_15m") or 0.0
    if requests >= AUTH_MIN_REQUESTS and errors / requests > AUTH_ERROR_RATIO:
        causes.append(
            Cause(
                "signup.error_ratio_high", "degraded", {"percent": round(100 * errors / requests)}
            )
        )
    failed = _signal(f, "verification_send_failed_15m") or 0.0
    if failed >= CODE_SEND_FAILED_MIN:
        causes.append(Cause("signup.code_send_failing", "degraded", {"count": round(failed)}))
    return [
        _result(
            "signup.requests",
            (SIGNUP,),
            causes,
            source=SOURCE_PROMETHEUS,
            observed_at=f.now,
            target={"kind": "logs", "id": "api"},
        )
    ]


def _jobs_check(key: str, journey: str, job_ids: tuple[str, ...], f: Facts) -> CheckResult:
    causes: list[Cause] = []
    for job_id in job_ids:
        state = job_state(f.jobs.get(job_id), f.now)
        if state == "failing":
            causes.append(Cause("job.failing", "degraded", {"job": job_id}))
        elif state == "overdue":
            causes.append(Cause("job.overdue", "degraded", {"job": job_id}))
        elif state == "never_ran":
            causes.append(Cause("job.never_ran", "info", {"job": job_id}))
    return _result(
        key,
        (journey,),
        causes,
        source=SOURCE_DATABASE,
        observed_at=f.now,
        section="background",
        target={"kind": "workers", "id": ""},
    )


def job_checks(f: Facts) -> list[CheckResult]:
    return [
        _jobs_check("jobs.payment", PAYMENT, PAYMENT_JOBS, f),
        _jobs_check("jobs.billing", BILLING, BILLING_JOBS, f),
    ]


def _alive(f: Facts, component: str) -> bool:
    row = f.liveness.get(component)
    return row is not None and row.alive > 0


def _queue_stuck_seconds(f: Facts, task_types: frozenset[str]) -> tuple[str, TaskTypeStats] | None:
    stuck = [
        (t, s)
        for t, s in f.queue.items()
        if t in task_types and s.oldest_pending_age_seconds > QUEUE_STUCK_SECONDS
    ]
    return max(stuck, key=lambda x: x[1].oldest_pending_age_seconds) if stuck else None


def _sale_blockers(f: Facts, sale: TierSale) -> list[Cause]:
    """First blocker of a type: every pool gated, storage, no node online, worker, queue."""
    gated = [f.gates.get(pool) for pool in sale.pools]
    if gated and all(reason is not None for reason in gated):
        return [Cause(f"gate.{gated[0]}", "down")]
    causes = [Cause(f"gate.{reason}", "degraded") for reason in gated if reason is not None]
    storage = f.gates.get("storage")
    if storage is not None:
        return [Cause(f"gate.{storage}", "down")]
    if sale.nodes_ready == 0 and (sale.nodes_offline or not sale.nodes_total):
        return [Cause("sell.no_ready_node", "down")]
    if not _alive(f, "tenant-mgr"):
        return [Cause("sell.worker_down", "down")]
    stuck = _queue_stuck_seconds(f, frozenset({"instance.converge"}))
    if stuck is not None:
        minutes = round(stuck[1].oldest_pending_age_seconds / 60)
        return [Cause("sell.queue_stuck", "down", {"minutes": minutes})]
    if sale.nodes_ready == 0:
        return [*causes, Cause("sell.nodes_paused", "degraded")]
    if sale.nodes_offline:
        causes.append(
            Cause(
                "sell.nodes_offline",
                "degraded",
                {"offline": sale.nodes_offline, "total": sale.nodes_total},
            )
        )
    if sale.stock == 0:
        causes.append(Cause("sell.sold_out", "degraded"))
    return causes


def sale_checks(f: Facts) -> list[CheckResult]:
    out: list[CheckResult] = []
    for tier in TIERS:
        sale = f.tiers.get(tier, TierSale())
        target = {"kind": "nodes", "id": tier}
        if not sale.on_sale:
            out.append(
                _result(
                    f"sell.{tier}",
                    (CREATE,),
                    [Cause("sell.not_on_sale", "info")],
                    source=SOURCE_DATABASE,
                    observed_at=f.now,
                    state="disabled",
                    target={"kind": "skus", "id": tier},
                )
            )
            continue
        out.append(
            _result(
                f"sell.{tier}",
                (CREATE,),
                _sale_blockers(f, sale),
                source=SOURCE_CLUSTER,
                observed_at=f.probed_at or f.now,
                target=target,
            )
        )
    return out


def ports_check(f: Facts) -> CheckResult:
    causes: list[Cause] = []
    if f.ports_total > 0:
        if f.ports_free <= 0:
            causes.append(Cause("ports.exhausted", "down"))
        elif f.ports_free / f.ports_total < PORTS_LOW_RATIO:
            causes.append(
                Cause("ports.low", "degraded", {"free": f.ports_free, "total": f.ports_total})
            )
    return _result("ports.ssh", (CREATE,), causes, source=SOURCE_DATABASE, observed_at=f.now)


def _liveness_causes(f: Facts, component: str, prefix: str) -> list[Cause]:
    row = f.liveness.get(component)
    if row is None:
        return [Cause(f"{prefix}.never_seen", "unknown")]
    if row.alive == 0:
        seen = row.last_seen_at.isoformat() if row.last_seen_at else ""
        return [Cause(f"{prefix}.down", "down", {"last_seen_at": seen})]
    return []


def worker_checks(f: Facts) -> list[CheckResult]:
    out = [
        _result(
            "api",
            (SIGNUP,),
            _liveness_causes(f, API_COMPONENT, "api"),
            source=SOURCE_HEARTBEAT,
            observed_at=f.now,
            section="background",
            target={"kind": "workers", "id": API_COMPONENT},
        )
    ]
    for component in SPLIT_COMPONENTS:
        name = component.value
        journey = COMPONENT_JOURNEY[name]
        target = {"kind": "workers", "id": name}
        out.append(
            _result(
                f"worker.{name}",
                (journey,),
                _liveness_causes(f, name, "worker"),
                source=SOURCE_HEARTBEAT,
                observed_at=f.now,
                section="background",
                target=target,
            )
        )
        causes: list[Cause] = []
        for task_type in sorted(COMPONENT_OUTBOX_TYPES[component]):
            stats = f.queue.get(task_type)
            if stats is None:
                continue
            if stats.oldest_pending_age_seconds > QUEUE_STUCK_SECONDS:
                causes.append(
                    Cause(
                        "queue.stuck",
                        "degraded",
                        {
                            "task_type": task_type,
                            "pending": stats.pending,
                            "minutes": round(stats.oldest_pending_age_seconds / 60),
                        },
                    )
                )
            if stats.dead > 0:
                causes.append(
                    Cause("queue.dead", "degraded", {"task_type": task_type, "dead": stats.dead})
                )
        out.append(
            _result(
                f"queue.{name}",
                (journey,),
                causes,
                source=SOURCE_DATABASE,
                observed_at=f.now,
                section="background",
                target={"kind": "queue", "id": name},
            )
        )
    return out


def billing_check(f: Facts) -> CheckResult:
    causes: list[Cause] = []
    gaps = 0
    for kind, row in sorted(f.settlement.items()):
        if row.get("behind"):
            causes.append(Cause("billing.settlement_behind", "degraded", {"kind": kind}))
        gaps += int(row.get("unresolved_gaps") or 0)
    if gaps:
        causes.append(Cause("billing.gaps_unresolved", "degraded", {"count": gaps}))
    return _result(
        "billing.settlement",
        (BILLING,),
        causes,
        source=SOURCE_DATABASE,
        observed_at=f.now,
        target={"kind": "finance", "id": "gaps"},
    )


def alert_checks(f: Facts) -> list[CheckResult]:
    """Firing alerts degrade their journey and never down it; rules outside the catalogue or
    without a journey do not weigh."""
    by_journey: dict[str, dict[str, int]] = {j: {} for j in JOURNEYS}
    for rule, count in f.firing_rules.items():
        journey = journey_of(rule)
        if journey in by_journey:
            by_journey[journey][rule] = count
    out: list[CheckResult] = []
    for journey, rules in by_journey.items():
        causes = (
            [
                Cause(
                    "alerts.firing",
                    "degraded",
                    {"count": sum(rules.values()), "rules": sorted(rules)},
                )
            ]
            if rules
            else []
        )
        out.append(
            _result(
                f"alerts.{journey}",
                (journey,),
                causes,
                source=SOURCE_ALERTS,
                observed_at=f.now,
                target={"kind": "alerts", "id": sorted(rules)[0] if rules else ""},
            )
        )
    return out


def _alert_delivery_causes(f: Facts) -> list[Cause]:
    if not f.alertmanager_token_set:
        return [Cause("obs.alertmanager_token_missing", "down")]
    if f.alert_last_seen is None:
        return [Cause("obs.alert_never_seen", "unknown")]
    age = f.now - f.alert_last_seen
    if age > ALERT_HEARTBEAT_MAX_AGE:
        minutes = round(age.total_seconds() / 60)
        return [Cause("obs.alert_delivery_silent", "down", {"minutes": minutes})]
    return []


def observability_checks(f: Facts) -> list[CheckResult]:
    prom: list[Cause] = []
    if f.signals is None:
        prom.append(Cause("obs.prometheus_unreachable", "down"))
    if f.environment == "prod" and (
        "localhost" in f.prometheus_url or "127.0.0.1" in f.prometheus_url
    ):
        prom.append(Cause("obs.prometheus_url_localhost", "degraded"))
    oncall = [] if f.oncall_phone else [Cause("obs.oncall_phone_empty", "info")]
    target = {"kind": "platform_config", "id": "observability"}
    return [
        _result(
            "obs.prometheus", (OBSERVABILITY,), prom, source=SOURCE_PROMETHEUS, observed_at=f.now
        ),
        _result(
            "obs.alert_delivery",
            (OBSERVABILITY,),
            _alert_delivery_causes(f),
            source=SOURCE_ALERTS,
            observed_at=f.alert_last_seen or f.now,
        ),
        _result(
            "obs.oncall",
            (OBSERVABILITY,),
            oncall,
            source=SOURCE_CONFIG,
            observed_at=f.now,
            target=target,
        ),
    ]


def logging_check(f: Facts) -> CheckResult:
    """Log collection, shown with the cluster components: off when no log service is set."""
    key, journeys = "component.logging", (OBSERVABILITY,)
    if not f.loki_url:
        return _result(
            key,
            journeys,
            [Cause("obs.loki_not_configured", "info")],
            source=SOURCE_CONFIG,
            observed_at=f.now,
            section="component",
            state="disabled",
        )
    if f.signals is None:
        return _result(
            key,
            journeys,
            [Cause("component.unknown", "unknown")],
            source=SOURCE_PROMETHEUS,
            observed_at=f.now,
            section="component",
        )
    causes = [] if (_signal(f, "loki_up") or 0) > 0 else [Cause("obs.loki_down", "degraded")]
    return _result(
        key,
        journeys,
        causes,
        source=SOURCE_PROMETHEUS,
        observed_at=f.now,
        section="component",
        target={"kind": "logs", "id": ""},
    )


def _backup_check(f: Facts, name: str) -> CheckResult:
    key = f"backup.{name}"
    age = _signal(f, f"{name}_age")
    if f.signals is None or age is None:
        return _result(
            key,
            (CERTS,),
            [Cause("backup.no_data", "info")],
            source=SOURCE_PROMETHEUS,
            observed_at=f.now,
            state="disabled",
        )
    causes = (
        [Cause("backup.stale", "degraded", {"hours": round(age / 3600)})]
        if age > BACKUP_MAX_AGE_SECONDS[name]
        else []
    )
    return _result(key, (CERTS,), causes, source=SOURCE_PROMETHEUS, observed_at=f.now)


def certs_checks(f: Facts) -> list[CheckResult]:
    days = _signal(f, "cert_min_days")
    if f.signals is None or days is None:
        cert = _result(
            "certs.platform",
            (CERTS,),
            [Cause("certs.no_data", "info")],
            source=SOURCE_PROMETHEUS,
            observed_at=f.now,
            state="disabled",
        )
    else:
        causes: list[Cause] = []
        if days < CERT_CRITICAL_DAYS:
            causes.append(Cause("certs.expiring", "down", {"days": max(round(days), 0)}))
        elif days < CERT_SOON_DAYS:
            causes.append(Cause("certs.expiring", "degraded", {"days": round(days)}))
        cert = _result(
            "certs.platform", (CERTS,), causes, source=SOURCE_PROMETHEUS, observed_at=f.now
        )
    return [cert, *(_backup_check(f, name) for name in BACKUP_MAX_AGE_SECONDS)]


def component_checks(f: Facts) -> list[CheckResult]:
    out: list[CheckResult] = []
    for key, state in f.components.items():
        causes = [] if state == "ok" else [Cause(f"component.{state}", _component_level(state))]
        journey = CLUSTER_COMPONENT_JOURNEY.get(key, CREATE)
        out.append(
            _result(
                f"component.{key}",
                (journey,) if key in CLUSTER_COMPONENT_JOURNEY else (),
                causes,
                source=SOURCE_CLUSTER,
                observed_at=f.probed_at or f.now,
                section="component",
                target={"kind": "cluster_component", "id": key},
                state="disabled" if state == "disabled" else None,
            )
        )
    return out


def _component_level(state: str) -> Level:
    if state == "disabled":
        return "info"
    return cast(Level, state) if state in ("down", "degraded", "unknown") else "unknown"


def env_check(f: Facts) -> CheckResult:
    causes = [
        Cause(
            "env.unknown_vars",
            "info",
            {"names": ", ".join((w.get("params") or {}).get("names", []))},
        )
        for w in f.api_warnings
        if w.get("code") == "unknown_superdl_env_vars"
    ]
    return _result(
        "env.config", (), causes, source=SOURCE_HEARTBEAT, observed_at=f.now, section="background"
    )


def evaluate(f: Facts) -> list[CheckResult]:
    """Every check of the catalogue for the gathered facts."""
    return [
        *config_checks(f),
        *signup_checks(f),
        *job_checks(f),
        *sale_checks(f),
        ports_check(f),
        *worker_checks(f),
        billing_check(f),
        *alert_checks(f),
        *observability_checks(f),
        logging_check(f),
        *certs_checks(f),
        *component_checks(f),
        env_check(f),
    ]
