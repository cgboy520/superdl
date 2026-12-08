"""Public schemas of health."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

HealthState = Literal["ok", "degraded", "down", "unknown", "disabled"]


class HealthCauseOut(BaseModel):
    """code names the sentence in the consoles' copy; params fill it."""

    code: str
    level: Literal["down", "degraded", "unknown", "info"]
    params: dict[str, Any] = Field(default_factory=dict)


class HealthCheckOut(BaseModel):
    key: str
    state: HealthState
    since: datetime
    observed_at: datetime
    source: str
    causes: list[HealthCauseOut] = Field(default_factory=list)
    target: dict[str, str] | None = None


class HealthJourneyOut(BaseModel):
    key: str
    state: HealthState
    since: datetime | None = None
    checks: list[HealthCheckOut] = Field(default_factory=list)


class HealthOut(BaseModel):
    """Platform verdict. stale = the sweep has not written for longer than the freshness window;
    the verdict then reads unknown, never ok."""

    state: HealthState
    evaluated_at: datetime | None = None
    stale: bool = False
    attention: int = 0
    journeys: list[HealthJourneyOut] = Field(default_factory=list)
    components: list[HealthCheckOut] = Field(default_factory=list)
    background: list[HealthCheckOut] = Field(default_factory=list)


class HealthTransitionOut(BaseModel):
    id: int
    check_key: str
    journeys: list[str] = Field(default_factory=list)
    from_state: str | None = None
    to_state: str
    cause: HealthCauseOut | None = None
    at: datetime


class HealthHistoryOut(BaseModel):
    items: list[HealthTransitionOut]
    next_cursor: str | None = None


class TierStatusOut(BaseModel):
    """Sale state of one type for the overview: state and blocker come from the sell.<tier>
    check."""

    tier: str
    state: HealthState
    blocker: HealthCauseOut | None = None


class TierOverviewOut(TierStatusOut):
    """One type on the admin overview: nodes and cards (gpu_ready = cards on Ready nodes) with
    the sale state."""

    nodes_total: int = 0
    nodes_ready: int = 0
    gpu_total: int = 0
    gpu_ready: int = 0
    gpu_used: int = 0
