import json
import uuid
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.memory import InMemorySaver

from app.agents.interview_graph import (
    InterviewState,
    InterviewTopicInfo,
    InterviewTurnRecord,
    build_interview_graph,
)
from app.api.deps import get_db_session
from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models.interview import InterviewSession, InterviewTurn
from app.models.mastery import UserKnowledgeMastery
from app.models.user import LearnerProfile, User
from app.repositories.interview_repo import InterviewRepository, _build_question_context


@pytest.mark.asyncio
async def test_interview_repository_sync_mastery_aggregates_same_topic_turns() -> None:
    """同一考点包含主问题与追问时，结场应按该考点本场均分与去重误区更新一次掌握度。"""
    node_id = uuid.uuid4()
    user_id = uuid.uuid4()
    existing_mastery = UserKnowledgeMastery(
        user_id=user_id,
        knowledge_node_id=node_id,
        mastery_score=0.4,
        confidence=0.2,
        practice_count=1,
        correct_count=0,
        common_misconceptions=["旧误区"],
    )

    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = existing_mastery
    mock_session = AsyncMock()
    mock_session.execute = AsyncMock(return_value=mock_result)

    repo = InterviewRepository(mock_session)
    turns: list[InterviewTurnRecord] = [
        {
            "turn_index": 1,
            "followup_depth": 0,
            "is_followup": False,
            "node_id": str(node_id),
            "node_code": "database.tx.mvcc",
            "node_name": "InnoDB MVCC",
            "subject": "database",
            "difficulty": 3,
            "question": "主问题",
            "scoring_rubric": ["ReadView"],
            "resume_anchor": None,
            "answer": "主回答",
            "evaluation": {"score": 50.0, "misconceptions": ["混淆快照读与当前读"]},
        },
        {
            "turn_index": 1,
            "followup_depth": 1,
            "is_followup": True,
            "node_id": str(node_id),
            "node_code": "database.tx.mvcc",
            "node_name": "InnoDB MVCC",
            "subject": "database",
            "difficulty": 3,
            "question": "追问题",
            "scoring_rubric": ["Next-Key Lock"],
            "resume_anchor": None,
            "answer": "追问回答",
            "evaluation": {
                "score": 90.0,
                "misconceptions": ["混淆快照读与当前读", "忽略间隙锁退化条件"],
            },
        },
        {
            "turn_index": 2,
            "followup_depth": 0,
            "is_followup": False,
            "node_id": str(uuid.uuid4()),
            "node_code": "os.vm",
            "node_name": "虚拟内存",
            "subject": "os",
            "difficulty": 3,
            "question": "未作答的待答题",
            "scoring_rubric": ["页表"],
            "resume_anchor": None,
            "answer": None,
            "evaluation": None,
        },
    ]

    now = datetime.now(UTC)
    await repo._sync_mastery_from_turns(user_id=user_id, turns=turns, now=now)

    # 只更新已作答的考点 1（均分 70 >= 60，practice_count +1，correct_count +1），未作答考点不触发查询
    assert mock_session.execute.await_count == 1
    assert existing_mastery.practice_count == 2
    assert existing_mastery.correct_count == 1
    assert existing_mastery.mastery_score > 0.4
    assert existing_mastery.common_misconceptions == [
        "旧误区",
        "混淆快照读与当前读",
        "忽略间隙锁退化条件",
    ]
    assert existing_mastery.last_practiced_at == now


