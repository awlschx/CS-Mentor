import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.agents.interview_graph import _extract_resume_anchor
from app.api.deps import get_db_session
from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models.user import LearnerProfile, User
from app.services.resume_service import parse_resume_text


@pytest.mark.asyncio
async def test_offline_resume_parsing_aligns_with_interview_resume_anchor() -> None:
    sample_md = """
## 专业技能
熟练掌握 Python、FastAPI、PostgreSQL、Redis 与 Docker 部署。

## CS-Mentor 自适应学习与模拟面试系统
- 基于 LangGraph 与 AsyncPostgresSaver 实现多轮动态追问与断点恢复
- 使用 PostgreSQL pgvector + GIN 全文索引构建 RRF 混合检索，深入调优 InnoDB / MVCC 事务并发
"""
    with patch.object(settings, "LLM_API_KEY", ""):
        parsed = await parse_resume_text(sample_md)

    assert "Python" in parsed.tech_stack
    assert "LangGraph" in parsed.tech_stack
    assert "PostgreSQL" in parsed.tech_stack
    assert "MVCC" in parsed.tech_stack
    assert len(parsed.projects) == 1
    assert "CS-Mentor" in parsed.projects[0].name

    anchor = _extract_resume_anchor(
        parsed.model_dump(),
        {"subject": "database", "name": "InnoDB MVCC", "key_concepts": ["MVCC", "ReadView"]},
    )
    assert anchor is not None
    assert "CS-Mentor" in anchor


@pytest.mark.asyncio
async def test_profile_resume_endpoint_requires_auth_and_persists_parsed_json() -> None:
    dummy_session = AsyncMock()

    async def _override_db():
        yield dummy_session

    app.dependency_overrides[get_db_session] = _override_db
    now = datetime.now(UTC)
    uid = uuid.uuid4()
    fake_user = User(
        id=uid,
        email="resume_user@csmentor.dev",
        username="resume_user",
        hashed_password=hash_password("Secret123!"),
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    fake_profile = LearnerProfile(
        user_id=uid,
        target_role="Agent 开发工程师",
        target_level="校招",
        weekly_hours=15,
        learning_goal="冲刺秋招",
        focus_subjects=["llm_agent"],
        weakness_summary=None,
        resume_parsed_json=None,
        preferences={},
        created_at=now,
        updated_at=now,
    )

    async def _fake_update_profile(profile: LearnerProfile, updates: dict) -> LearnerProfile:
        for k, v in updates.items():
            setattr(profile, k, v)
        profile.updated_at = datetime.now(UTC)
        return profile

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            unauth = await client.post(
                "/api/v1/profile/resume",
                json={"resume_text": "熟悉 Python、FastAPI 与 PostgreSQL 后端开发实践。"},
            )
            assert unauth.status_code == 401

            headers = {"Authorization": f"Bearer {create_access_token(str(uid))}"}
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
                    "app.repositories.user_repo.UserRepository.update_profile",
                    new=AsyncMock(side_effect=_fake_update_profile),
                ),
            ):
                resp = await client.post(
                    "/api/v1/profile/resume",
                    headers=headers,
                    json={
                        "resume_text": (
                            "### 分布式任务与 RAG 检索平台\n"
                            "- 使用 Python、FastAPI、PostgreSQL 与 Redis 构建高并发检索服务"
                        )
                    },
                )
                assert resp.status_code == 200
                body = resp.json()
                assert body["resume_parsed_json"] is not None
                assert "FastAPI" in body["resume_parsed_json"]["tech_stack"]
                assert (
                    body["resume_parsed_json"]["projects"][0]["name"] == "分布式任务与 RAG 检索平台"
                )
    finally:
        app.dependency_overrides.clear()
