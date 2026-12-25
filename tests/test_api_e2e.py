import json
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.core.database import engine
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

        # 5. 自定义 Markdown 文档入库与哈希幂等去重
        custom_doc = {
            "title": "Redis 渐进式 Rehash 核心笔记",
            "subject": "dsa",
            "knowledge_node_code": "dsa.hash_table",
            "content": "# Redis 字典扩容\n\n## 渐进式 Rehash 步骤\n\n同时维护 ht[0] 与 ht[1] 两张哈希表，将迁移开销分摊到每次增删改查操作中，避免单线程阻塞。",
        }
        doc_resp_1 = await client.post("/api/v1/knowledge/documents", json=custom_doc)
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

    await engine.dispose()