@pytest.mark.asyncio
async def test_interview_api_routes_contract_followup_completion_and_early_finish() -> None:
    """无外部数据库依赖下，完整校验模拟面试 6 个 REST 接口、公开/复盘字段隔离、追问结场与提前交卷。"""
    dummy_session = AsyncMock()

    async def _override_db():
        yield dummy_session

    app.dependency_overrides[get_db_session] = _override_db

    now = datetime.now(UTC)
    uid = uuid.uuid4()
    fake_user = User(
        id=uid,
        email="iv_candidate@csmentor.dev",
        username="iv_candidate",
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
        learning_goal="掌握 Agent 编排",
        focus_subjects=["database", "llm_agent"],
        weakness_summary="MVCC 边界",
        resume_parsed_json={
            "summary": "熟悉 Python 与 LangGraph",
            "tech_stack": ["Python", "LangGraph", "PostgreSQL"],
            "projects": [
                {
                    "name": "CS-Mentor 智能助教",
                    "role": "独立开发",
                    "tech_stack": ["FastAPI", "LangGraph", "PostgreSQL", "MVCC"],
                    "summary": "实现单库混合检索与多轮面试追问",
                }
            ],
        },
        preferences={},
        created_at=now,
        updated_at=now,
    )
    topics: list[InterviewTopicInfo] = [
        {
            "node_id": str(uuid.uuid4()),
            "code": "database.tx.mvcc",
            "name": "InnoDB MVCC 与幻读",
            "subject": "database",
            "difficulty": 3,
            "key_concepts": ["ReadView", "Undo Log", "Next-Key Lock"],
            "evidence_snippet": "快照读与当前读机制",
            "common_misconceptions": [],
        },
        {
            "node_id": str(uuid.uuid4()),
            "code": "llm_agent.langgraph.checkpoint",
            "name": "LangGraph 断点恢复",
            "subject": "llm_agent",
            "difficulty": 4,
            "key_concepts": ["thread_id", "interrupt", "AsyncPostgresSaver"],
            "evidence_snippet": "持久化状态机",
            "common_misconceptions": [],
        },
    ]

    test_graph = build_interview_graph(InMemorySaver())
    stored_sessions: dict[uuid.UUID, InterviewSession] = {}

    async def _fake_create_session(
        *,
        user_id: uuid.UUID,
        thread_id: str,
        target_role: str,
        focus_subjects: list[str],
        max_turns: int,
        current_turn: int,
        current_difficulty: int,
        resume_snapshot_json: dict[str, Any] | None,
        opening_turn: InterviewTurnRecord,
    ) -> InterviewSession:
        sid = uuid.uuid4()
        turn = InterviewTurn(
            id=uuid.uuid4(),
            session_id=sid,
            turn_index=opening_turn["turn_index"],
            followup_depth=opening_turn["followup_depth"],
            is_followup=opening_turn["is_followup"],
            node_code=opening_turn.get("node_code"),
            node_name=opening_turn.get("node_name"),
            subject=opening_turn.get("subject"),
            difficulty=opening_turn["difficulty"],
            question=opening_turn["question"],
            question_context=_build_question_context(opening_turn),
            answer=None,
            internal_eval_json=None,
            created_at=now,
            updated_at=now,
        )
        iv_session = InterviewSession(
            id=sid,
            user_id=user_id,
            thread_id=thread_id,
            target_role=target_role,
            focus_subjects=focus_subjects,
            max_turns=max_turns,
            current_turn=current_turn,
            current_difficulty=current_difficulty,
            status="in_progress",
            resume_snapshot_json=resume_snapshot_json,
            report_json=None,
            completed_at=None,
            created_at=now,
            updated_at=now,
            turns=[turn],
        )
        stored_sessions[sid] = iv_session
        return iv_session

    async def _fake_list_by_user(*, user_id: uuid.UUID, limit: int = 20) -> list[InterviewSession]:
        return [s for s in stored_sessions.values() if s.user_id == user_id][:limit]

    async def _fake_get_by_id(
        session_id: uuid.UUID, *, user_id: uuid.UUID
    ) -> InterviewSession | None:
        iv = stored_sessions.get(session_id)
        return iv if (iv and iv.user_id == user_id) else None

    async def _fake_sync_state(
        session_id: uuid.UUID,
        *,
        user_id: uuid.UUID,
        graph_state: InterviewState,
        completed: bool,
    ) -> InterviewSession | None:
        iv = stored_sessions.get(session_id)
        if iv is None or iv.user_id != user_id or iv.status != "in_progress":
            return None
        iv.current_turn = int(graph_state.get("current_turn", iv.current_turn))
        iv.current_difficulty = int(graph_state.get("current_difficulty", iv.current_difficulty))
        by_key = {(t.turn_index, t.followup_depth): t for t in iv.turns}
        ts = datetime.now(UTC)
        for rec in graph_state.get("turns") or []:
            key = (rec["turn_index"], rec["followup_depth"])
            if key in by_key:
                if rec.get("answer") and by_key[key].answer is None:
                    by_key[key].answer = rec["answer"]
                    by_key[key].answered_at = ts
                if rec.get("evaluation") is not None:
                    by_key[key].internal_eval_json = rec["evaluation"]
            else:
                iv.turns.append(
                    InterviewTurn(
                        id=uuid.uuid4(),
                        session_id=iv.id,
                        turn_index=key[0],
                        followup_depth=key[1],
                        is_followup=rec["is_followup"],
                        node_code=rec.get("node_code"),
                        node_name=rec.get("node_name"),
                        subject=rec.get("subject"),
                        difficulty=rec["difficulty"],
                        question=rec["question"],
                        question_context=_build_question_context(rec),
                        answer=rec.get("answer"),
                        internal_eval_json=rec.get("evaluation"),
                        created_at=ts,
                        updated_at=ts,
                    )
                )
        if completed:
            iv.status = "completed"
            iv.report_json = graph_state["report"]
            iv.completed_at = ts
        iv.updated_at = ts
        return iv

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. OpenAPI 注册检查与未授权 401 检查
            openapi = (await client.get("/openapi.json")).json()["paths"]
            assert "/api/v1/interviews" in openapi
            assert "/api/v1/interviews/{session_id}/answer" in openapi
            assert "/api/v1/interviews/{session_id}/answer/stream" in openapi
            assert "/api/v1/interviews/{session_id}/finish" in openapi
            assert "/api/v1/interviews/{session_id}/report" in openapi

            assert (
                await client.post("/api/v1/interviews", json={"target_role": "后端开发"})
            ).status_code == 401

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
                    "app.repositories.interview_repo.InterviewRepository.list_candidate_topics",
                    new=AsyncMock(return_value=topics),
                ),
                patch(
                    "app.repositories.interview_repo.InterviewRepository.create_session_with_opening_turn",
                    new=AsyncMock(side_effect=_fake_create_session),
                ),
                patch(
                    "app.repositories.interview_repo.InterviewRepository.list_by_user",
                    new=AsyncMock(side_effect=_fake_list_by_user),
                ),
                patch(
                    "app.repositories.interview_repo.InterviewRepository.get_by_id",
                    new=AsyncMock(side_effect=_fake_get_by_id),
                ),
                patch(
                    "app.repositories.interview_repo.InterviewRepository.sync_from_graph_state",
                    new=AsyncMock(side_effect=_fake_sync_state),
                ),
                patch(
                    "app.services.interview_service.get_interview_graph",
                    return_value=test_graph,
                ),
            ):
                # --- 场景 A：max_turns=1，主问题触发追问 -> 追问答完自动结场 ---
                start_resp = await client.post(
                    "/api/v1/interviews",
                    headers=headers,
                    json={"target_role": "Agent 开发工程师", "max_turns": 1},
                )
                assert start_resp.status_code == 201
                s_body = start_resp.json()
                sid = s_body["id"]
                assert s_body["status"] == "in_progress"
                assert s_body["current_turn"] == 1
                assert len(s_body["turns"]) == 1
                # 进行中严禁泄露 scoring_rubric 或 evaluation
                assert set(s_body["turns"][0]) == {
                    "turn_index",
                    "question",
                    "is_followup",
                    "answer",
                }
                assert "CS-Mentor 智能助教" in s_body["turns"][0]["question"]

                # 未完成前请求报告返回 409
                early_rep = await client.get(f"/api/v1/interviews/{sid}/report", headers=headers)
                assert early_rep.status_code == 409

                # 第 1 题部分回答 -> 触发追问（仍为第 1 轮，会话仍在进行中）
                ans1 = await client.post(
                    f"/api/v1/interviews/{sid}/answer",
                    headers=headers,
                    json={"answer": "InnoDB 使用 ReadView 实现快照读。"},
                )
                assert ans1.status_code == 200
                b1 = ans1.json()
                assert b1["status"] == "in_progress"
                assert b1["current_turn"] == 1
                assert len(b1["turns"]) == 2
                assert b1["turns"][1]["is_followup"] is True
                assert b1["turns"][1]["answer"] is None

                # 回答追问并补齐所有采分点 -> 唯一一轮完成，自动结场
                ans2 = await client.post(
                    f"/api/v1/interviews/{sid}/answer",
                    headers=headers,
                    json={
                        "answer": (
                            "结合追问补充：针对尚未展开说明的机制，Undo Log 版本链串联历史快照供 ReadView 判断，"
                            "而在当前读边界场景下依靠 Next-Key Lock 锁住记录和间隙彻底阻止幻读。"
                        )
                    },
                )
                assert ans2.status_code == 200
                b2 = ans2.json()
                assert b2["status"] == "completed"

                # 已结束后继续提交回答返回 409
                dup_ans = await client.post(
                    f"/api/v1/interviews/{sid}/answer",
                    headers=headers,
                    json={"answer": "再补一句"},
                )
                assert dup_ans.status_code == 409

                # 查询结场复盘报告 -> 揭晓采分点、逐次评分与多维得分
                rep_resp = await client.get(f"/api/v1/interviews/{sid}/report", headers=headers)
                assert rep_resp.status_code == 200
                rep = rep_resp.json()
                assert rep["status"] == "completed"
                assert rep["report"]["overall_score"] is not None
                assert len(rep["turns"]) == 2
                assert len(rep["turns"][0]["scoring_rubric"]) >= 2
                assert rep["turns"][0]["evaluation"]["score"] > 0

                # --- 场景 B：max_turns=3，答完第 1 题进入第 2 题后主动提前交卷 ---
                start2 = await client.post(
                    "/api/v1/interviews",
                    headers=headers,
                    json={"target_role": "Agent 开发工程师", "max_turns": 3},
                )
                sid2 = start2.json()["id"]

                await client.post(
                    f"/api/v1/interviews/{sid2}/answer",
                    headers=headers,
                    json={
                        "answer": (
                            "InnoDB 通过 ReadView 与 Undo Log 版本链支撑非阻塞快照读，"
                            "同时在当前读场景下采用 Next-Key Lock 锁定记录与间隙防止幻读。"
                        )
                    },
                )
                fin_resp = await client.post(f"/api/v1/interviews/{sid2}/finish", headers=headers)
                assert fin_resp.status_code == 200
                fin_body = fin_resp.json()
                assert fin_body["status"] == "completed"
                assert fin_body["turns"][-1]["answer"] is None
                assert fin_body["turns"][-1]["evaluation"] is None
                assert fin_body["turns"][0]["evaluation"] is not None

                # 列表接口可查出两场模拟面试记录
                list_resp = await client.get("/api/v1/interviews", headers=headers)
                assert list_resp.status_code == 200
                assert len(list_resp.json()) == 2

                # --- 场景 C：模拟面试语音口述转写接口 (/api/v1/interviews/transcribe) ---
                # 1) 未配置 ASR_API_KEY 时返回 503 清晰提示
                with (
                    patch.object(settings, "ASR_API_KEY", ""),
                    patch.object(settings, "RERANK_API_KEY", ""),
                ):
                    no_key_resp = await client.post(
                        "/api/v1/interviews/transcribe",
                        headers=headers,
                        files={
                            "file": ("voice.webm", b"\x1a\x45\xdf\xa3fake_webm_audio", "audio/webm")
                        },
                    )
                    assert no_key_resp.status_code == 503
                    assert "ASR_API_KEY" in no_key_resp.json()["detail"]

                # 2) 非音频文件类型（如 application/json）返回 400，空文件返回 400
                bad_mime_resp = await client.post(
                    "/api/v1/interviews/transcribe",
                    headers=headers,
                    files={"file": ("hack.txt", b"hello", "text/plain")},
                )
                assert bad_mime_resp.status_code == 400

                empty_audio_resp = await client.post(
                    "/api/v1/interviews/transcribe",
                    headers=headers,
                    files={"file": ("empty.webm", b"", "audio/webm")},
                )
                assert empty_audio_resp.status_code == 400

                # 3) 配置 ASR_API_KEY 后，正常转发至 /audio/transcriptions、清洗控制标签并支持防作弊术语纠错
                fake_httpx_resp = MagicMock()
                fake_httpx_resp.raise_for_status.return_value = None
                fake_httpx_resp.json.return_value = {
                    "text": "<|zh|><|NEUTRAL|><|Speech|>一诺db快照读使用read view和undo log解决换读"
                }
                fake_asr_http_client = AsyncMock()
                fake_asr_http_client.__aenter__.return_value = fake_asr_http_client
                fake_asr_http_client.post = AsyncMock(return_value=fake_httpx_resp)

                # 3a) 无 LLM_API_KEY 时：自动剥离 SenseVoice 控制标签并原样返回
                with (
                    patch.object(settings, "ASR_API_KEY", "sk-test-asr-key"),
                    patch(
                        "app.services.asr_service.httpx.AsyncClient",
                        return_value=fake_asr_http_client,
                    ),
                ):
                    ok_asr = await client.post(
                        "/api/v1/interviews/transcribe",
                        headers=headers,
                        files={
                            "file": (
                                "interview_voice.webm",
                                b"\x1a\x45\xdf\xa3valid_opus_bytes",
                                "audio/webm;codecs=opus",
                            )
                        },
                    )
                    assert ok_asr.status_code == 200
                    asr_body = ok_asr.json()
                    assert "<|zh|>" not in asr_body["text"]
                    assert asr_body["post_corrected"] is False
                    assert asr_body["raw_text"] is None
                    assert asr_body["model"] == settings.ASR_MODEL
                    assert asr_body["latency_ms"] >= 0.0

                # 3b) 开启 LLM_API_KEY 并传入 question_hint：修正同音计算机术语且保留 raw_text
                fake_corrector_llm = AsyncMock()
                fake_corrector_llm.ainvoke = AsyncMock(
                    return_value=MagicMock(
                        content="InnoDB 快照读使用 ReadView 和 Undo Log 解决幻读。"
                    )
                )
                with (
                    patch.object(settings, "ASR_API_KEY", "sk-test-asr-key"),
                    patch.object(settings, "LLM_API_KEY", "sk-test-llm-key"),
                    patch(
                        "app.services.asr_service.httpx.AsyncClient",
                        return_value=fake_asr_http_client,
                    ),
                    patch(
                        "app.services.asr_service.get_chat_model",
                        return_value=fake_corrector_llm,
                    ),
                ):
                    corrected_asr = await client.post(
                        "/api/v1/interviews/transcribe",
                        headers=headers,
                        data={"question_hint": "请解释 InnoDB MVCC 如何处理快照读与幻读问题？"},
                        files={
                            "file": (
                                "interview_voice.webm",
                                b"\x1a\x45\xdf\xa3valid_opus_bytes",
                                "audio/webm;codecs=opus",
                            )
                        },
                    )
                    assert corrected_asr.status_code == 200
                    c_body = corrected_asr.json()
                    assert c_body["post_corrected"] is True
                    assert "InnoDB" in c_body["text"] and "幻读" in c_body["text"]
                    assert c_body["raw_text"] == "一诺db快照读使用read view和undo log解决换读"

                # 3c) 防作弊长度护栏：若大模型试图替考生扩写超过 1.35x 长度的答案，必须拒绝并回退原始转写
                fake_cheating_llm = AsyncMock()
                fake_cheating_llm.ainvoke = AsyncMock(
                    return_value=MagicMock(
                        content=(
                            "InnoDB 快照读通过 MVCC 多版本并发控制生成 ReadView 一致性视图并遍历 Undo Log 版本链，"
                            "而在当前读场景下配合 Next-Key Lock 临键锁锁住索引记录与间隙从而彻底阻断幻读。"
                        )
                    )
                )
                with (
                    patch.object(settings, "ASR_API_KEY", "sk-test-asr-key"),
                    patch.object(settings, "LLM_API_KEY", "sk-test-llm-key"),
                    patch(
                        "app.services.asr_service.httpx.AsyncClient",
                        return_value=fake_asr_http_client,
                    ),
                    patch(
                        "app.services.asr_service.get_chat_model",
                        return_value=fake_cheating_llm,
                    ),
                ):
                    guarded_asr = await client.post(
                        "/api/v1/interviews/transcribe",
                        headers=headers,
                        data={"question_hint": "请解释 InnoDB MVCC 如何处理幻读？"},
                        files={
                            "file": (
                                "interview_voice.webm",
                                b"\x1a\x45\xdf\xa3valid_opus_bytes",
                                "audio/webm;codecs=opus",
                            )
                        },
                    )
                    assert guarded_asr.status_code == 200
                    g_body = guarded_asr.json()
                    assert g_body["post_corrected"] is False
                    assert g_body["text"] == "一诺db快照读使用read view和undo log解决换读"
                    assert g_body["raw_text"] is None

                # --- 场景 D：LangGraph 节点级 SSE 流式作答接口 (/answer/stream) ---
                # 1) 对已完结会话发起流式作答：进流前前置校验直接返回 409 JSON
                completed_stream = await client.post(
                    f"/api/v1/interviews/{sid}/answer/stream",
                    headers=headers,
                    json={"answer": "向已结束面试流式提交"},
                )
                assert completed_stream.status_code == 409

                # 2) 新开一场面试，通过 /answer/stream 提交部分回答 -> 依次收到 stage / token / done 且不泄露内部评分
                start_s = await client.post(
                    "/api/v1/interviews",
                    headers=headers,
                    json={"target_role": "Agent 开发工程师", "max_turns": 2},
                )
                sid_stream = start_s.json()["id"]
                stream_resp = await client.post(
                    f"/api/v1/interviews/{sid_stream}/answer/stream",
                    headers=headers,
                    json={"answer": "InnoDB 使用 ReadView 判断可见性。"},
                )
                assert stream_resp.status_code == 200
                assert "text/event-stream" in stream_resp.headers["content-type"]

                stage_nodes: list[str] = []
                question_tokens: list[str] = []
                done_session: dict[str, Any] | None = None
                curr_event = ""
                for line in stream_resp.text.splitlines():
                    if line.startswith("event: "):
                        curr_event = line[7:].strip()
                    elif line.startswith("data: "):
                        payload = json.loads(line[6:])
                        if curr_event == "stage":
                            stage_nodes.append(payload["node"])
                            assert "score" not in payload and "scoring_rubric" not in payload
                        elif curr_event == "token":
                            question_tokens.append(payload["content"])
                        elif curr_event == "done":
                            done_session = payload["session"]

                assert stage_nodes == ["evaluate_answer", "ask_followup", "streaming_question"]
                assert "追问" in "".join(question_tokens)
                assert done_session is not None
                assert done_session["current_turn"] == 1
                assert len(done_session["turns"]) == 2
                assert done_session["turns"][1]["is_followup"] is True
    finally:
        app.dependency_overrides.clear()
