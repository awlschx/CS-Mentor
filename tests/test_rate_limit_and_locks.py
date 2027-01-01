import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.deps import get_db_session
from app.core.config import settings
from app.core.rate_limit import (
    SessionBusyError,
    acquire_session_lock,
    enforce_rate_limit,
    release_redis_lock_safely,
)
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models.interview import InterviewSession, InterviewTurn
from app.models.user import User


class _FakeRedisEvalStore:
    """精确模拟 Redis 单线程原子 SET NX EX 与 Lua (解锁比对 / 限流计数) 行为。"""

    def __init__(self) -> None:
        self.kv: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    async def set(self, key: str, value: str, *, nx: bool = False, ex: int | None = None) -> bool:
        if nx and key in self.kv:
            return False
        self.kv[key] = value
        if ex is not None:
            self.ttls[key] = ex
        return True

    async def eval(self, script: str, numkeys: int, *keys_and_args: Any) -> Any:
        assert numkeys == 1
        key = str(keys_and_args[0])
        arg = keys_and_args[1]
        if 'redis.call("get"' in script:
            # UNLOCK_COMPARE_AND_DELETE_LUA
            if self.kv.get(key) == str(arg):
                self.kv.pop(key, None)
                self.ttls.pop(key, None)
                return 1
            return 0
        # INCR_WITH_WINDOW_LUA
        window = int(arg)
        curr = int(self.kv.get(key, "0")) + 1
        self.kv[key] = str(curr)
        if curr == 1 or self.ttls.get(key, -1) < 0:
            self.ttls[key] = window
        return [curr, self.ttls[key]]


@pytest.mark.asyncio
async def test_lua_compare_and_delete_never_deletes_another_owners_lock() -> None:
    fake_redis = _FakeRedisEvalStore()
    lock_key = "cs_mentor:lock:interview:demo"

    # 请求 A 的锁已过期易主给请求 B
    await fake_redis.set(lock_key, "owner_B_token", nx=True, ex=60)

    # 请求 A 迟到进入 finally 尝试拿旧 token 解锁 -> 必须返回 0 且保留 B 的锁
    deleted_by_a = await release_redis_lock_safely(fake_redis, lock_key, "stale_owner_A_token")
    assert deleted_by_a == 0
    assert fake_redis.kv[lock_key] == "owner_B_token"

    # 请求 B 自己正常结束解锁 -> 返回 1 并删除键
    deleted_by_b = await release_redis_lock_safely(fake_redis, lock_key, "owner_B_token")
    assert deleted_by_b == 1
    assert lock_key not in fake_redis.kv


@pytest.mark.asyncio
async def test_session_mutex_blocks_concurrent_double_submit_on_same_interview() -> None:
    """并发双击提交同一场模拟面试回答时，第二个请求立即被互斥锁拦截返回 409，绝不重复驱动状态图。"""
    fake_redis = _FakeRedisEvalStore()

    with patch("app.core.rate_limit.get_redis_client", return_value=fake_redis):
        async with acquire_session_lock("interview:same_session_123"):
            with pytest.raises(SessionBusyError):
                async with acquire_session_lock("interview:same_session_123"):
                    pass  # pragma: no cover

        # 第一个请求退出上下文释放锁后，下一轮提交可正常获取锁
        async with acquire_session_lock("interview:same_session_123") as new_token:
            assert len(new_token) == 32


@pytest.mark.asyncio
async def test_http_double_submit_and_rate_limit_429_contract() -> None:
    dummy_session = AsyncMock()

    async def _override_db():
        yield dummy_session

    app.dependency_overrides[get_db_session] = _override_db
    fake_redis = _FakeRedisEvalStore()
    now = datetime.now(UTC)
    uid = uuid.uuid4()
    sid = uuid.uuid4()
    fake_user = User(
        id=uid,
        email="lock_user@csmentor.dev",
        username="lock_user",
        hashed_password=hash_password("Secret123!"),
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    fake_iv = InterviewSession(
        id=sid,
        user_id=uid,
        thread_id="iv_lock_thread",
        target_role="Agent 工程师",
        focus_subjects=["llm_agent"],
        max_turns=2,
        current_turn=1,
        current_difficulty=3,
        status="in_progress",
        turns=[
            InterviewTurn(
                id=uuid.uuid4(),
                session_id=sid,
                turn_index=1,
                followup_depth=0,
                is_followup=False,
                difficulty=3,
                question="首题",
                question_context={"scoring_rubric": ["要点1"]},
                answer=None,
                created_at=now,
                updated_at=now,
            )
        ],
        created_at=now,
        updated_at=now,
    )

    entered_event = asyncio.Event()
    release_event = asyncio.Event()

    async def _slow_submit_locked(**_kwargs):
        entered_event.set()
        await release_event.wait()
        return fake_iv

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            headers = {"Authorization": f"Bearer {create_access_token(str(uid))}"}
            with (
                patch("app.core.rate_limit.get_redis_client", return_value=fake_redis),
                patch.object(settings, "AI_RATE_LIMIT_PER_MINUTE", 3),
                patch(
                    "app.repositories.user_repo.UserRepository.get_by_id",
                    new=AsyncMock(return_value=fake_user),
                ),
                patch(
                    "app.services.interview_service.InterviewService._submit_answer_locked",
                    new=AsyncMock(side_effect=_slow_submit_locked),
                ),
            ):
                # 1. 并发双击同一场面试 /answer：请求 1 挂起处理中，请求 2 立即收到 409 Conflict
                task1 = asyncio.create_task(
                    client.post(
                        f"/api/v1/interviews/{sid}/answer",
                        headers=headers,
                        json={"answer": "第一次点击提交"},
                    )
                )
                await entered_event.wait()

                r_dup = await client.post(
                    f"/api/v1/interviews/{sid}/answer",
                    headers=headers,
                    json={"answer": "手快连点的第二次提交"},
                )
                assert r_dup.status_code == 409
                assert "请勿重复提交" in r_dup.json()["detail"]

                release_event.set()
                r1 = await task1
                assert r1.status_code == 200

                # 2. 限流阈值设为 3 次/分钟：前已消耗 2 次，第 3 次通过，第 4 次在进业务层前直接拦截 429
                r3 = await client.post(
                    f"/api/v1/interviews/{sid}/answer",
                    headers=headers,
                    json={"answer": "第三次请求"},
                )
                assert r3.status_code == 200

                r4 = await client.post(
                    f"/api/v1/interviews/{sid}/answer",
                    headers=headers,
                    json={"answer": "第四次超频请求"},
                )
                assert r4.status_code == 429
                assert int(r4.headers["retry-after"]) >= 1
                assert r4.headers["x-ratelimit-remaining"] == "0"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_rate_limiter_fails_open_when_redis_is_unreachable() -> None:
    broken_redis = AsyncMock()
    broken_redis.eval = AsyncMock(side_effect=ConnectionError("Redis offline"))
    with patch("app.core.rate_limit.get_redis_client", return_value=broken_redis):
        await enforce_rate_limit(
            scope="interview_ai",
            caller_id="user:demo",
            max_requests=1,
            window_seconds=60,
        )
