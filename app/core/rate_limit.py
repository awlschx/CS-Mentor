import asyncio
import logging
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer

from app.core import redis as redis_mod
from app.core.config import settings
from app.core.redis import (
    get_redis_client,
    is_redis_circuit_open,
    mark_redis_failure,
    reset_redis_circuit,
)
from app.core.security import decode_access_token

logger = logging.getLogger("cs_mentor.rate_limit")

SESSION_LOCK_PREFIX = "cs_mentor:lock:"
RATE_LIMIT_PREFIX = "cs_mentor:ratelimit:"

# 仅当锁当前持有者标识与本人一致时才原子删除，彻底杜绝超时后误删他人新锁
UNLOCK_COMPARE_AND_DELETE_LUA = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
else
    return 0
end
"""

# 单次往返原子执行计数自增 + 首次设置过期时间 + 异常永生键自愈
INCR_WITH_WINDOW_LUA = """
local current = redis.call("INCR", KEYS[1])
if current == 1 then
    redis.call("EXPIRE", KEYS[1], tonumber(ARGV[1]))
end
local ttl = redis.call("TTL", KEYS[1])
if ttl < 0 then
    redis.call("EXPIRE", KEYS[1], tonumber(ARGV[1]))
    ttl = tonumber(ARGV[1])
end
return {current, ttl}
"""

_local_session_locks: dict[str, asyncio.Lock] = {}

_token_extractor = OAuth2PasswordBearer(
    tokenUrl=f"{settings.API_V1_PREFIX}/auth/token",
    auto_error=False,
)


class SessionBusyError(RuntimeError):
    """同一有状态 Agent 会话存在尚未执行完毕的并发推进请求。"""


class SessionLockLease:
    """可跨函数移交生命周期的会话锁租约（支持 FastAPI StreamingResponse 生成器托管释放）。"""

    def __init__(
        self,
        *,
        resource_name: str,
        local_lock: asyncio.Lock,
        lock_key: str,
        owner_token: str,
        redis_acquired: bool,
    ) -> None:
        self.resource_name = resource_name
        self._local_lock = local_lock
        self._lock_key = lock_key
        self.owner_token = owner_token
        self._redis_acquired = redis_acquired
        self._released = False

    async def release(self) -> None:
        if self._released:
            return
        self._released = True
        if self._redis_acquired:
            try:
                await release_redis_lock_safely(
                    get_redis_client(), self._lock_key, self.owner_token
                )
            except Exception as exc:
                logger.debug("Redis 分布式锁释放跳过 (%s): %s", self._lock_key, exc)
        if self._local_lock.locked():
            self._local_lock.release()
        if not self._local_lock.locked():
            _local_session_locks.pop(self.resource_name, None)


async def release_redis_lock_safely(client: Any, lock_key: str, owner_token: str) -> int:
    """使用 Lua 脚本校验 owner_token 后原子释放 Redis 分布式锁。"""
    res = await client.eval(UNLOCK_COMPARE_AND_DELETE_LUA, 1, lock_key, owner_token)
    return int(res or 0)


async def acquire_session_lock_lease(
    resource_name: str,
    *,
    ttl_seconds: int = 60,
) -> SessionLockLease:
    """立即尝试非阻塞获取会话互斥锁并返回租约对象；已被占用时抛出 SessionBusyError。"""
    local_lock = _local_session_locks.get(resource_name)
    if local_lock is None:
        local_lock = asyncio.Lock()
        _local_session_locks[resource_name] = local_lock

    if local_lock.locked():
        raise SessionBusyError("当前会话正在处理上一条请求，请勿重复提交。")

    await local_lock.acquire()
    lock_key = f"{SESSION_LOCK_PREFIX}{resource_name}"
    owner_token = uuid.uuid4().hex
    redis_acquired = False

    try:
        client = get_redis_client()
        if not (client is redis_mod._redis_client and is_redis_circuit_open()):
            try:
                acquired = await client.set(lock_key, owner_token, nx=True, ex=ttl_seconds)
                if not acquired:
                    raise SessionBusyError("当前会话正在处理上一条请求，请勿重复提交。")
                redis_acquired = True
                reset_redis_circuit()
            except SessionBusyError:
                raise
            except Exception as exc:
                if client is redis_mod._redis_client:
                    mark_redis_failure()
                logger.debug("Redis 分布式锁降级为进程内互斥锁 (%s): %s", lock_key, exc)
    except BaseException:
        local_lock.release()
        if not local_lock.locked():
            _local_session_locks.pop(resource_name, None)
        raise

    return SessionLockLease(
        resource_name=resource_name,
        local_lock=local_lock,
        lock_key=lock_key,
        owner_token=owner_token,
        redis_acquired=redis_acquired,
    )


@asynccontextmanager
async def acquire_session_lock(
    resource_name: str,
    *,
    ttl_seconds: int = 60,
) -> AsyncIterator[str]:
    """为有状态 LangGraph 会话加非阻塞互斥锁（进程内 Lock + 服务端 Redis SET NX EX 双层保护）。"""
    lease = await acquire_session_lock_lease(resource_name, ttl_seconds=ttl_seconds)
    try:
        yield lease.owner_token
    finally:
        await lease.release()


def _resolve_caller_identity(request: Request, token: str | None) -> str:
    if token:
        try:
            user_sub = decode_access_token(token)
            return f"user:{user_sub}"
        except ValueError:
            pass
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    client_host = forwarded or (request.client.host if request.client else "unknown")
    return f"ip:{client_host}"


async def enforce_rate_limit(
    *,
    scope: str,
    caller_id: str,
    max_requests: int,
    window_seconds: int = 60,
) -> None:
    """在 Redis 上执行原子窗口限流；超限抛出 429，Redis 故障时自动 Fail-Open 放行。"""
    if not settings.RATE_LIMIT_ENABLED or max_requests <= 0:
        return

    key = f"{RATE_LIMIT_PREFIX}{scope}:{caller_id}"
    client = get_redis_client()
    if client is redis_mod._redis_client and is_redis_circuit_open():
        return
    try:
        raw_res = await client.eval(INCR_WITH_WINDOW_LUA, 1, key, window_seconds)
        reset_redis_circuit()
        current_count = int(raw_res[0])
        remaining_ttl = max(1, int(raw_res[1]))
    except Exception as exc:
        if client is redis_mod._redis_client:
            mark_redis_failure()
        logger.debug("Redis 限流检查跳过 Fail-Open (%s): %s", key, exc)
        return

    if current_count > max_requests:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"AI 接口请求过于频繁（限额 {max_requests} 次/{window_seconds}秒），请在 {remaining_ttl} 秒后重试。",
            headers={
                "Retry-After": str(remaining_ttl),
                "X-RateLimit-Limit": str(max_requests),
                "X-RateLimit-Remaining": "0",
            },
        )


def RateLimit(
    scope: str,
    *,
    max_requests: int | None = None,
    window_seconds: int = 60,
) -> Callable[..., Any]:
    """FastAPI 路由限流依赖工厂：保护高成本 LLM / ASR / RAG 生成接口免受恶意刷量。"""

    async def _dependency(
        request: Request,
        token: Annotated[str | None, Depends(_token_extractor)] = None,
    ) -> None:
        effective_max = settings.AI_RATE_LIMIT_PER_MINUTE if max_requests is None else max_requests
        caller_id = _resolve_caller_identity(request, token)
        await enforce_rate_limit(
            scope=scope,
            caller_id=caller_id,
            max_requests=effective_max,
            window_seconds=window_seconds,
        )

    return Depends(_dependency)
