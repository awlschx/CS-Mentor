from fastapi import APIRouter
from sqlalchemy import func, select, text

from app.api.deps import DbSession
from app.api.v1 import auth, interview, knowledge, learning, plan, profile, quiz
from app.core.config import settings
from app.core.llm import embedding_service
from app.core.observability import is_langfuse_active, observability_registry
from app.core.redis import ping_redis
from app.models.knowledge import KbChunk, KbDocument, KnowledgeNode

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(profile.router)
api_router.include_router(knowledge.router)
api_router.include_router(learning.router)
api_router.include_router(plan.router)
api_router.include_router(quiz.router)
api_router.include_router(interview.router)


@api_router.get(
    "/system/health", tags=["系统监控 (System)"], summary="检查数据库、Redis、模型配置与知识库统计"
)
async def system_health(session: DbSession) -> dict:
    db_ok = False
    pgvector_ok = False
    node_count = 0
    doc_count = 0
    chunk_count = 0

    try:
        await session.execute(text("SELECT 1"))
        db_ok = True
        ext_row = (
            await session.execute(text("SELECT extname FROM pg_extension WHERE extname = 'vector'"))
        ).scalar_one_or_none()
        pgvector_ok = ext_row == "vector"
        node_count = int(
            (await session.execute(select(func.count(KnowledgeNode.id)))).scalar_one() or 0
        )
        doc_count = int(
            (await session.execute(select(func.count(KbDocument.id)))).scalar_one() or 0
        )
        chunk_count = int((await session.execute(select(func.count(KbChunk.id)))).scalar_one() or 0)
    except Exception:
        db_ok = False

    redis_ok = await ping_redis()

    return {
        "app": settings.APP_NAME,
        "env": settings.APP_ENV,
        "postgres_connected": db_ok,
        "pgvector_enabled": pgvector_ok,
        "redis_connected": redis_ok,
        "llm_mode": f"cloud ({settings.LLM_MODEL})"
        if settings.has_llm_key
        else "offline_preview (未配置 LLM_API_KEY)",
        "embedding_mode": (
            f"cloud ({settings.EMBEDDING_MODEL})"
            if embedding_service.provider_mode == "cloud_api"
            else "local_hash_fallback (未配置 EMBEDDING_API_KEY)"
        ),
        "rerank_mode": (
            f"cloud ({settings.RERANK_MODEL})" if settings.has_rerank_key else "lexical_rrf_fusion"
        ),
        "asr_mode": (
            f"cloud ({settings.ASR_MODEL})"
            if settings.has_asr_key
            else "unconfigured (未配置 ASR_API_KEY)"
        ),
        "observability_mode": (
            "langfuse + local_ring_buffer" if is_langfuse_active() else "local_ring_buffer"
        ),
        "stats": {
            "knowledge_nodes": node_count,
            "kb_documents": doc_count,
            "kb_chunks": chunk_count,
        },
    }


@api_router.get(
    "/system/metrics",
    tags=["系统监控 (System)"],
    summary="查看 HTTP 请求 P95 延迟、大模型调用 Token 消耗与最近追踪记录",
)
async def system_metrics() -> dict:
    return observability_registry.snapshot()
