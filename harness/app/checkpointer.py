"""LangGraph checkpoint lifecycle for the Harness-owned PostgreSQL database.

Hard boundary: this checkpointer uses ``HARNESS_DATABASE_URL`` / ``harness_database_url`` only.
It never reads Kernel connection settings and never touches Kernel tables. The LangGraph
checkpoint tables are created by ``AsyncPostgresSaver.setup()`` inside the Harness database.
"""
from __future__ import annotations

import logging
from typing import Any

from app.config import HarnessSettings, get_harness_settings

logger = logging.getLogger(__name__)


def checkpointer_connection_kwargs() -> dict[str, Any]:
    """psycopg v3 connection kwargs required by LangGraph's AsyncPostgresSaver.

    ``autocommit=True`` avoids idle-in-transaction locks; ``prepare_threshold=0`` prevents
    prepared statement conflicts when PgBouncer / pooled connections are used.
    """
    return {'autocommit': True, 'prepare_threshold': 0}


class PostgresCheckpointerLifecycle:
    """Owns the AsyncConnectionPool + AsyncPostgresSaver for one Harness process."""

    def __init__(
        self,
        dsn: str,
        *,
        pool_size: int = 5,
        pool_factory: Any | None = None,
        saver_factory: Any | None = None,
    ) -> None:
        if not dsn:
            raise ValueError('Harness checkpointer DSN 不能为空')
        self.dsn = dsn
        self.pool_size = max(1, int(pool_size))
        self._pool_factory = pool_factory
        self._saver_factory = saver_factory
        self._pool: Any | None = None
        self._saver: Any | None = None

    @classmethod
    def from_settings(cls, settings: HarnessSettings | None = None, **kwargs: Any) -> 'PostgresCheckpointerLifecycle':
        settings = settings or get_harness_settings()
        return cls(
            settings.harness_psycopg_dsn(),
            pool_size=settings.harness_checkpointer_pool_size,
            **kwargs,
        )

    @property
    def checkpointer(self) -> Any | None:
        return self._saver

    async def open(self) -> Any:
        if self._saver is not None:
            return self._saver
        from psycopg.rows import dict_row
        from psycopg_pool import AsyncConnectionPool
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        pool_factory = self._pool_factory or AsyncConnectionPool
        saver_factory = self._saver_factory or AsyncPostgresSaver
        kwargs = checkpointer_connection_kwargs()
        kwargs['row_factory'] = dict_row
        pool = pool_factory(
            conninfo=self.dsn,
            min_size=1,
            max_size=self.pool_size,
            open=False,
            kwargs=kwargs,
        )
        await pool.open(wait=True)
        try:
            saver = saver_factory(pool)
            await saver.setup()
        except Exception:
            await pool.close()
            raise
        self._pool = pool
        self._saver = saver
        logger.info('LangGraph AsyncPostgresSaver ready (harness database only)')
        return saver

    async def close(self) -> None:
        saver = self._saver
        pool = self._pool
        self._saver = None
        self._pool = None
        if saver is not None:
            conn = getattr(saver, 'conn', None)
            close = getattr(conn, 'close', None)
            if close is not None and conn is not pool:
                try:
                    result = close()
                    if hasattr(result, '__await__'):
                        await result
                except Exception:  # pragma: no cover - defensive shutdown
                    logger.debug('checkpointer connection close skipped', exc_info=True)
        if pool is not None:
            close = getattr(pool, 'close', None)
            if close is not None:
                try:
                    result = close()
                    if hasattr(result, '__await__'):
                        await result
                except Exception:  # pragma: no cover - defensive shutdown
                    logger.debug('checkpointer pool close skipped', exc_info=True)
