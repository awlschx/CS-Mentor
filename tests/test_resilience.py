import json
import uuid
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.agents.interview_graph import InterviewState, build_interview_graph
from app.agents.planner_graph import build_planner_graph
from app.api.deps import get_db_session
from app.core.config import settings
from app.core.llm import embedding_service, stream_chat_or_fallback
from app.core.redis import cache_delete_prefix, cache_get_json, cache_set_json
from app.main import app
from app.schemas.knowledge import KnowledgeNodeTreeItem, SeedSummaryResponse


@pytest.mark.asyncio
async def test_knowledge_tree_cache_aside_hit_and_seed_invalidation() -> None:
    """验证服务端 Redis 旁路缓存：首次查 PG 回填缓存，二次请求零 SQL 直返，seed 写操作后主动失效缓存。"""
    dummy_session = AsyncMock()

    async def _override_db():
        yield dummy_session

    app.dependency_overrides[get_db_session] = _override_db
    fake_redis_store: dict[str, str] = {}

    async def _fake_get(key: str) -> dict[str, Any] | None:
        raw = fake_redis_store.get(key)
        return json.loads(raw) if raw else None

    async def _fake_set(key: str, payload: dict[str, Any], *, ttl_seconds: int = 600) -> None:
        assert ttl_seconds == 600
        fake_redis_store[key] = json.dumps(payload, ensure_ascii=False)

    async def _fake_del_prefix(prefix: str) -> int:
        matched = [k for k in fake_redis_store if k.startswith(prefix)]
        for k in matched:
            del fake_redis_store[k]
        return len(matched)

    node = KnowledgeNodeTreeItem(
        id=uuid.uuid4(),
        code="database.tx.mvcc_locks",
        subject="database",
        name="事务隔离级别与 MVCC",
        parent_id=None,
        difficulty=4,
        importance_weight=1.5,
        description="ReadView 与 Next-Key Lock",
        key_concepts=["MVCC", "ReadView"],
        prerequisites=[],
        children=[],
    )
    mock_build_tree = AsyncMock(return_value=(1, ["database"], [node]))
    mock_seed_all = AsyncMock(
        return_value=SeedSummaryResponse(
            nodes_created=0,
            edges_created=0,
            documents_ingested=0,
            total_chunks=16,
            embedding_mode="local_hash_fallback",
        )
    )

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            with (
                patch("app.api.v1.knowledge.cache_get_json", side_effect=_fake_get),
                patch("app.api.v1.knowledge.cache_set_json", side_effect=_fake_set),
                patch("app.api.v1.knowledge.cache_delete_prefix", side_effect=_fake_del_prefix),
                patch(
                    "app.repositories.knowledge_repo.KnowledgeRepository.build_knowledge_tree",
                    new=mock_build_tree,
                ),
                patch("app.services.seed_service.SeedService.seed_all", new=mock_seed_all),
            ):
                # 1. 第 1 次请求：缓存未命中 -> 查 PG 1 次并回填缓存
                r1 = await client.get("/api/v1/knowledge/tree")
                assert r1.status_code == 200
                assert mock_build_tree.await_count == 1
                assert "cs_mentor:knowledge_tree:all" in fake_redis_store

                # 2. 第 2 次请求：命中服务端 Redis -> 不再查 PG（await_count 保持 1）
                r2 = await client.get("/api/v1/knowledge/tree")
                assert r2.status_code == 200
                assert r2.json() == r1.json()
                assert mock_build_tree.await_count == 1

                # 3. 触发 /knowledge/seed 写操作 -> 主动清空前缀缓存，下次查询重新查 PG
                s_resp = await client.post("/api/v1/knowledge/seed")
                assert s_resp.status_code == 200
                assert fake_redis_store == {}

                r3 = await client.get("/api/v1/knowledge/tree")
                assert r3.status_code == 200
                assert mock_build_tree.await_count == 2
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_redis_connection_failure_degrades_gracefully_to_postgres() -> None:
    """当服务端 Redis 宕机抛 ConnectionError 时，缓存工具静默吞掉异常，业务接口正常穿透查 PG 返回 200。"""
    broken_client = MagicMock()
    broken_client.get = AsyncMock(side_effect=ConnectionError("Redis refused"))
    broken_client.set = AsyncMock(side_effect=ConnectionError("Redis refused"))

    async def _broken_scan(*args, **kwargs):
        raise ConnectionError("Redis refused")
        yield  # pragma: no cover

    broken_client.scan_iter = _broken_scan

    with patch("app.core.redis.get_redis_client", return_value=broken_client):
        assert await cache_get_json("cs_mentor:knowledge_tree:all") is None
        await cache_set_json("cs_mentor:knowledge_tree:all", {"ok": True})
        assert await cache_delete_prefix("cs_mentor:knowledge_tree:") == 0


