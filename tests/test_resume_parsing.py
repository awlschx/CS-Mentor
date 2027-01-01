import io
import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from pypdf import PdfWriter

from app.agents.interview_graph import _extract_resume_anchor
from app.api.deps import get_db_session
from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models.knowledge import KnowledgeNode
from app.models.mastery import UserKnowledgeMastery
from app.models.user import LearnerProfile, User
from app.schemas.profile import SkillGapItem, SkillGapReport
from app.services.resume_service import (
    analyze_jd_skill_gap,
    extract_text_from_resume_file,
    parse_resume_text,
)


def _build_minimal_text_pdf(lines: list[str]) -> bytes:
    """动态计算 xref 偏移量构造标准 PDF 1.4 文字版字节流，供 pypdf.PdfReader 真实提取校验。"""
    ops = ["BT", "/F1 11 Tf", "50 760 Td"]
    for idx, line in enumerate(lines):
        if idx > 0:
            ops.append("0 -18 Td")
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        ops.append(f"({escaped}) Tj")
    ops.append("ET")
    stream_bytes = "\n".join(ops).encode("latin-1")

    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        ),
    ]

    buf = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)

    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n".encode("latin-1"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets:
        buf.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    buf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "latin-1"
        )
    )
    return bytes(buf)


def _build_blank_scanned_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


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
async def test_pdf_and_markdown_resume_extraction_and_skill_gap_sanitization() -> None:
    pdf_bytes = _build_minimal_text_pdf(
        [
            "## CS-Mentor Agent Platform",
            "- Built stateful agent workflow with Python, FastAPI, LangGraph, PostgreSQL, pgvector, Redis",
            "- Tuned InnoDB MVCC concurrency and RAG hybrid retrieval pipeline",
        ]
    )
    extracted = extract_text_from_resume_file(
        file_bytes=pdf_bytes,
        filename="candidate_resume.pdf",
        content_type="application/pdf",
    )
    assert "LangGraph" in extracted
    assert "PostgreSQL" in extracted

    # 验证云端 LLM 返回编造的 node_code 时，白名单护栏会自动将其剥离为 None 并对齐真实掌握度
    fake_llm_report = SkillGapReport(
        target_role="Agent 开发工程师",
        match_score=78.5,
        summary="具备 LangGraph 基础，需补齐 MVCC 与外部消息队列。",
        matched_strengths=["具备 FastAPI 与 LangGraph 项目实战"],
        skill_gaps=[
            SkillGapItem(
                node_code="database.tx.mvcc",
                node_name="InnoDB MVCC 并发控制",
                subject="wrong_subject",
                current_mastery=0.99,  # 故意传入被模型夸大的掌握度，验证后端强制覆盖为真实账本值 0.32
                priority="high",
                suggestion="重点复盘 ReadView 与 Next-Key Lock。",
            ),
            SkillGapItem(
                node_code="hallucinated.kafka.node",
                node_name="Kafka 高吞吐削峰",
                subject="unknown",
                current_mastery=0.1,
                priority="medium",
                suggestion="补充消息队列选型对比。",
            ),
        ],
        resume_probe_angles=["深挖 CS-Mentor 会话并发锁设计"],
    )
    fake_structured = AsyncMock()
    fake_structured.ainvoke = AsyncMock(return_value=fake_llm_report)
    fake_model = MagicMock()
    fake_model.with_structured_output.return_value = fake_structured

    with (
        patch.object(settings, "LLM_API_KEY", "sk-test"),
        patch("app.services.resume_service.get_chat_model", return_value=fake_model),
    ):
        sanitized = await analyze_jd_skill_gap(
            job_description="岗位要求熟练掌握 Python、LangGraph、InnoDB MVCC 与 Kafka 消息队列。",
            target_role="Agent 开发工程师",
            resume_json={"tech_stack": ["Python", "LangGraph"], "projects": []},
            nodes_with_mastery=[
                {
                    "code": "database.tx.mvcc",
                    "name": "InnoDB MVCC",
                    "subject": "database",
                    "difficulty": 3,
                    "importance_weight": 1.2,
                    "key_concepts": ["MVCC", "ReadView"],
                    "is_root": False,
                    "mastery_score": 0.32,
                    "practiced": True,
                    "common_misconceptions": [],
                }
            ],
        )

    assert sanitized.skill_gaps[0].node_code == "database.tx.mvcc"
    assert sanitized.skill_gaps[0].subject == "database"
    assert sanitized.skill_gaps[0].current_mastery == 0.32
    assert sanitized.skill_gaps[1].node_code is None


