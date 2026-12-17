"""Allocating a numbered resource (an address, a VLAN): one writer per scope, the lowest free
value. The table's unique key stays the backstop."""

from collections.abc import Iterable

from sqlalchemy import Select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.locks import LockKey, xact_lock


async def lowest_free[T](
    session: AsyncSession,
    key: LockKey,
    scope: int,
    candidates: Iterable[T],
    taken: Select[T],
) -> T | None:
    """The lowest candidate the scope does not hold, None when it is full. The scope stays locked
    until the transaction ends: the caller inserts the result in the same transaction."""
    await xact_lock(session, key, scope)
    held = set((await session.scalars(taken)).all())
    return next((c for c in candidates if c not in held), None)
