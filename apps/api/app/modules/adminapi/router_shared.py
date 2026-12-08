"""Response / parameter helpers shared by the admin sub-routers."""

from datetime import datetime
from typing import Annotated, Any

from fastapi import Depends, Query

from app.core.params import ExportLang
from app.core.timeutil import billing_day_range, billing_local_date
from app.modules.adminapi.schemas import NoteBody

__all__ = ["DayRange", "ExportLang", "day_suffix", "note_detail", "parse_day"]


def note_detail(body: NoteBody | None, **extra: Any) -> dict[str, Any] | None:
    """Audit detail of an action with an optional note: the extra fields plus the note when one
    was given; None when there is nothing to record."""
    reason = (body.reason or "").strip() if body else ""
    detail = {**extra, **({"reason": reason} if reason else {})}
    return detail or None


def parse_day(day: str) -> tuple[datetime, datetime]:
    """YYYY-MM-DD in the billing zone → UTC [start, end); bad format → VALIDATION_ERROR."""
    return billing_day_range(day, key="adminapi.badDayFormat")


def _day_range(day: str | None = Query(default=None)) -> tuple[datetime, datetime] | None:
    """Optional day=YYYY-MM-DD (billing zone) → UTC [start, end); absent = no filter."""
    return parse_day(day) if day else None


DayRange = Annotated[tuple[datetime, datetime] | None, Depends(_day_range)]


def day_suffix(day_range: tuple[datetime, datetime] | None) -> str:
    """CSV file name suffix: the billing-zone date YYYY-MM-DD, or all."""
    return billing_local_date(day_range[0]).isoformat() if day_range else "all"
