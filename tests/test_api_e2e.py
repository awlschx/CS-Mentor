import json
import uuid
from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.core.config import settings
from app.core.database import engine
from app.core.redis import close_redis
from app.main import app


async def _is_postgres_ready() -> bool:
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
            return True
    except Exception:
        return False


@pytest.mark.asyncio
async def test_phase1_end_to_end_flow() -> None:
    if not await _is_postgres_ready():
        pytest.skip("PostgreSQL (pgvector) 实例未启动，跳过端到端数据库集成测试")

    unique_suffix = uuid.uuid4().hex[:8]
    email = f"e2e_{unique_suffix}@csmentor.dev"
    username = f"student_{unique_suffix}"
    password = "Password123!"

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. 健康检查与 /playground 页面可用性
        health_resp = await client.get("/api/v1/system/health")
        assert health_resp.status_code == 200
        health_body = health_resp.json()
        assert health_body["postgres_connected"] is True
        assert health_body["pgvector_enabled"] is True

        pg_resp = await client.get("/playground")
        assert pg_resp.status_code == 200
        assert "CS-Mentor" in pg_resp.text

        # 2. 用户注册 -> 重复注册 409 -> 登录 -> /me
        reg_resp = await client.post(
            "/api/v1/auth/register",
            json={
                "email": email,
                "username": username,
                "password": password,
                "target_role": "Agent 应用工程师",
            },
        )
        assert reg_resp.status_code == 201
        token = reg_resp.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        dup_resp = await client.post(
            "/api/v1/auth/register",
            json={"email": email, "username": username, "password": password},
        )
        assert dup_resp.status_code == 409

        login_resp = await client.post(
            "/api/v1/auth/login",
            json={"account": username, "password": password},
        )
        assert login_resp.status_code == 200

        me_resp = await client.get("/api/v1/auth/me", headers=headers)
        assert me_resp.status_code == 200
        assert me_resp.json()["email"] == email

        # 3. 学习画像读取与更新
        prof_get = await client.get("/api/v1/profile", headers=headers)
        assert prof_get.status_code == 200
        assert prof_get.json()["profile"]["target_role"] == "Agent 应用工程师"

        prof_patch = await client.patch(
            "/api/v1/profile",
            headers=headers,
            json={
                "weekly_hours": 25,
                "weakness_summary": "对 InnoDB MVCC 幻读边界与 Linux epoll ET 模式不熟",
            },
        )
        assert prof_patch.status_code == 200
        assert prof_patch.json()["weekly_hours"] == 25

        # 4. 一键初始化 CS 种子知识树与精选文档
        seed_resp = await client.post("/api/v1/knowledge/seed")
        assert seed_resp.status_code == 200
        assert seed_resp.json()["total_chunks"] >= 10

        tree_resp = await client.get("/api/v1/knowledge/tree")
        assert tree_resp.status_code == 200
        tree_body = tree_resp.json()
        assert tree_body["total_nodes"] >= 15
        assert "llm_agent" in tree_body["subjects"]
        assert "database" in tree_body["subjects"]

        # 5. 自定义 Markdown 文档入库（force_reindex 保证多次运行测试幂等）与哈希去重验证
        custom_doc = {
            "title": "Redis 渐进式 Rehash 核心笔记",
            "subject": "dsa",
            "knowledge_node_code": "dsa.hash_table",
            "content": "# Redis 字典扩容\n\n## 渐进式 Rehash 步骤\n\n同时维护 ht[0] 与 ht[1] 两张哈希表，将迁移开销分摊到每次增删改查操作中，避免单线程阻塞。",
        }
        doc_resp_1 = await client.post(
            "/api/v1/knowledge/documents",
            json={**custom_doc, "force_reindex": True},
        )
        assert doc_resp_1.status_code == 201
        assert doc_resp_1.json()["deduplicated"] is False

        doc_resp_2 = await client.post("/api/v1/knowledge/documents", json=custom_doc)
        assert doc_resp_2.status_code == 201
        assert doc_resp_2.json()["deduplicated"] is True

        # 6. Agentic RAG 混合检索精准度验证
        ret_mvcc = await client.post(
            "/api/v1/knowledge/retrieve",
            json={"query": "InnoDB 在可重复读级别下是如何解决幻读的？", "top_k": 3},
        )
        assert ret_mvcc.status_code == 200
        mvcc_data = ret_mvcc.json()
        assert mvcc_data["debug"]["evidence_sufficient"] is True
        assert len(mvcc_data["items"]) >= 1
        assert (
            "MVCC" in mvcc_data["items"][0]["document_title"]
            or "幻读" in mvcc_data["items"][0]["content"]
        )

        ret_epoll = await client.post(
            "/api/v1/knowledge/retrieve",
            json={"query": "epoll 为什么比 select 快？红黑树和就绪链表起什么作用？", "top_k": 3},
        )
        assert ret_epoll.status_code == 200
        epoll_data = ret_epoll.json()
        assert epoll_data["debug"]["evidence_sufficient"] is True
        assert "epoll" in epoll_data["items"][0]["content"].lower()

        # 7. Tutor SSE 流式答疑全链路验证
        stream_resp = await client.post(
            "/api/v1/learning/ask",
            headers=headers,
            json={"question": "为什么需要 RRF 混合检索和 LangGraph Checkpointer？", "top_k": 3},
        )
        assert stream_resp.status_code == 200
        assert "text/event-stream" in stream_resp.headers["content-type"]

        raw_sse = stream_resp.text
        assert "event: retrieval" in raw_sse
        assert "event: token" in raw_sse
        assert "event: done" in raw_sse

        # 解析 SSE token 内容确保完整可读
        tokens: list[str] = []
        lines = raw_sse.splitlines()
        cur_evt = ""
        for line in lines:
            if line.startswith("event: "):
                cur_evt = line[7:].strip()
            elif line.startswith("data: ") and cur_evt == "token":
                tokens.append(json.loads(line[6:])["content"])
        full_answer = "".join(tokens)
        assert len(full_answer) > 30

    await close_redis()
    await engine.dispose()


