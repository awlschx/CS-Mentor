import json
import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.llm import embedding_service
from app.models.knowledge import KnowledgeNode, KnowledgePrerequisite
from app.schemas.knowledge import DocumentIngestRequest, SeedSummaryResponse
from app.services.rag.ingestion import IngestionService

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SEED_TREE_PATH = PROJECT_ROOT / "data" / "seed" / "cs_knowledge_tree.json"
SEED_DOCS_DIR = PROJECT_ROOT / "data" / "docs"

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


def _parse_frontmatter(raw_md: str, fallback_title: str) -> tuple[dict[str, str], str]:
    normalized = raw_md.replace("\r\n", "\n")
    m = _FRONTMATTER_RE.match(normalized)
    if not m:
        return {"title": fallback_title, "subject": "llm_agent"}, normalized

    meta: dict[str, str] = {}
    for line in m.group(1).split("\n"):
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    body = normalized[m.end() :].strip()
    meta.setdefault("title", fallback_title)
    meta.setdefault("subject", "llm_agent")
    return meta, body


class SeedService:
    """一键幂等导入 CS 核心知识树拓扑与示例高质量 Markdown 知识库."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def seed_all(self, force_reindex: bool = False) -> SeedSummaryResponse:
        tree_data = json.loads(SEED_TREE_PATH.read_text(encoding="utf-8"))
        node_defs: list[dict] = tree_data["nodes"]

        existing_nodes = {
            n.code: n for n in (await self.session.execute(select(KnowledgeNode))).scalars().all()
        }

        nodes_created = 0
        # 第一遍：创建或更新所有节点主体
        for item in node_defs:
            code = item["code"]
            if code in existing_nodes:
                node = existing_nodes[code]
                node.name = item["name"]
                node.subject = item["subject"]
                node.difficulty = item.get("difficulty", 3)
                node.importance_weight = item.get("importance_weight", 1.0)
                node.description = item.get("description")
                node.key_concepts = item.get("key_concepts", [])
            else:
                node = KnowledgeNode(
                    code=code,
                    subject=item["subject"],
                    name=item["name"],
                    difficulty=item.get("difficulty", 3),
                    importance_weight=item.get("importance_weight", 1.0),
                    description=item.get("description"),
                    key_concepts=item.get("key_concepts", []),
                )
                self.session.add(node)
                existing_nodes[code] = node
                nodes_created += 1

        await self.session.flush()

        # 第二遍：关联父子节点与前置依赖 DAG 边
        existing_edges = {
            (e.node_id, e.prerequisite_node_id)
            for e in (await self.session.execute(select(KnowledgePrerequisite))).scalars().all()
        }
        edges_created = 0

        for item in node_defs:
            node = existing_nodes[item["code"]]
            parent_code = item.get("parent_code")
            if parent_code and parent_code in existing_nodes:
                node.parent_id = existing_nodes[parent_code].id

            for prereq_code in item.get("prerequisites", []):
                prereq_node = existing_nodes.get(prereq_code)
                if prereq_node is None:
                    continue
                pair = (node.id, prereq_node.id)
                if pair not in existing_edges:
                    self.session.add(
                        KnowledgePrerequisite(
                            node_id=node.id,
                            prerequisite_node_id=prereq_node.id,
                        )
                    )
                    existing_edges.add(pair)
                    edges_created += 1

        await self.session.commit()

        # 第三遍：切片并向量化入库 data/docs/*.md
        ingestion = IngestionService(self.session)
        docs_ingested = 0
        total_chunks = 0

        for md_file in sorted(SEED_DOCS_DIR.glob("*.md")):
            raw_text = md_file.read_text(encoding="utf-8")
            meta, body = _parse_frontmatter(raw_text, fallback_title=md_file.stem)
            res = await ingestion.ingest_document(
                DocumentIngestRequest(
                    title=meta["title"],
                    subject=meta["subject"],
                    knowledge_node_code=meta.get("knowledge_node_code"),
                    source_type="curated_markdown",
                    content=body,
                    metadata_json={"seed_file": md_file.name},
                    force_reindex=force_reindex,
                )
            )
            if not res.deduplicated:
                docs_ingested += 1
            total_chunks += res.document.chunk_count

        return SeedSummaryResponse(
            nodes_created=nodes_created,
            edges_created=edges_created,
            documents_ingested=docs_ingested,
            total_chunks=total_chunks,
            embedding_mode=embedding_service.provider_mode,
        )
