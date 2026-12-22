"""Transaction-boundary primitives for the application database.

The architectural rule is simple:

* an ``async with SessionLocal()`` / ``async with WorkerSession()`` block is one
  transaction boundary;
* normal service code calls ``flush()`` when it needs generated ids, but does not
  commit;
* ``commit_phase()`` is reserved for the few flows that deliberately end a
  transaction before a network call or another long-running phase.

``TransactionalAsyncSession`` implements the boundary in ``__aexit__`` so every
existing session context (API dependency, worker handler step, graph runtime)
gets the same semantics without an extra wrapper layer.
"""

from __future__ import annotations

from types import TracebackType
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession


class TransactionalAsyncSession(AsyncSession):
    """Async session whose context manager owns exactly one transaction."""

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        try:
            if exc_type is None:
                await self.commit()
            else:
                await self.rollback()
        finally:
            await self.close()


async def commit_phase(session: AsyncSession) -> None:
    """Explicitly close one transaction phase before external I/O.

    Do not use this as a convenience replacement for service-level commits.
    Normal reads/writes stay inside the surrounding session context and are
    committed once by ``TransactionalAsyncSession.__aexit__``.
    """

    await session.commit()


def session_info(session: AsyncSession) -> dict[str, Any]:
    """Expose the SQLAlchemy session info bag with a stable type for mypy."""

    return session.sync_session.info


__all__ = ["TransactionalAsyncSession", "commit_phase", "session_info"]
