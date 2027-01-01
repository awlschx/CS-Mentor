import json
import logging
import time
from typing import Any

import redis.asyncio as aioredis

from app.core.config import settings

logger = logging.getLogger("cs_mentor.redis")

KNOWLEDGE_TREE_CACHE_PREFIX = "cs_mentor:knowledge_tree:"

_redis_client: aioredis.Redis | None = None
_redis_down_until: float = 0.0
_CIRCUIT_COOLDOWN_SECONDS = 10.0


def is_redis_circuit_open() -> bool:
    return time.monotonic() < _redis_down_until


def mark_redis_failure() -> None:
    global _redis_down_until
    _redis_down_until = time.monotonic() + _CIRCUIT_COOLDOWN_SECONDS


def reset_redis_circuit() -> None:
    global _redis_down_until
    _redis_down_until = 0.0


def get_redis_client() -> aioredis.Redis:
    global _redis_client
    if _redis_client is None:
        _redis_client = aioredis.from_url(
            settings.REDIS_URL,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=0.35,
            socket_timeout=0.5,
        )
    return _redis_client


async def ping_redis() -> bool:
    try:
        client = get_redis_client()
        return bool(await client.ping())
    except Exception:
        return False


async def cache_get_json(key: str) -> dict[str, Any] | None:
    """读取服务端 Redis JSON 缓存；若 Redis 未启动或处于短时熔断期，静默返回 None 穿透回查数据库。"""
    client = get_redis_client()
    if client is _redis_client and is_redis_circuit_open():
        return None
    try:
        raw = await client.get(key)
        reset_redis_circuit()
        return json.loads(raw) if raw else None
    except Exception as exc:
        if client is _redis_client:
            mark_redis_failure()
        logger.debug("Redis 读取降级跳过 (%s): %s", key, exc)
        return None


async def cache_set_json(
    key: str,
    payload: dict[str, Any],
    *,
    ttl_seconds: int = 600,
) -> None:
    """写入服务端 Redis JSON 缓存并设置过期时间；写入异常不影响主业务响应。"""
    client = get_redis_client()
    if client is _redis_client and is_redis_circuit_open():
        return
    try:
        await client.set(
            key,
            json.dumps(payload, ensure_ascii=False),
            ex=ttl_seconds,
        )
        reset_redis_circuit()
    except Exception as exc:
        if client is _redis_client:
            mark_redis_failure()
        logger.debug("Redis 写入降级跳过 (%s): %s", key, exc)


async def cache_delete_prefix(prefix: str) -> int:
    """使用非阻塞游标 scan_iter 按前缀批量失效缓存键。"""
    client = get_redis_client()
    if client is _redis_client and is_redis_circuit_open():
        return 0
    try:
        keys = [k async for k in client.scan_iter(match=f"{prefix}*")]
        deleted = int(await client.delete(*keys)) if keys else 0
        reset_redis_circuit()
        return deleted
    except Exception as exc:
        if client is _redis_client:
            mark_redis_failure()
        logger.debug("Redis 缓存失效跳过 (%s*): %s", prefix, exc)
        return 0


async def close_redis() -> None:
    global _redis_client
    client = _redis_client
    _redis_client = None
    if client is not None:
        try:
            await client.aclose()
        except RuntimeError:
            # 跨异步测试事件循环清理时，若旧事件循环已关闭则忽略底层连接池关闭异常
            pass
