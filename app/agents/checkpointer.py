import asyncio

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.core.config import settings

_pool: AsyncConnectionPool | None = None
_checkpointer: AsyncPostgresSaver | None = None
_lifecycle_lock = asyncio.Lock()
_SETUP_LOCK_NAME = "cs-mentor-checkpoint-setup"


async def _setup_checkpointer(saver: AsyncPostgresSaver, pool: AsyncConnectionPool) -> None:
    # 轮询期间让连接保持空闲，避免阻塞另一个进程的 CREATE INDEX CONCURRENTLY。
    async with pool.connection() as connection:
        async with asyncio.timeout(30):
            while True:
                cursor = await connection.execute(
                    "SELECT pg_try_advisory_lock(hashtextextended(%s, 0)) AS acquired",
                    (_SETUP_LOCK_NAME,),
                )
                row = await cursor.fetchone()
                if row and row["acquired"]:
                    break
                await asyncio.sleep(0.1)
        try:
            await saver.setup()
        finally:
            await connection.execute(
                "SELECT pg_advisory_unlock(hashtextextended(%s, 0))",
                (_SETUP_LOCK_NAME,),
            )


async def init_checkpointer() -> AsyncPostgresSaver:
    """打开连接池并初始化当前进程共享的 Checkpointer。"""
    global _pool, _checkpointer

    async with _lifecycle_lock:
        if _checkpointer is not None:
            return _checkpointer

        pool = AsyncConnectionPool(
            conninfo=settings.psycopg_database_uri,
            min_size=1,
            max_size=4,
            open=False,
            kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        )
        try:
            await pool.open(wait=True)
            saver = AsyncPostgresSaver(pool)
            await _setup_checkpointer(saver, pool)
        except BaseException:
            await pool.close()
            raise

        _pool = pool
        _checkpointer = saver
        return saver


def get_checkpointer() -> AsyncPostgresSaver:
    """获取已由应用启动流程初始化的 Checkpointer。"""
    if _checkpointer is None:
        raise RuntimeError("请先启动 FastAPI 应用或调用 init_checkpointer()")
    return _checkpointer


async def close_checkpointer() -> None:
    """释放连接池并清除当前进程的 Checkpointer。"""
    global _pool, _checkpointer

    async with _lifecycle_lock:
        if _pool is not None:
            pool = _pool
            _pool = None
            _checkpointer = None
            await pool.close()