@pytest.mark.asyncio
async def test_phase2_planner_hitl_postgres_e2e_flow() -> None:
    """在真实 PostgreSQL + AsyncPostgresSaver 下验证 Planner 生成草稿 -> 打回重排 -> 确认生效 -> 查询当前计划闭环."""
    if not await _is_postgres_ready():
        pytest.skip("PostgreSQL (pgvector) 实例未启动，跳过端到端数据库集成测试")

    unique_suffix = uuid.uuid4().hex[:8]
    email = f"planner_{unique_suffix}@csmentor.dev"
    username = f"planner_{unique_suffix}"
    password = "Password123!"

    with patch.object(settings, "LLM_API_KEY", ""):
        async with app.router.lifespan_context(app):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://testserver") as client:
                await client.post("/api/v1/knowledge/seed")

                reg_resp = await client.post(
                    "/api/v1/auth/register",
                    json={
                        "email": email,
                        "username": username,
                        "password": password,
                        "target_role": "Agent 开发工程师",
                    },
                )
                assert reg_resp.status_code == 201
                headers = {"Authorization": f"Bearer {reg_resp.json()['access_token']}"}

                # 1. 尚未确认任何计划时 /plans/current 返回 404
                curr_404 = await client.get("/api/v1/plans/current", headers=headers)
                assert curr_404.status_code == 404

                # 2. 生成初版计划草稿 (v1, status=draft)
                gen_resp = await client.post(
                    "/api/v1/plans/generate",
                    headers=headers,
                    json={"learning_goal": "4周掌握 LangGraph 与数据库核心考点", "target_weeks": 3},
                )
                assert gen_resp.status_code == 201
                draft_v1 = gen_resp.json()
                plan_id = draft_v1["id"]
                assert draft_v1["status"] == "draft"
                assert draft_v1["version"] == 1
                assert len(draft_v1["items"]) >= 2

                # 3. 人工打回重排 -> 从 PostgreSQL Checkpoint 恢复并生成 v2 草稿
                revise_resp = await client.post(
                    f"/api/v1/plans/{plan_id}/review",
                    headers=headers,
                    json={"approved": False, "feedback": "请把第一周节奏放缓并突出 MVCC"},
                )
                assert revise_resp.status_code == 200
                draft_v2 = revise_resp.json()
                assert draft_v2["status"] == "draft"
                assert draft_v2["version"] == 2
                assert draft_v2["feedback_history"] == [
                    {"version": 1, "feedback": "请把第一周节奏放缓并突出 MVCC"}
                ]
                assert "请把第一周节奏放缓并突出 MVCC" in draft_v2["goal_summary"]

                # 4. 人工确认通过 -> status 变为 active
                approve_resp = await client.post(
                    f"/api/v1/plans/{plan_id}/review",
                    headers=headers,
                    json={"approved": True, "feedback": "排期合理，确认执行"},
                )
                assert approve_resp.status_code == 200
                active_plan = approve_resp.json()
                assert active_plan["status"] == "active"
                assert active_plan["version"] == 2
                assert active_plan["confirmed_at"] is not None

                # 5. 已生效计划再次调用 /review 返回 409
                conflict_resp = await client.post(
                    f"/api/v1/plans/{plan_id}/review",
                    headers=headers,
                    json={"approved": True},
                )
                assert conflict_resp.status_code == 409

                # 6. 查询 /plans/current 返回刚确认生效的 v2 计划
                curr_200 = await client.get("/api/v1/plans/current", headers=headers)
                assert curr_200.status_code == 200
                curr_plan = curr_200.json()
                assert curr_plan["id"] == plan_id
                assert curr_plan["version"] == 2

                # 7. 串联 Quiz 出题 -> 作答判卷 -> 掌握度账本 (/profile/mastery) 与计划状态更新闭环
                first_item = curr_plan["items"][0]
                tree_resp = await client.get("/api/v1/knowledge/tree")
                assert tree_resp.status_code == 200

                def _find_code(nodes: list[dict], target_id: str) -> str | None:
                    for n in nodes:
                        if n["id"] == target_id:
                            return n["code"]
                        found = _find_code(n.get("children", []), target_id)
                        if found:
                            return found
                    return None

                target_code = _find_code(tree_resp.json()["tree"], first_item["knowledge_node_id"])
                assert target_code is not None

                quiz_gen = await client.post(
                    "/api/v1/quizzes/generate",
                    headers=headers,
                    json={
                        "knowledge_node_code": target_code,
                        "question_type": "single_choice",
                        "plan_item_id": first_item["id"],
                    },
                )
                assert quiz_gen.status_code == 201
                question_body = quiz_gen.json()
                assert "reference_answer" not in question_body
                assert len(question_body["options"]) == 4

                quiz_sub = await client.post(
                    f"/api/v1/quizzes/{question_body['id']}/submit",
                    headers=headers,
                    json={
                        "user_answer": "A",
                        "plan_id": plan_id,
                        "time_spent_seconds": 18,
                    },
                )
                assert quiz_sub.status_code == 200
                eval_body = quiz_sub.json()
                assert eval_body["score"] == 100.0
                assert eval_body["mastery_after"] > eval_body["mastery_before"]
                assert "reference_answer" in eval_body

                mastery_resp = await client.get("/api/v1/profile/mastery", headers=headers)
                assert mastery_resp.status_code == 200
                mastery_rows = mastery_resp.json()
                assert any(
                    row["knowledge_node_id"] == first_item["knowledge_node_id"]
                    and row["mastery_score"] == eval_body["mastery_after"]
                    for row in mastery_rows
                )

    await close_redis()
    await engine.dispose()
