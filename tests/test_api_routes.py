import json
import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.memory import InMemorySaver

from app.agents.planner_graph import build_planner_graph
from app.api.deps import get_db_session
from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models.knowledge import KnowledgeNode
from app.models.plan import LearningPlan, LearningPlanItem
from app.models.user import LearnerProfile, User
from app.schemas.knowledge import (
    KnowledgeNodeTreeItem,
    RetrievedChunkItem,
    RetrieveDebugInfo,
    RetrieveResponse,
)
from app.schemas.profile import SubjectMasteryStat


@pytest.mark.asyncio
async def test_fastapi_routes_auth_profile_rag_and_sse_contract() -> None:
    """在不依赖外部 Docker 容器的情况下，完整校验 FastAPI 路由契约、JWT 鉴权、Pydantic 序列化与 SSE 流协议."""
    dummy_session = AsyncMock()

    async def _override_db():
        yield dummy_session

    app.dependency_overrides[get_db_session] = _override_db

    now = datetime.now(UTC)
    test_uid = uuid.uuid4()
    fake_user = User(
        id=test_uid,
        email="agent_dev@csmentor.dev",
        username="agent_dev",
        hashed_password=hash_password("Secret123!"),
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    fake_profile = LearnerProfile(
        user_id=test_uid,
        target_role="Agent 开发工程师",
        target_level="校招冲刺",
        weekly_hours=20,
        learning_goal="攻克 LangGraph 与 Agentic RAG",
        focus_subjects=["llm_agent", "database"],
        weakness_summary="MVCC 幻读边界",
        preferences={},
        created_at=now,
        updated_at=now,
    )

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. OpenAPI Schema 与 /playground 调试台路由正常挂载
            openapi_resp = await client.get("/openapi.json")
            assert openapi_resp.status_code == 200
            paths = openapi_resp.json()["paths"]
            assert "/api/v1/auth/register" in paths
            assert "/api/v1/auth/login" in paths
            assert "/api/v1/profile" in paths
            assert "/api/v1/knowledge/tree" in paths
            assert "/api/v1/knowledge/retrieve" in paths
            assert "/api/v1/learning/ask" in paths
            assert "/api/v1/plans/generate" in paths
            assert "/api/v1/plans/current" in paths
            assert "/api/v1/plans/{plan_id}/review" in paths

            pg_resp = await client.get("/playground")
            assert pg_resp.status_code == 200
            assert "CS-Mentor · Phase 1 开发者流式调试台" in pg_resp.text

            # 1.1 前端静态托管与 SPA 路由回退（/、/planner、静态资源与未知 /api 404 隔离）
            if (
                app_root_dist := __import__("app.main", fromlist=["_FRONTEND_DIST"])._FRONTEND_DIST
                / "index.html"
            ).is_file():
                root_resp = await client.get("/")
                assert root_resp.status_code == 200
                assert "text/html" in root_resp.headers["content-type"]
                assert '<div id="root"></div>' in root_resp.text
                assert app_root_dist.name == "index.html"

                spa_resp = await client.get("/planner")
                assert spa_resp.status_code == 200
                assert '<div id="root"></div>' in spa_resp.text

                svg_resp = await client.get("/brand.svg")
                assert svg_resp.status_code == 200
                assert "svg" in svg_resp.headers["content-type"]

            missing_api = await client.get("/api/v1/does-not-exist")
            assert missing_api.status_code == 404
            assert missing_api.headers["content-type"].startswith("application/json")

            # 2. 未携带 JWT 访问受保护接口返回 401
            unauth_resp = await client.get("/api/v1/auth/me")
            assert unauth_resp.status_code == 401

            # 3. 登录与 OAuth2 表单授权契约测试
            with patch(
                "app.repositories.user_repo.UserRepository.get_by_account",
                new=AsyncMock(return_value=fake_user),
            ):
                login_resp = await client.post(
                    "/api/v1/auth/login",
                    json={"account": "agent_dev", "password": "Secret123!"},
                )
                assert login_resp.status_code == 200
                token_data = login_resp.json()
                assert token_data["user"]["username"] == "agent_dev"
                assert len(token_data["access_token"]) > 20

                oauth_resp = await client.post(
                    "/api/v1/auth/token",
                    data={"username": "agent_dev", "password": "Secret123!"},
                )
                assert oauth_resp.status_code == 200
                assert oauth_resp.json()["token_type"] == "bearer"

            # 4. 已登录用户获取 Profile 与掌握度概览
            jwt_token = create_access_token(str(test_uid))
            headers = {"Authorization": f"Bearer {jwt_token}"}

            with (
                patch.object(settings, "LLM_API_KEY", ""),
                patch(
                    "app.repositories.user_repo.UserRepository.get_by_id",
                    new=AsyncMock(return_value=fake_user),
                ),
                patch(
                    "app.repositories.user_repo.UserRepository.get_or_create_profile",
                    new=AsyncMock(return_value=fake_profile),
                ),
                patch(
                    "app.repositories.user_repo.UserRepository.get_mastery_stats",
                    new=AsyncMock(
                        return_value=(
                            17,
                            3,
                            [
                                SubjectMasteryStat(
                                    subject="llm_agent",
                                    total_nodes=4,
                                    practiced_nodes=2,
                                    avg_mastery=0.75,
                                )
                            ],
                        )
                    ),
                ),
            ):
                prof_resp = await client.get("/api/v1/profile", headers=headers)
                assert prof_resp.status_code == 200
                p_body = prof_resp.json()
                assert p_body["profile"]["target_role"] == "Agent 开发工程师"
                assert p_body["total_knowledge_nodes"] == 17
                assert p_body["subject_stats"][0]["avg_mastery"] == 0.75

            # 5. 知识树查询接口序列化校验
            sample_node = KnowledgeNodeTreeItem(
                id=uuid.uuid4(),
                code="llm_agent.rag.hybrid_search",
                subject="llm_agent",
                name="Agentic RAG 混合检索与重排",
                parent_id=None,
                difficulty=3,
                importance_weight=1.5,
                description="Hybrid Search + RRF + Rerank",
                key_concepts=["RRF", "pgvector"],
                prerequisites=["database.index.btree"],
                children=[],
            )
            with (
                patch(
                    "app.api.v1.knowledge.cache_get_json",
                    new=AsyncMock(return_value=None),
                ),
                patch(
                    "app.api.v1.knowledge.cache_set_json",
                    new=AsyncMock(return_value=None),
                ),
                patch(
                    "app.repositories.knowledge_repo.KnowledgeRepository.build_knowledge_tree",
                    new=AsyncMock(return_value=(1, ["llm_agent"], [sample_node])),
                ),
            ):
                tree_resp = await client.get("/api/v1/knowledge/tree")
                assert tree_resp.status_code == 200
                assert tree_resp.json()["tree"][0]["code"] == "llm_agent.rag.hybrid_search"

            # 6. Tutor SSE 流式答疑协议契约校验 (event: retrieval -> event: token -> event: done)
            fake_retrieve_resp = RetrieveResponse(
                items=[
                    RetrievedChunkItem(
                        chunk_id=uuid.uuid4(),
                        document_id=uuid.uuid4(),
                        document_title="Agentic RAG 实战",
                        subject="llm_agent",
                        heading_path="Agentic RAG > RRF 融合",
                        content="RRF 倒数秩融合可将 pgvector 向量召回与全文检索结果稳健合并。",
                        vector_score=0.82,
                        fts_score=0.41,
                        rrf_score=0.032,
                        rerank_score=0.91,
                        recall_sources=["vector", "fts"],
                    )
                ],
                debug=RetrieveDebugInfo(
                    original_query="什么是 RRF 混合检索？",
                    rewritten_query="什么是 RRF 混合检索 Hybrid Search pgvector",
                    extracted_keywords=["RRF", "Hybrid Search"],
                    rewrite_mode="rule_enhanced",
                    embedding_mode="local_hash_fallback",
                    rerank_mode="lexical_rrf_fusion",
                    vector_candidates=5,
                    fts_candidates=3,
                    evidence_sufficient=True,
                    latency_ms=8.5,
                ),
            )

            with (
                patch.object(settings, "LLM_API_KEY", ""),
                patch(
                    "app.repositories.user_repo.UserRepository.get_by_id",
                    new=AsyncMock(return_value=fake_user),
                ),
                patch(
                    "app.repositories.user_repo.UserRepository.get_or_create_profile",
                    new=AsyncMock(return_value=fake_profile),
                ),
                patch(
                    "app.services.rag.pipeline.AgenticRagPipeline.retrieve",
                    new=AsyncMock(return_value=fake_retrieve_resp),
                ),
            ):
                sse_resp = await client.post(
                    "/api/v1/learning/ask",
                    headers=headers,
                    json={"question": "什么是 RRF 混合检索？", "top_k": 3},
                )
                assert sse_resp.status_code == 200
                assert "text/event-stream" in sse_resp.headers["content-type"]

                raw_text = sse_resp.text
                assert "event: retrieval" in raw_text
                assert "event: token" in raw_text
                assert "event: done" in raw_text

                tokens: list[str] = []
                cur_evt = ""
                for line in raw_text.splitlines():
                    if line.startswith("event: "):
                        cur_evt = line[7:].strip()
                    elif line.startswith("data: ") and cur_evt == "token":
                        tokens.append(json.loads(line[6:])["content"])
                assert "RRF 倒数秩融合" in "".join(tokens)

            # 7. 学习计划初版生成接口契约校验 (未登录 401 / 空知识库 400 / 正常生成 201 + interrupt 挂起)
            unauth_plan_resp = await client.post("/api/v1/plans/generate", json={})
            assert unauth_plan_resp.status_code == 401

            with (
                patch(
                    "app.repositories.user_repo.UserRepository.get_by_id",
                    new=AsyncMock(return_value=fake_user),
                ),
                patch(
                    "app.repositories.user_repo.UserRepository.get_or_create_profile",
                    new=AsyncMock(return_value=fake_profile),
                ),
                patch(
                    "app.repositories.knowledge_repo.KnowledgeRepository.list_nodes_and_prereqs",
                    new=AsyncMock(return_value=([], {})),
                ),
            ):
                empty_kb_resp = await client.post(
                    "/api/v1/plans/generate",
                    headers=headers,
                    json={"target_weeks": 2},
                )
                assert empty_kb_resp.status_code == 400

            node_a = KnowledgeNode(
                id=uuid.uuid4(),
                code="database.tx.mvcc",
                subject="database",
                name="InnoDB MVCC 与幻读",
                difficulty=2,
                importance_weight=1.2,
                key_concepts=["ReadView", "undo log"],
            )
            node_b = KnowledgeNode(
                id=uuid.uuid4(),
                code="llm_agent.langgraph.checkpoint",
                subject="llm_agent",
                name="LangGraph Checkpoint 与 HITL",
                difficulty=3,
                importance_weight=1.5,
                key_concepts=["interrupt", "AsyncPostgresSaver"],
            )
            memory_saver = InMemorySaver()
            test_graph = build_planner_graph(memory_saver)
            stored_plans: dict[uuid.UUID, LearningPlan] = {}
            code_to_id = {node_a.code: node_a.id, node_b.code: node_b.id}

            async def _fake_create_draft(
                *,
                user_id: uuid.UUID,
                thread_id: str,
                target_weeks: int,
                weekly_hours: int,
                draft,
            ) -> LearningPlan:
                plan_id = uuid.uuid4()
                items = [
                    LearningPlanItem(
                        id=uuid.uuid4(),
                        plan_id=plan_id,
                        knowledge_node_id=code_to_id[item.node_code],
                        order_index=idx,
                        week_number=item.week_number,
                        estimated_hours=item.estimated_hours,
                        target_mastery=item.target_mastery,
                        reason=item.reason,
                        learning_objectives=item.learning_objectives,
                        status="pending",
                        completed_at=None,
                        created_at=now,
                        updated_at=now,
                    )
                    for idx, item in enumerate(draft.items, start=1)
                ]
                plan = LearningPlan(
                    id=plan_id,
                    user_id=user_id,
                    thread_id=thread_id,
                    title=draft.title,
                    goal_summary=draft.goal_summary,
                    target_weeks=target_weeks,
                    weekly_hours=weekly_hours,
                    status="draft",
                    version=1,
                    feedback_history=[],
                    metadata_json={},
                    confirmed_at=None,
                    created_at=now,
                    updated_at=now,
                    items=items,
                )
                stored_plans[plan_id] = plan
                return plan

            async def _fake_get_by_id(
                plan_id: uuid.UUID, *, user_id: uuid.UUID
            ) -> LearningPlan | None:
                plan = stored_plans.get(plan_id)
                if plan and plan.user_id == user_id:
                    return plan
                return None

            async def _fake_revise_draft(
                plan_id: uuid.UUID,
                *,
                user_id: uuid.UUID,
                expected_version: int,
                draft,
                feedback: str | None = None,
            ) -> LearningPlan | None:
                plan = stored_plans.get(plan_id)
                if plan is None or plan.user_id != user_id or plan.version != expected_version:
                    return None
                plan.title = draft.title
                plan.goal_summary = draft.goal_summary
                plan.feedback_history = [
                    *plan.feedback_history,
                    {"version": plan.version, "feedback": feedback},
                ]
                plan.version += 1
                plan.updated_at = datetime.now(UTC)
                return plan

            async def _fake_activate(
                plan_id: uuid.UUID, *, user_id: uuid.UUID, expected_version: int
            ) -> LearningPlan | None:
                plan = stored_plans.get(plan_id)
                if plan is None or plan.user_id != user_id or plan.version != expected_version:
                    return None
                plan.status = "active"
                plan.confirmed_at = datetime.now(UTC)
                plan.updated_at = plan.confirmed_at
                return plan

            async def _fake_get_current(*, user_id: uuid.UUID) -> LearningPlan | None:
                active = [
                    p
                    for p in stored_plans.values()
                    if p.user_id == user_id and p.status == "active"
                ]
                return active[-1] if active else None

            with (
                patch.object(settings, "LLM_API_KEY", ""),
                patch(
                    "app.repositories.user_repo.UserRepository.get_by_id",
                    new=AsyncMock(return_value=fake_user),
                ),
                patch(
                    "app.repositories.user_repo.UserRepository.get_or_create_profile",
                    new=AsyncMock(return_value=fake_profile),
                ),
                patch(
                    "app.repositories.knowledge_repo.KnowledgeRepository.list_nodes_and_prereqs",
                    new=AsyncMock(
                        return_value=(
                            [node_a, node_b],
                            {node_b.id: [node_a.code]},
                        )
                    ),
                ),
                patch("app.api.v1.plan.get_planner_graph", return_value=test_graph),
                patch(
                    "app.repositories.plan_repo.PlanRepository.create_draft",
                    new=AsyncMock(side_effect=_fake_create_draft),
                ),
                patch(
                    "app.repositories.plan_repo.PlanRepository.get_by_id",
                    new=AsyncMock(side_effect=_fake_get_by_id),
                ),
                patch(
                    "app.repositories.plan_repo.PlanRepository.revise_draft",
                    new=AsyncMock(side_effect=_fake_revise_draft),
                ),
                patch(
                    "app.repositories.plan_repo.PlanRepository.activate",
                    new=AsyncMock(side_effect=_fake_activate),
                ),
                patch(
                    "app.repositories.plan_repo.PlanRepository.get_current",
                    new=AsyncMock(side_effect=_fake_get_current),
                ),
            ):
                # 确认前查询 /plans/current 返回 404
                no_curr_resp = await client.get("/api/v1/plans/current", headers=headers)
                assert no_curr_resp.status_code == 404

                gen_resp = await client.post(
                    "/api/v1/plans/generate",
                    headers=headers,
                    json={"target_weeks": 2},
                )
                assert gen_resp.status_code == 201
                plan_body = gen_resp.json()
                plan_id = uuid.UUID(plan_body["id"])
                assert plan_body["status"] == "draft"
                assert plan_body["version"] == 1
                assert plan_body["target_weeks"] == 2
                # 未传 weekly_hours 与 learning_goal 时自动沿用 LearnerProfile 默认值
                assert plan_body["weekly_hours"] == 20
                assert "攻克 LangGraph 与 Agentic RAG" in plan_body["goal_summary"]
                assert len(plan_body["items"]) == 2

                # 验证状态图确实挂起在 human_review 的 interrupt 上等待后续审核恢复
                thread_id = stored_plans[plan_id].thread_id
                assert thread_id is not None
                saved_state = await test_graph.aget_state(
                    {"configurable": {"thread_id": thread_id}}
                )
                assert saved_state.next == ("human_review",)

                # 第一轮审核：打回重排 -> version 升至 2，仍挂起在 human_review
                revise_resp = await client.post(
                    f"/api/v1/plans/{plan_id}/review",
                    headers=headers,
                    json={"approved": False, "feedback": "第一周任务太紧，增加实战练习"},
                )
                assert revise_resp.status_code == 200
                revised_body = revise_resp.json()
                assert revised_body["status"] == "draft"
                assert revised_body["version"] == 2
                assert len(revised_body["feedback_history"]) == 1
                assert "第一周任务太紧" in revised_body["goal_summary"]

                saved_state_v2 = await test_graph.aget_state(
                    {"configurable": {"thread_id": thread_id}}
                )
                assert saved_state_v2.next == ("human_review",)

                # 第二轮审核：确认通过 -> status 变为 active，图走向 END
                approve_resp = await client.post(
                    f"/api/v1/plans/{plan_id}/review",
                    headers=headers,
                    json={"approved": True},
                )
                assert approve_resp.status_code == 200
                approved_body = approve_resp.json()
                assert approved_body["status"] == "active"
                assert approved_body["version"] == 2
                assert approved_body["confirmed_at"] is not None

                saved_state_done = await test_graph.aget_state(
                    {"configurable": {"thread_id": thread_id}}
                )
                assert saved_state_done.next == ()

                # 重复审核已生效的计划返回 409
                dup_review_resp = await client.post(
                    f"/api/v1/plans/{plan_id}/review",
                    headers=headers,
                    json={"approved": True},
                )
                assert dup_review_resp.status_code == 409

                # 查询当前生效计划返回刚确认的 v2 计划
                curr_resp = await client.get("/api/v1/plans/current", headers=headers)
                assert curr_resp.status_code == 200
                assert curr_resp.json()["id"] == str(plan_id)
                assert curr_resp.json()["status"] == "active"
    finally:
        app.dependency_overrides.clear()