@pytest.mark.asyncio
async def test_upstream_llm_and_embedding_failures_fallback_without_losing_sessions() -> None:
    """模拟上游 API Key 过期/超时故障：验证向量化、流式答疑、计划生成与多轮模拟面试均平滑降级不崩溃。"""
    # 1. Embedding 云端 401/400 失败 -> 自动降级返回 1024 维归一化本地特征向量
    with (
        patch.object(settings, "EMBEDDING_API_KEY", "sk-expired-key"),
        patch(
            "httpx.AsyncClient.post",
            new=AsyncMock(side_effect=httpx.ConnectTimeout("embedding upstream timeout")),
        ),
    ):
        vecs = await embedding_service.embed_texts(["InnoDB MVCC ReadView 快照读"])
        assert len(vecs) == 1
        assert len(vecs[0]) == settings.EMBEDDING_DIM

    # 2. Tutor 流式答疑云端异常 -> 自动降级推送已检索到的知识库证据摘要
    broken_stream_llm = MagicMock()

    async def _broken_astream(_messages):
        raise RuntimeError("429 Too Many Requests")
        yield  # pragma: no cover

    broken_stream_llm.astream = _broken_astream
    with (
        patch.object(settings, "LLM_API_KEY", "sk-rate-limited"),
        patch("app.core.llm.get_chat_model", return_value=broken_stream_llm),
    ):
        chunks = [
            tok
            async for tok in stream_chat_or_fallback(
                messages=[HumanMessage(content="什么是 MVCC？")],
                fallback_context="[证据 1] ReadView 与 Undo Log 版本链。",
                question="什么是 MVCC？",
            )
        ]
        joined = "".join(chunks)
        assert "已自动切换至知识库证据降级模式" in joined
        assert "ReadView 与 Undo Log" in joined

    # 3. Planner 与多轮 InterviewGraph 在上游结构化调用抛错时平滑降级，不断裂正在进行的会话
    broken_structured = MagicMock()
    broken_structured.ainvoke = AsyncMock(side_effect=TimeoutError("LLM gateway timeout"))
    broken_llm = MagicMock()
    broken_llm.with_structured_output.return_value = broken_structured

    with (
        patch.object(settings, "LLM_API_KEY", "sk-broken-upstream"),
        patch("app.agents.planner_graph.get_chat_model", return_value=broken_llm),
        patch("app.agents.interview_graph.get_chat_model", return_value=broken_llm),
    ):
        # Planner 降级至 Kahn 拓扑离线排课
        p_graph = build_planner_graph(InMemorySaver())
        p_out = await p_graph.ainvoke(
            {
                "learning_goal": "冲刺后端面试",
                "target_weeks": 2,
                "weekly_hours": 10,
                "candidate_nodes": [
                    {
                        "code": "dsa.tree_graph",
                        "name": "树与图",
                        "subject": "dsa",
                        "difficulty": 3,
                        "prerequisites": [],
                    },
                    {
                        "code": "database.index.btree",
                        "name": "B+Tree 索引",
                        "subject": "database",
                        "difficulty": 3,
                        "prerequisites": ["dsa.tree_graph"],
                    },
                ],
            },
            {"configurable": {"thread_id": "resilience_plan"}},
        )
        assert [it["node_code"] for it in p_out["draft_plan"]["items"]] == [
            "dsa.tree_graph",
            "database.index.btree",
        ]

        # InterviewGraph 在第 1 轮出题、评分与结场报告全程顶住上游超时并顺利结场
        iv_graph = build_interview_graph(InMemorySaver())
        iv_cfg = {"configurable": {"thread_id": "resilience_iv"}}
        iv_init: InterviewState = {
            "target_role": "Agent 工程师",
            "max_turns": 1,
            "current_turn": 1,
            "current_difficulty": 3,
            "followup_depth": 0,
            "candidate_topics": [
                {
                    "code": "database.tx.mvcc",
                    "name": "InnoDB MVCC",
                    "subject": "database",
                    "difficulty": 3,
                    "key_concepts": ["ReadView", "Undo Log"],
                }
            ],
            "turns": [],
        }
        await iv_graph.ainvoke(iv_init, iv_cfg)
        iv_done = await iv_graph.ainvoke(
            Command(
                resume={
                    "answer": "InnoDB 快照读使用 ReadView 配合 Undo Log 版本链判断历史记录的可见性。"
                }
            ),
            iv_cfg,
        )
        assert iv_done["report"] is not None
        assert iv_done["report"]["overall_score"] is not None
