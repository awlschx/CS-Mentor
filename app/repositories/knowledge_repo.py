import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge import KbChunk, KbDocument, KnowledgeNode, KnowledgePrerequisite
from app.schemas.knowledge import KnowledgeNodeTreeItem, RetrievedChunkItem

if TYPE_CHECKING:
    from app.services.rag.ingestion import MarkdownChunkDraft


class KnowledgeRepository:
    """知识树与混合检索 SQL 仓储层."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_node_by_code(self, code: str) -> KnowledgeNode | None:
        stmt = select(KnowledgeNode).where(KnowledgeNode.code == code.strip())
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_nodes_and_prereqs(
        self,
        subject: str | None = None,
    ) -> tuple[list[KnowledgeNode], dict[uuid.UUID, list[str]]]:
        stmt = select(KnowledgeNode).order_by(
            KnowledgeNode.subject,
            KnowledgeNode.difficulty,
            KnowledgeNode.code,
        )
        if subject:
            stmt = stmt.where(KnowledgeNode.subject == subject.strip())
        nodes = list((await self.session.execute(stmt)).scalars().all())
        if not nodes:
            return [], {}

        all_nodes_stmt = select(KnowledgeNode.id, KnowledgeNode.code)
        id_to_code = {
            row.id: row.code for row in (await self.session.execute(all_nodes_stmt)).all()
        }

        edge_stmt = select(KnowledgePrerequisite)
        edges = (await self.session.execute(edge_stmt)).scalars().all()
        prereq_map: dict[uuid.UUID, list[str]] = {}
        for edge in edges:
            prereq_code = id_to_code.get(edge.prerequisite_node_id)
            if prereq_code:
                prereq_map.setdefault(edge.node_id, []).append(prereq_code)

        return nodes, prereq_map

    async def build_knowledge_tree(
        self,
        subject: str | None = None,
    ) -> tuple[int, list[str], list[KnowledgeNodeTreeItem]]:
        nodes, prereq_map = await self.list_nodes_and_prereqs(subject=subject)
        items_by_id: dict[uuid.UUID, KnowledgeNodeTreeItem] = {}
        subjects_set: set[str] = set()

        for node in nodes:
            subjects_set.add(node.subject)
            items_by_id[node.id] = KnowledgeNodeTreeItem(
                id=node.id,
                code=node.code,
                subject=node.subject,
                name=node.name,
                parent_id=node.parent_id,
                difficulty=node.difficulty,
                importance_weight=node.importance_weight,
                description=node.description,
                key_concepts=node.key_concepts or [],
                prerequisites=sorted(prereq_map.get(node.id, [])),
                children=[],
            )

        roots: list[KnowledgeNodeTreeItem] = []
        for item in items_by_id.values():
            if item.parent_id and item.parent_id in items_by_id:
                items_by_id[item.parent_id].children.append(item)
            else:
                roots.append(item)

        return len(nodes), sorted(subjects_set), roots

    async def list_documents(self, subject: str | None = None) -> list[KbDocument]:
        stmt = select(KbDocument).order_by(KbDocument.created_at.desc())
        if subject:
            stmt = stmt.where(KbDocument.subject == subject.strip())
        return list((await self.session.execute(stmt)).scalars().all())

    async def save_document_with_chunks(
        self,
        title: str,
        subject: str,
        knowledge_node_id: uuid.UUID | None,
        source_type: str,
        content_hash: str,
        raw_content: str,
        metadata_json: dict[str, Any],
        drafts: list["MarkdownChunkDraft"],
        embeddings: list[list[float]],
    ) -> KbDocument:
        doc = KbDocument(
            title=title,
            subject=subject,
            knowledge_node_id=knowledge_node_id,
            source_type=source_type,
            content_hash=content_hash,
            raw_content=raw_content,
            chunk_count=len(drafts),
            status="indexed",
            metadata_json=metadata_json,
        )
        self.session.add(doc)
        await self.session.flush()

        for draft, emb in zip(drafts, embeddings, strict=True):
            chunk = KbChunk(
                document_id=doc.id,
                knowledge_node_id=knowledge_node_id,
                subject=subject,
                chunk_index=draft.chunk_index,
                heading_path=draft.heading_path,
                content=draft.content,
                char_count=len(draft.content),
                embedding=emb,
                search_tsv=func.to_tsvector("simple", draft.fts_tokens),
                metadata_json={},
            )
            self.session.add(chunk)

        await self.session.commit()
        await self.session.refresh(doc)
        return doc

    async def hybrid_search_rrf(
        self,
        query_embedding: list[float],
        tsquery_str: str,
        subject: str | None = None,
        knowledge_node_id: uuid.UUID | None = None,
        candidate_k: int = 20,
        rrf_k: int = 60,
        vector_weight: float = 1.0,
        fts_weight: float = 0.9,
    ) -> tuple[list[RetrievedChunkItem], int, int]:
        """双路索引召回 (pgvector HNSW + PostgreSQL GIN TSVECTOR) 与 RRF 融合排序."""
        # 1. 稠密向量余弦相似度召回
        distance_expr = KbChunk.embedding.cosine_distance(query_embedding)
        vec_stmt = select(
            KbChunk,
            KbDocument.title.label("doc_title"),
            (1.0 - distance_expr).label("vec_score"),
        ).join(KbDocument, KbDocument.id == KbChunk.document_id)
        if subject:
            vec_stmt = vec_stmt.where(KbChunk.subject == subject.strip())
        if knowledge_node_id:
            vec_stmt = vec_stmt.where(KbChunk.knowledge_node_id == knowledge_node_id)
        vec_stmt = vec_stmt.order_by(distance_expr.asc()).limit(candidate_k)
        vec_rows = (await self.session.execute(vec_stmt)).all()

        # 2. GIN 全文索引词法召回
        fts_rows = []
        if tsquery_str:
            tsq = func.to_tsquery("simple", tsquery_str)
            rank_expr = func.ts_rank_cd(KbChunk.search_tsv, tsq)
            fts_stmt = (
                select(
                    KbChunk,
                    KbDocument.title.label("doc_title"),
                    rank_expr.label("fts_score"),
                )
                .join(KbDocument, KbDocument.id == KbChunk.document_id)
                .where(KbChunk.search_tsv.op("@@")(tsq))
            )
            if subject:
                fts_stmt = fts_stmt.where(KbChunk.subject == subject.strip())
            if knowledge_node_id:
                fts_stmt = fts_stmt.where(KbChunk.knowledge_node_id == knowledge_node_id)
            fts_stmt = fts_stmt.order_by(rank_expr.desc()).limit(candidate_k)
            fts_rows = (await self.session.execute(fts_stmt)).all()

        # 3. Reciprocal Rank Fusion (RRF) 融合
        merged: dict[uuid.UUID, RetrievedChunkItem] = {}

        for rank_idx, row in enumerate(vec_rows, start=1):
            chunk: KbChunk = row[0]
            v_score = max(0.0, round(float(row.vec_score or 0.0), 4))
            rrf_contrib = vector_weight / (rrf_k + rank_idx)
            merged[chunk.id] = RetrievedChunkItem(
                chunk_id=chunk.id,
                document_id=chunk.document_id,
                document_title=row.doc_title,
                subject=chunk.subject,
                heading_path=chunk.heading_path,
                content=chunk.content,
                vector_score=v_score,
                fts_score=0.0,
                rrf_score=round(rrf_contrib, 6),
                rerank_score=round(rrf_contrib, 6),
                recall_sources=["vector"],
            )

        for rank_idx, row in enumerate(fts_rows, start=1):
            chunk = row[0]
            f_score = round(float(row.fts_score or 0.0), 4)
            rrf_contrib = fts_weight / (rrf_k + rank_idx)
            if chunk.id in merged:
                existing = merged[chunk.id]
                existing.fts_score = f_score
                existing.rrf_score = round(existing.rrf_score + rrf_contrib, 6)
                existing.rerank_score = existing.rrf_score
                if "fts" not in existing.recall_sources:
                    existing.recall_sources.append("fts")
            else:
                merged[chunk.id] = RetrievedChunkItem(
                    chunk_id=chunk.id,
                    document_id=chunk.document_id,
                    document_title=row.doc_title,
                    subject=chunk.subject,
                    heading_path=chunk.heading_path,
                    content=chunk.content,
                    vector_score=0.0,
                    fts_score=f_score,
                    rrf_score=round(rrf_contrib, 6),
                    rerank_score=round(rrf_contrib, 6),
                    recall_sources=["fts"],
                )

        fused = sorted(merged.values(), key=lambda x: x.rrf_score, reverse=True)
        return fused, len(vec_rows), len(fts_rows)