@pytest.mark.asyncio
async def test_profile_resume_file_and_skill_gap_endpoints() -> None:
    dummy_session = AsyncMock()

    now = datetime.now(UTC)
    node_mvcc = KnowledgeNode(
        id=uuid.uuid4(),
        code="database.tx.mvcc_locks",
        subject="database",
        name="事务隔离、MVCC 与锁机制",
        parent_id=uuid.uuid4(),
        difficulty=4,
        importance_weight=1.3,
        key_concepts=["MVCC", "ReadView", "Next-Key Lock"],
    )
    node_rag = KnowledgeNode(
        id=uuid.uuid4(),
        code="llm_agent.rag.hybrid_search",
        subject="llm_agent",
        name="RAG 混合检索与重排",
        parent_id=uuid.uuid4(),
        difficulty=3,
        importance_weight=1.4,
        key_concepts=["pgvector", "RRF", "Rerank"],
    )
    uid = uuid.uuid4()
    mastery_mvcc = UserKnowledgeMastery(
        user_id=uid,
        knowledge_node_id=node_mvcc.id,
        mastery_score=0.35,
        confidence=0.5,
        practice_count=2,
        correct_count=0,
        common_misconceptions=["混淆快照读与当前读的可见性边界"],
    )
    mastery_rag = UserKnowledgeMastery(
        user_id=uid,
        knowledge_node_id=node_rag.id,
        mastery_score=0.86,
        confidence=0.8,
        practice_count=4,
        correct_count=4,
        common_misconceptions=[],
    )

    mock_db_result = MagicMock()
    mock_db_result.all.return_value = [
        (node_mvcc, mastery_mvcc),
        (node_rag, mastery_rag),
    ]
    dummy_session.execute = AsyncMock(return_value=mock_db_result)

    async def _override_db():
        yield dummy_session

    app.dependency_overrides[get_db_session] = _override_db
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
                # 1. 纯文本简历上传解析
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
                assert "FastAPI" in body["resume_parsed_json"]["tech_stack"]

                # 2. 真实 PDF 文件上传解析 (/api/v1/profile/resume/file)
                pdf_bytes = _build_minimal_text_pdf(
                    [
                        "## CS-Mentor Agent System",
                        "- Built with Python, FastAPI, LangGraph, PostgreSQL, pgvector, Redis and Docker",
                    ]
                )
                pdf_resp = await client.post(
                    "/api/v1/profile/resume/file",
                    headers=headers,
                    files={"file": ("resume.pdf", pdf_bytes, "application/pdf")},
                )
                assert pdf_resp.status_code == 200
                pdf_parsed = pdf_resp.json()["resume_parsed_json"]
                assert "LangGraph" in pdf_parsed["tech_stack"]
                assert "pgvector" in pdf_parsed["tech_stack"]

                # 3. 空白扫描件 PDF 与非法后缀应返回 400 友好拦截
                blank_resp = await client.post(
                    "/api/v1/profile/resume/file",
                    headers=headers,
                    files={"file": ("scanned.pdf", _build_blank_scanned_pdf(), "application/pdf")},
                )
                assert blank_resp.status_code == 400
                assert "扫描件" in blank_resp.json()["detail"]

                bad_ext_resp = await client.post(
                    "/api/v1/profile/resume/file",
                    headers=headers,
                    files={"file": ("photo.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
                )
                assert bad_ext_resp.status_code == 400

                # 4. 岗位 JD 技能差距诊断 (/api/v1/profile/skill-gap)
                gap_resp = await client.post(
                    "/api/v1/profile/skill-gap",
                    headers=headers,
                    json={
                        "target_role": "AI Agent 应用开发工程师",
                        "job_description": (
                            "负责大模型 Agent 平台研发：要求精通 Python、FastAPI、LangGraph 状态机编排、"
                            "pgvector 混合检索 RAG，深入理解 PostgreSQL / InnoDB MVCC 事务隔离与 Kafka 消息队列。"
                        ),
                    },
                )
                assert gap_resp.status_code == 200
                gap_body = gap_resp.json()
                assert 0 < gap_body["match_score"] <= 100
                assert any("RAG" in s or "LangGraph" in s for s in gap_body["matched_strengths"])
                gap_codes = [g["node_code"] for g in gap_body["skill_gaps"]]
                # 低掌握度 (0.35) 的 MVCC 节点应被识别为高优缺口并关联真实 node_code，Kafka 因不在知识库白名单内 node_code 为 None
                assert "database.tx.mvcc_locks" in gap_codes
                mvcc_item = next(
                    g for g in gap_body["skill_gaps"] if g["node_code"] == "database.tx.mvcc_locks"
                )
                assert mvcc_item["priority"] == "high"
                assert "误区" in mvcc_item["suggestion"]
                assert any(
                    "Kafka" in g["node_name"] and g["node_code"] is None
                    for g in gap_body["skill_gaps"]
                )
                assert len(gap_body["resume_probe_angles"]) >= 1
    finally:
        app.dependency_overrides.clear()
