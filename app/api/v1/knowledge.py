from fastapi import APIRouter, Query, status

from app.api.deps import DbSession
from app.core.redis import (
    KNOWLEDGE_TREE_CACHE_PREFIX,
    cache_delete_prefix,
    cache_get_json,
    cache_set_json,
)
from app.repositories.knowledge_repo import KnowledgeRepository
from app.schemas.knowledge import (
    DocumentIngestRequest,
    DocumentIngestResponse,
    DocumentRead,
    KnowledgeTreeResponse,
    RetrieveRequest,
    RetrieveResponse,
    SeedSummaryResponse,
)
from app.services.rag.ingestion import IngestionService
from app.services.rag.pipeline import AgenticRagPipeline
from app.services.seed_service import SeedService

router = APIRouter(prefix="/knowledge", tags=["知识体系与 Agentic RAG 知识库 (Knowledge)"])


@router.post(
    "/seed",
    response_model=SeedSummaryResponse,
    summary="一键初始化 CS 核心学科知识树与精选八股/Agent 知识库文档",
)
async def seed_knowledge_base(
    session: DbSession,
    force_reindex: bool = Query(default=False, description="是否强制重新向量化已有种子文档"),
) -> SeedSummaryResponse:
    summary = await SeedService(session).seed_all(force_reindex=force_reindex)
    await cache_delete_prefix(KNOWLEDGE_TREE_CACHE_PREFIX)
    return summary


@router.get(
    "/tree",
    response_model=KnowledgeTreeResponse,
    summary="获取计算机学科知识点拓扑树及前置依赖关系（Redis 旁路缓存加速）",
)
async def get_knowledge_tree(
    session: DbSession,
    subject: str | None = Query(
        default=None, description="按学科过滤，如 llm_agent/database/os/network/dsa"
    ),
) -> KnowledgeTreeResponse:
    cache_key = f"{KNOWLEDGE_TREE_CACHE_PREFIX}{(subject or 'all').strip().lower() or 'all'}"
    cached = await cache_get_json(cache_key)
    if cached is not None:
        return KnowledgeTreeResponse.model_validate(cached)

    total, subjects, tree = await KnowledgeRepository(session).build_knowledge_tree(subject=subject)
    resp = KnowledgeTreeResponse(total_nodes=total, subjects=subjects, tree=tree)
    await cache_set_json(cache_key, resp.model_dump(mode="json"), ttl_seconds=600)
    return resp


@router.get(
    "/documents",
    response_model=list[DocumentRead],
    summary="查看已入库的 RAG 知识文档列表",
)
async def list_kb_documents(
    session: DbSession,
    subject: str | None = Query(default=None, description="按学科过滤"),
) -> list[DocumentRead]:
    docs = await KnowledgeRepository(session).list_documents(subject=subject)
    return [DocumentRead.model_validate(d) for d in docs]


@router.post(
    "/documents",
    response_model=DocumentIngestResponse,
    status_code=status.HTTP_201_CREATED,
    summary="导入自定义 Markdown 知识文档（自动层级切片 + 向量化 + 全文索引）",
)
async def ingest_kb_document(
    payload: DocumentIngestRequest,
    session: DbSession,
) -> DocumentIngestResponse:
    return await IngestionService(session).ingest_document(payload)


@router.post(
    "/retrieve",
    response_model=RetrieveResponse,
    summary="Agentic RAG 混合检索与重排调试接口（返回双路得分、改写结果与耗时）",
)
async def retrieve_knowledge(
    payload: RetrieveRequest,
    session: DbSession,
) -> RetrieveResponse:
    return await AgenticRagPipeline(session).retrieve(payload)
