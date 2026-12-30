import argparse
import asyncio
import json
import uuid
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

from app.core.config import settings
from app.core.llm import embedding_service
from app.schemas.knowledge import RetrievedChunkItem
from app.services.rag.ingestion import split_markdown_with_headings
from app.services.rag.reranker import rerank_candidates
from app.services.rag.rewriter import rewrite_query
from app.services.rag.tokenizer import extract_index_tokens
from app.services.seed_service import SEED_DOCS_DIR, _parse_frontmatter

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RAG_DATASET_PATH = PROJECT_ROOT / "evals" / "datasets" / "rag_golden.json"


@dataclass(slots=True)
class CorpusChunk:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    subject: str
    heading_path: str
    content: str
    embedding: list[float]
    tokens: set[str]


@dataclass(slots=True)
class RagStrategySummary:
    strategy: str
    answerable_cases: int
    hit_at_1: float
    hit_at_3: float
    mrr_at_3: float
    ood_cases: int
    ood_rejection_accuracy: float


def score_retrieval_case(
    retrieved_headings: list[str],
    expected_heading_substr: str,
    *,
    k: int = 3,
) -> tuple[float, float]:
    """计算单条可回答问题的 (Hit@K, Reciprocal Rank)。"""
    target = expected_heading_substr.strip().lower()
    if not target:
        return 0.0, 0.0
    for rank, heading in enumerate(retrieved_headings[:k], start=1):
        if target in heading.lower():
            return 1.0, round(1.0 / rank, 4)
    return 0.0, 0.0


async def load_seed_corpus_chunks(max_chars: int = 500) -> list[CorpusChunk]:
    """加载 data/docs/ 下的真实种子 Markdown 文档，按生产同一切分器切块并计算向量与词元索引。"""
    md_files = sorted(SEED_DOCS_DIR.glob("*.md"))
    draft_records: list[tuple[uuid.UUID, str, str, str, str]] = []

    for md_file in md_files:
        raw_md = md_file.read_text(encoding="utf-8")
        meta, body = _parse_frontmatter(raw_md, fallback_title=md_file.stem)
        doc_id = uuid.uuid5(uuid.NAMESPACE_URL, md_file.name)
        title = meta["title"]
        subject = meta["subject"]
        chunks = split_markdown_with_headings(body, doc_title=title, max_chars=max_chars)
        for draft in chunks:
            draft_records.append((doc_id, title, subject, draft.heading_path, draft.content))

    texts_for_emb = [f"{heading}\n{content}" for _, _, _, heading, content in draft_records]
    embeddings = await embedding_service.embed_texts(texts_for_emb)

    corpus: list[CorpusChunk] = []
    for idx, ((doc_id, title, subject, heading, content), emb) in enumerate(
        zip(draft_records, embeddings, strict=True)
    ):
        corpus.append(
            CorpusChunk(
                chunk_id=uuid.uuid5(doc_id, f"chunk_{idx}"),
                document_id=doc_id,
                document_title=title,
                subject=subject,
                heading_path=heading,
                content=content,
                embedding=emb,
                tokens=set(extract_index_tokens(f"{heading} {content}")),
            )
        )
    return corpus


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def _lexical_score(query_tokens: list[str], chunk_tokens: set[str]) -> float:
    if not query_tokens:
        return 0.0
    unique_q = set(query_tokens)
    hits = sum(1 for tok in unique_q if tok in chunk_tokens)
    if hits == 0:
        return 0.0
    # 模拟 PostgreSQL ts_rank_cd：兼顾命中词覆盖率与命中绝对词数
    return round((hits / len(unique_q)) * 0.7 + min(1.0, hits / 6.0) * 0.3, 6)


