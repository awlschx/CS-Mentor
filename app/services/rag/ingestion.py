import hashlib
import re
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.llm import embedding_service
from app.models.knowledge import KbDocument
from app.repositories.knowledge_repo import KnowledgeRepository
from app.schemas.knowledge import DocumentIngestRequest, DocumentIngestResponse, DocumentRead
from app.services.rag.tokenizer import tokenize_for_fts

_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")


@dataclass
class MarkdownChunkDraft:
    chunk_index: int
    heading_path: str
    content: str
    fts_tokens: str


def split_markdown_with_headings(
    markdown_text: str,
    doc_title: str,
    max_chars: int = 680,
    overlap_chars: int = 90,
) -> list[MarkdownChunkDraft]:
    """层级感知 Markdown 切片器：忽略代码块内的 # 注释，维护标题面包屑路径并按自然段切分."""
    lines = markdown_text.replace("\r\n", "\n").split("\n")
    heading_stack: list[tuple[int, str]] = []
    sections: list[tuple[str, str]] = []
    current_lines: list[str] = []
    in_code_fence = False

    def current_heading_path() -> str:
        titles = [h[1] for h in heading_stack]
        if not titles:
            return doc_title
        if titles[0] == doc_title:
            return " > ".join(titles)
        return " > ".join([doc_title, *titles])

    def flush_section() -> None:
        body = "\n".join(current_lines).strip()
        if body:
            sections.append((current_heading_path(), body))
        current_lines.clear()

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_code_fence = not in_code_fence
            current_lines.append(line)
            continue

        if not in_code_fence:
            m = _HEADING_RE.match(line)
            if m:
                flush_section()
                level = len(m.group(1))
                heading_text = m.group(2).strip()
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, heading_text))
                continue

        current_lines.append(line)

    flush_section()

    drafts: list[MarkdownChunkDraft] = []
    chunk_idx = 0

    for h_path, body in sections:
        paragraphs = [p.strip() for p in re.split(r"\n{2,}", body) if p.strip()]
        buffer = ""

        for para in paragraphs:
            candidate = f"{buffer}\n\n{para}".strip() if buffer else para
            if len(candidate) <= max_chars:
                buffer = candidate
                continue

            if buffer:
                drafts.append(
                    MarkdownChunkDraft(
                        chunk_index=chunk_idx,
                        heading_path=h_path,
                        content=buffer,
                        fts_tokens=tokenize_for_fts(f"{h_path} {buffer}"),
                    )
                )
                chunk_idx += 1
                tail = buffer[-overlap_chars:] if overlap_chars > 0 else ""
                buffer = f"{tail}\n\n{para}".strip() if tail else para
            else:
                # 单个超长段落或超长代码块按窗口切分
                for start in range(0, len(para), max_chars - overlap_chars):
                    piece = para[start : start + max_chars].strip()
                    if piece:
                        drafts.append(
                            MarkdownChunkDraft(
                                chunk_index=chunk_idx,
                                heading_path=h_path,
                                content=piece,
                                fts_tokens=tokenize_for_fts(f"{h_path} {piece}"),
                            )
                        )
                        chunk_idx += 1
                buffer = ""

        if buffer:
            drafts.append(
                MarkdownChunkDraft(
                    chunk_index=chunk_idx,
                    heading_path=h_path,
                    content=buffer,
                    fts_tokens=tokenize_for_fts(f"{h_path} {buffer}"),
                )
            )
            chunk_idx += 1

    return drafts


class IngestionService:
    """RAG 文档导入、去重、层级切片与向量入库服务."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = KnowledgeRepository(session)

    async def ingest_document(self, payload: DocumentIngestRequest) -> DocumentIngestResponse:
        normalized = payload.content.strip()
        content_hash = hashlib.sha256(
            f"{payload.subject}:{payload.title}:{normalized}".encode()
        ).hexdigest()

        existing_stmt = select(KbDocument).where(KbDocument.content_hash == content_hash)
        existing = (await self.session.execute(existing_stmt)).scalar_one_or_none()
        if existing is not None and not payload.force_reindex:
            return DocumentIngestResponse(
                document=DocumentRead.model_validate(existing),
                deduplicated=True,
                embedding_mode=embedding_service.provider_mode,
            )

        if existing is not None and payload.force_reindex:
            await self.session.execute(delete(KbDocument).where(KbDocument.id == existing.id))
            await self.session.flush()

        node_id = None
        if payload.knowledge_node_code:
            node = await self.repo.get_node_by_code(payload.knowledge_node_code)
            if node is not None:
                node_id = node.id

        drafts = split_markdown_with_headings(normalized, doc_title=payload.title)
        texts_to_embed = [f"[{d.heading_path}]\n{d.content}" for d in drafts]
        embeddings = await embedding_service.embed_texts(texts_to_embed)

        doc = await self.repo.save_document_with_chunks(
            title=payload.title,
            subject=payload.subject,
            knowledge_node_id=node_id,
            source_type=payload.source_type,
            content_hash=content_hash,
            raw_content=normalized,
            metadata_json=payload.metadata_json,
            drafts=drafts,
            embeddings=embeddings,
        )
        return DocumentIngestResponse(
            document=DocumentRead.model_validate(doc),
            deduplicated=False,
            embedding_mode=embedding_service.provider_mode,
        )
