"""Response / parameter helpers shared by the admin sub-routers."""

from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Annotated, Any

from fastapi import Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.email import EmailError
from app.core.errors import AppError, ErrorCode
from app.core.params import ExportLang
from app.core.timeutil import billing_day_range, billing_local_date
from app.modules.adminapi.models import AdminUser
from app.modules.adminapi.schemas import NoteBody

__all__ = [
    "DayRange",
    "ExportLang",
    "day_suffix",
    "email_test_failed",
    "note_detail",
    "operator_names",
    "parse_day",
    "with_operator_names",
]


async def operator_names(session: AsyncSession, ids: Iterable[int | None]) -> dict[int, str]:
    """Admin id → username."""
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return {}
    pairs = await session.execute(
        select(AdminUser.id, AdminUser.username).where(AdminUser.id.in_(wanted))
    )
    return {row.id: row.username for row in pairs.all()}


async def with_operator_names[T: BaseModel](
    session: AsyncSession, items: Sequence[T], **fields: str
) -> list[T]:
    """Copies of the views with operator usernames filled in: each keyword names the attribute
    receiving the username, its value the attribute holding the admin id."""
    names = await operator_names(
        session, (getattr(item, source) for item in items for source in fields.values())
    )
    return [
        item.model_copy(
            update={target: names.get(getattr(item, source)) for target, source in fields.items()}
        )
        for item in items
    ]


def note_detail(body: NoteBody | None, **extra: Any) -> dict[str, Any] | None:
    """Audit detail of an action with an optional note: the extra fields plus the note when one
    was given; None when there is nothing to record."""
    reason = (body.reason or "").strip() if body else ""
    detail = {**extra, **({"reason": reason} if reason else {})}
    return detail or None


def email_test_failed(exc: EmailError) -> AppError:
    """502 with what the mail server or the settings said."""
    return AppError(
        ErrorCode.CODE_SEND_FAILED,
        key="adminapi.emailTestFailed",
        params={"message": str(exc)},
        http_status=502,
    )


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
