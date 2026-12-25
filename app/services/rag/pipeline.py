import json
import time
from collections.abc import AsyncIterator

from langchain_core.messages import HumanMessage, SystemMessage
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.llm import embedding_service, stream_chat_or_fallback
from app.models.user import User
from app.repositories.knowledge_repo import KnowledgeRepository
from app.repositories.user_repo import UserRepository
from app.schemas.knowledge import (
    RetrieveDebugInfo,
    RetrieveRequest,
    RetrieveResponse,
    TutorAskRequest,
)
from app.services.rag.reranker import rerank_candidates
from app.services.rag.rewriter import rewrite_query
from app.services.rag.tokenizer import build_or_tsquery


class AgenticRagPipeline:
    """Agentic RAG 完整执行链路：Query 改写 ➔ HNSW+GIN 混合召回(RRF) ➔ Rerank 重排 ➔ 证据充分性校验."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = KnowledgeRepository(session)

    async def retrieve(self, req: RetrieveRequest) -> RetrieveResponse:
        t0 = time.perf_counter()

        # 1. 可选按知识点 code 解析过滤 ID
        node_id = None
        if req.knowledge_node_code:
            node = await self.repo.get_node_by_code(req.knowledge_node_code)
            if node is not None:
                node_id = node.id

        # 2. Query 改写与关键词提取
        rewrite_res = await rewrite_query(req.query, enabled=req.enable_rewrite)

        # 3. 查询向量化 + 全文检索 tsquery 构造
        query_vec = await embedding_service.embed_query(rewrite_res.rewritten_query)
        tsq_str = build_or_tsquery(rewrite_res.rewritten_query, rewrite_res.keywords)

        # 4. HNSW 向量召回 + GIN 全文召回 + RRF 融合
        candidate_k = max(16, req.top_k * 4)
        candidates, vec_cnt, fts_cnt = await self.repo.hybrid_search_rrf(
            query_embedding=query_vec,
            tsquery_str=tsq_str,
            subject=req.subject,
            knowledge_node_id=node_id,
            candidate_k=candidate_k,
        )

        # 5. Rerank 重排
        top_items, rerank_mode = await rerank_candidates(
            query=req.query,
            keywords=rewrite_res.keywords,
            candidates=candidates,
            top_k=req.top_k,
            enabled=req.enable_rerank,
        )

        # 6. 证据充分性判定（防止无相关知识时强行编造）
        evidence_ok = bool(
            top_items
            and (
                top_items[0].rerank_score >= 0.25
                or top_items[0].fts_score > 0.01
                or top_items[0].vector_score >= 0.30
            )
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

        return RetrieveResponse(
            items=top_items,
            debug=RetrieveDebugInfo(
                original_query=req.query,
                rewritten_query=rewrite_res.rewritten_query,
                extracted_keywords=rewrite_res.keywords,
                rewrite_mode=rewrite_res.mode,
                embedding_mode=embedding_service.provider_mode,
                rerank_mode=rerank_mode,
                vector_candidates=vec_cnt,
                fts_candidates=fts_cnt,
                evidence_sufficient=evidence_ok,
                latency_ms=elapsed_ms,
            ),
        )

    async def stream_tutor_answer(
        self,
        req: TutorAskRequest,
        user: User | None = None,
    ) -> AsyncIterator[str]:
        """SSE 流式答疑生成器：依次推送 `retrieval` 诊断事件、`token` 增量事件与 `done` 完成事件."""
        retrieve_resp = await self.retrieve(
            RetrieveRequest(
                query=req.question,
                subject=req.subject,
                knowledge_node_code=req.knowledge_node_code,
                top_k=req.top_k,
                enable_rewrite=req.enable_rewrite,
                enable_rerank=req.enable_rerank,
            )
        )

        # 先向前端推送检索与重排元数据，方便实时展示引用来源卡片与耗时
        meta_payload = retrieve_resp.model_dump(mode="json")
        yield f"event: retrieval\ndata: {json.dumps(meta_payload, ensure_ascii=False)}\n\n"

        profile_hint = ""
        if user is not None:
            profile = await UserRepository(self.session).get_or_create_profile(user.id)
            profile_hint = (
                f"\n当前学生画像：目标岗位「{profile.target_role}」，"
                f"阶段「{profile.target_level}」。"
            )
            if profile.weakness_summary:
                profile_hint += f"历史薄弱点摘要：{profile.weakness_summary}。"

        if retrieve_resp.items:
            evidence_blocks = []
            for idx, item in enumerate(retrieve_resp.items, start=1):
                evidence_blocks.append(
                    f"[证据 {idx}] 来源：《{item.document_title}》({item.heading_path})\n{item.content}"
                )
            context_str = "\n\n".join(evidence_blocks)
        else:
            context_str = "（当前本地知识库尚未检索到直接匹配的切片）"

        evidence_notice = (
            "知识库证据充足，请优先依据检索证据严谨作答，并在关键结论处用 `[证据 1]` 等标注来源。"
            if retrieve_resp.debug.evidence_sufficient
            else "注意：本地知识库匹配度较低，请先明确告知“本地知识库暂无直接切片”，再基于通用计算机科学原理谨慎补充解答。"
        )

        sys_prompt = (
            "你是 CS-Mentor 计算机专业导师与技术面试教练。"
            f"{profile_hint}\n"
            f"{evidence_notice}\n"
            "讲解风格要求：结构清晰、直击底层机制与高频面试追问点，避免空泛套话。"
        )
        user_prompt = f"### 检索到的参考证据：\n{context_str}\n\n### 学生提问：\n{req.question}"

        async for token in stream_chat_or_fallback(
            messages=[SystemMessage(content=sys_prompt), HumanMessage(content=user_prompt)],
            fallback_context=context_str,
            question=req.question,
        ):
            yield f"event: token\ndata: {json.dumps({'content': token}, ensure_ascii=False)}\n\n"

        yield 'event: done\ndata: {"status": "completed"}\n\n'
