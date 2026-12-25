import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class KnowledgeNodeTreeItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    subject: str
    name: str
    parent_id: uuid.UUID | None
    difficulty: int
    importance_weight: float
    description: str | None
    key_concepts: list[str]
    prerequisites: list[str] = Field(default_factory=list, description="前置依赖知识点 code 列表")
    children: list["KnowledgeNodeTreeItem"] = Field(default_factory=list)


class KnowledgeTreeResponse(BaseModel):
    total_nodes: int
    subjects: list[str]
    tree: list[KnowledgeNodeTreeItem]


class DocumentIngestRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=255, description="文档标题")
    subject: str = Field(
        ...,
        min_length=2,
        max_length=50,
        description="所属学科，如 llm_agent/database/os/network/dsa",
    )
    knowledge_node_code: str | None = Field(default=None, description="可选关联的知识点编码")
    source_type: str = Field(default="markdown", max_length=32)
    content: str = Field(..., min_length=20, description="Markdown 知识文档正文")
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    force_reindex: bool = Field(default=False, description="内容相同时是否强制重新切片向量化")


class DocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    subject: str
    knowledge_node_id: uuid.UUID | None
    source_type: str
    chunk_count: int
    status: str
    created_at: datetime


class DocumentIngestResponse(BaseModel):
    document: DocumentRead
    deduplicated: bool
    embedding_mode: str


class RetrievedChunkItem(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    subject: str
    heading_path: str
    content: str
    vector_score: float = 0.0
    fts_score: float = 0.0
    rrf_score: float = 0.0
    rerank_score: float = 0.0
    recall_sources: list[str] = Field(default_factory=list)


class RetrieveRequest(BaseModel):
    query: str = Field(..., min_length=2, max_length=1000, description="用户查询问题")
    subject: str | None = Field(default=None, description="按学科过滤")
    knowledge_node_code: str | None = Field(default=None, description="按知识点编码过滤")
    top_k: int = Field(default=4, ge=1, le=15, description="最终返回切片数")
    enable_rewrite: bool = Field(default=True, description="是否开启 Query 改写")
    enable_rerank: bool = Field(default=True, description="是否开启 Rerank 重排")


class RetrieveDebugInfo(BaseModel):
    original_query: str
    rewritten_query: str
    extracted_keywords: list[str]
    rewrite_mode: str
    embedding_mode: str
    rerank_mode: str
    vector_candidates: int
    fts_candidates: int
    evidence_sufficient: bool
    latency_ms: float


class RetrieveResponse(BaseModel):
    items: list[RetrievedChunkItem]
    debug: RetrieveDebugInfo


class TutorAskRequest(BaseModel):
    question: str = Field(
        ..., min_length=2, max_length=1500, description="向 CS-Mentor Tutor 提问的内容"
    )
    subject: str | None = Field(default=None, description="限定学科范围（可选）")
    knowledge_node_code: str | None = Field(default=None, description="限定知识点编码（可选）")
    top_k: int = Field(default=4, ge=1, le=10)
    enable_rewrite: bool = True
    enable_rerank: bool = True


class SeedSummaryResponse(BaseModel):
    nodes_created: int
    edges_created: int
    documents_ingested: int
    total_chunks: int
    embedding_mode: str