async def run_strategy_on_query(
    query: str,
    corpus: list[CorpusChunk],
    *,
    strategy: str,
    top_k: int = 3,
    rrf_k: int = 60,
) -> tuple[list[RetrievedChunkItem], bool]:
    """在统一切片库上运行指定检索策略，返回 (Top-K 切片, evidence_sufficient)。"""
    if strategy == "vector_only":
        q_vec = await embedding_service.embed_query(query)
        scored = sorted(
            ((c, _cosine(q_vec, c.embedding)) for c in corpus),
            key=lambda pair: pair[1],
            reverse=True,
        )[:top_k]
        items = [
            RetrievedChunkItem(
                chunk_id=c.chunk_id,
                document_id=c.document_id,
                document_title=c.document_title,
                subject=c.subject,
                heading_path=c.heading_path,
                content=c.content,
                vector_score=round(v_sc, 4),
                fts_score=0.0,
                rrf_score=0.0,
                rerank_score=round(v_sc, 4),
                recall_sources=["vector"],
            )
            for c, v_sc in scored
        ]
        evidence_ok = bool(items and items[0].vector_score >= 0.30)
        return items, evidence_ok

    if strategy == "fts_only":
        q_tokens = extract_index_tokens(query)
        scored_fts = [(c, _lexical_score(q_tokens, c.tokens)) for c in corpus]
        scored_fts = [(c, sc) for c, sc in scored_fts if sc > 0.0]
        scored_fts.sort(key=lambda pair: pair[1], reverse=True)
        items = [
            RetrievedChunkItem(
                chunk_id=c.chunk_id,
                document_id=c.document_id,
                document_title=c.document_title,
                subject=c.subject,
                heading_path=c.heading_path,
                content=c.content,
                vector_score=0.0,
                fts_score=round(f_sc, 4),
                rrf_score=0.0,
                rerank_score=round(f_sc, 4),
                recall_sources=["fts"],
            )
            for c, f_sc in scored_fts[:top_k]
        ]
        evidence_ok = bool(items and items[0].fts_score > 0.08)
        return items, evidence_ok

    if strategy == "agentic_hybrid_rerank":
        rw = await rewrite_query(query, enabled=True)
        q_vec = await embedding_service.embed_query(rw.rewritten_query)
        q_tokens = extract_index_tokens(f"{rw.rewritten_query} {' '.join(rw.keywords)}")

        vec_ranked = sorted(
            ((c, _cosine(q_vec, c.embedding)) for c in corpus),
            key=lambda pair: pair[1],
            reverse=True,
        )
        fts_ranked = sorted(
            ((c, sc) for c in corpus if (sc := _lexical_score(q_tokens, c.tokens)) > 0.0),
            key=lambda pair: pair[1],
            reverse=True,
        )

        vec_rank_map = {c.chunk_id: (rank, sc) for rank, (c, sc) in enumerate(vec_ranked, start=1)}
        fts_rank_map = {c.chunk_id: (rank, sc) for rank, (c, sc) in enumerate(fts_ranked, start=1)}

        candidates: list[RetrievedChunkItem] = []
        for c in corpus:
            v_rank, v_sc = vec_rank_map[c.chunk_id]
            f_info = fts_rank_map.get(c.chunk_id)
            rrf = 1.0 / (rrf_k + v_rank)
            sources = ["vector"]
            f_sc = 0.0
            if f_info is not None:
                f_rank, f_sc = f_info
                rrf += 1.0 / (rrf_k + f_rank)
                sources.append("fts")
            candidates.append(
                RetrievedChunkItem(
                    chunk_id=c.chunk_id,
                    document_id=c.document_id,
                    document_title=c.document_title,
                    subject=c.subject,
                    heading_path=c.heading_path,
                    content=c.content,
                    vector_score=round(v_sc, 4),
                    fts_score=round(f_sc, 4),
                    rrf_score=round(rrf, 6),
                    rerank_score=0.0,
                    recall_sources=sources,
                )
            )
        candidates.sort(key=lambda item: item.rrf_score, reverse=True)
        reranked, _ = await rerank_candidates(
            query=query,
            keywords=rw.keywords,
            candidates=candidates[:16],
            top_k=top_k,
            enabled=True,
        )
        evidence_ok = bool(
            reranked and (reranked[0].rerank_score >= 0.25 or reranked[0].vector_score >= 0.30)
        )
        return reranked, evidence_ok

    raise ValueError(f"未知检索评测策略：{strategy}")


async def evaluate_rag_strategies(
    dataset_path: Path = RAG_DATASET_PATH,
    *,
    top_k: int = 3,
    offline: bool = False,
) -> list[RagStrategySummary]:
    """在黄金测试集上对比单路向量、单路词法与 Agentic 混合检索+重排三套方案。"""
    cases = json.loads(dataset_path.read_text(encoding="utf-8"))

    with ExitStack() as stack:
        if offline:
            stack.enter_context(patch.object(settings, "LLM_API_KEY", ""))
            stack.enter_context(patch.object(settings, "EMBEDDING_API_KEY", ""))
            stack.enter_context(patch.object(settings, "RERANK_API_KEY", ""))

        corpus = await load_seed_corpus_chunks()

        summaries: list[RagStrategySummary] = []
        for strategy in ("vector_only", "fts_only", "agentic_hybrid_rerank"):
            hit1_sum = 0.0
            hitk_sum = 0.0
            rr_sum = 0.0
            ans_cnt = 0
            ood_cnt = 0
            ood_rejected = 0

            for case in cases:
                items, evidence_ok = await run_strategy_on_query(
                    case["query"],
                    corpus,
                    strategy=strategy,
                    top_k=top_k,
                )
                headings = [item.heading_path for item in items]
                if case["answerable"]:
                    ans_cnt += 1
                    h1, _ = score_retrieval_case(headings, case["expected_heading_substr"], k=1)
                    hk, rr = score_retrieval_case(
                        headings, case["expected_heading_substr"], k=top_k
                    )
                    hit1_sum += h1
                    hitk_sum += hk
                    rr_sum += rr
                else:
                    ood_cnt += 1
                    if not evidence_ok:
                        ood_rejected += 1

            summaries.append(
                RagStrategySummary(
                    strategy=strategy,
                    answerable_cases=ans_cnt,
                    hit_at_1=round(hit1_sum / max(1, ans_cnt), 4),
                    hit_at_3=round(hitk_sum / max(1, ans_cnt), 4),
                    mrr_at_3=round(rr_sum / max(1, ans_cnt), 4),
                    ood_cases=ood_cnt,
                    ood_rejection_accuracy=round(ood_rejected / max(1, ood_cnt), 4),
                )
            )
        return summaries


def format_rag_benchmark_markdown(summaries: list[RagStrategySummary]) -> str:
    lines = [
        "| 检索策略 | Hit@1 | Hit@3 | MRR@3 | 超纲无证据拒答率 |",
        "|---|---:|---:|---:|---:|",
    ]
    for s in summaries:
        lines.append(
            f"| `{s.strategy}` | {s.hit_at_1:.1%} | {s.hit_at_3:.1%} | "
            f"{s.mrr_at_3:.4f} | {s.ood_rejection_accuracy:.1%} |"
        )
    return "\n".join(lines)


async def _main() -> None:
    parser = argparse.ArgumentParser(description="CS-Mentor RAG 混合检索与重排对比评测")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="强制使用本地确定性向量与规则改写/重排（不消耗云端 API Token）",
    )
    args = parser.parse_args()
    results = await evaluate_rag_strategies(offline=args.offline)
    print("\n=== CS-Mentor RAG 检索策略对比评测报告 ===")
    print(format_rag_benchmark_markdown(results))


if __name__ == "__main__":
    asyncio.run(_main())
