import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.config import settings
from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class KnowledgeNode(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """计算机学科知识点拓扑树节点."""

    __tablename__ = "knowledge_nodes"

    code: Mapped[str] = mapped_column(String(120), unique=True, index=True, nullable=False)
    subject: Mapped[str] = mapped_column(String(50), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("knowledge_nodes.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    difficulty: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    importance_weight: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    key_concepts: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)

    parent: Mapped["KnowledgeNode | None"] = relationship(
        "KnowledgeNode",
        remote_side="KnowledgeNode.id",
        back_populates="children",
    )
    children: Mapped[list["KnowledgeNode"]] = relationship(
        "KnowledgeNode",
        back_populates="parent",
    )


class KnowledgePrerequisite(Base):
    """知识点前置拓扑依赖边 (DAG)：学习 node_id 前需先掌握 prerequisite_node_id."""

    __tablename__ = "knowledge_prerequisites"

    node_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("knowledge_nodes.id", ondelete="CASCADE"),
        primary_key=True,
    )
    prerequisite_node_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("knowledge_nodes.id", ondelete="CASCADE"),
        primary_key=True,
    )


class KbDocument(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """RAG 知识库源文档."""

    __tablename__ = "kb_documents"

    title: Mapped[str] = mapped_column(String(255), nullable=False)
    subject: Mapped[str] = mapped_column(String(50), index=True, nullable=False)
    knowledge_node_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("knowledge_nodes.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    source_type: Mapped[str] = mapped_column(String(32), default="markdown", nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    raw_content: Mapped[str] = mapped_column(Text, nullable=False)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="indexed", nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)

    chunks: Mapped[list["KbChunk"]] = relationship(
        "KbChunk",
        back_populates="document",
        cascade="all, delete-orphan",
    )


class KbChunk(UUIDPrimaryKeyMixin, Base):
    """RAG 混合检索切片表：同时存储 pgvector 稠密向量与中英混合分词 TSVECTOR."""

    __tablename__ = "kb_chunks"

    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("kb_documents.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    knowledge_node_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("knowledge_nodes.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    subject: Mapped[str] = mapped_column(String(50), index=True, nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    heading_path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(settings.EMBEDDING_DIM), nullable=False)
    search_tsv: Mapped[Any] = mapped_column(TSVECTOR, nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    document: Mapped["KbDocument"] = relationship("KbDocument", back_populates="chunks")

    __table_args__ = (
        Index(
            "ix_kb_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index(
            "ix_kb_chunks_search_tsv_gin",
            "search_tsv",
            postgresql_using="gin",
        ),
    )
