import json
import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.deps import get_db_session
from app.core.security import create_access_token, hash_password
from app.main import app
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

            pg_resp = await client.get("/playground")
            assert pg_resp.status_code == 200
            assert "CS-Mentor · Phase 1 开发者流式调试台" in pg_resp.text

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
            with patch(
                "app.repositories.knowledge_repo.KnowledgeRepository.build_knowledge_tree",
                new=AsyncMock(return_value=(1, ["llm_agent"], [sample_node])),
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
    finally:
        app.dependency_overrides.clear()
