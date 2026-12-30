import httpx

from app.core.config import settings
from app.schemas.knowledge import RetrievedChunkItem
from app.services.rag.tokenizer import extract_index_tokens

_THEORETICAL_MAX_RRF = 2.0 / 61.0


def _lexical_fusion_rerank(
    query: str,
    keywords: list[str],
    candidates: list[RetrievedChunkItem],
    top_k: int,
) -> tuple[list[RetrievedChunkItem], str]:
    """当未启用或未配置云端 Reranker 时，结合绝对 RRF 分、向量余弦分与关键词覆盖率重排."""
    if not candidates:
        return [], "lexical_rrf_fusion"

    q_tokens = set(extract_index_tokens(f"{query} {' '.join(keywords)}"))

    for item in candidates:
        abs_rrf = min(1.0, item.rrf_score / _THEORETICAL_MAX_RRF)
        vec_sim = max(0.0, item.vector_score)
        heading_lower = item.heading_path.lower()
        content_lower = item.content.lower()

        kw_hits = 0
        heading_hits = 0
        for tok in q_tokens:
            if tok in content_lower or tok in heading_lower:
                kw_hits += 1
            if tok in heading_lower:
                heading_hits += 1

        coverage = (kw_hits / max(len(q_tokens), 1)) if q_tokens else 0.0
        heading_bonus = min(0.14, heading_hits * 0.035)
        dual_bonus = 0.06 if len(item.recall_sources) >= 2 else 0.0

        score = 0.15 * abs_rrf + 0.35 * vec_sim + 0.38 * coverage + heading_bonus + dual_bonus
        # 向量相似度与词元覆盖率同时偏低时（超纲无关提问仅偶然撞上个别通用词），抑制虚高底数
        if vec_sim < 0.18 and coverage < 0.22:
            score *= 0.5
        item.rerank_score = round(min(1.0, score), 4)

    ranked = sorted(candidates, key=lambda c: c.rerank_score, reverse=True)
    return ranked[:top_k], "lexical_rrf_fusion"


async def rerank_candidates(
    query: str,
    keywords: list[str],
    candidates: list[RetrievedChunkItem],
    top_k: int = 4,
    enabled: bool = True,
) -> tuple[list[RetrievedChunkItem], str]:
    """对混合召回候选集执行 Cross-Encoder 重排（支持硅基流动 / Jina / Cohere 兼容 /rerank 接口）."""
    if not candidates:
        return [], "empty"
    if not enabled:
        return candidates[:top_k], "disabled"
    if not settings.has_rerank_key:
        return _lexical_fusion_rerank(query, keywords, candidates, top_k=top_k)

    url = f"{settings.RERANK_BASE_URL.rstrip('/')}/rerank"
    headers = {
        "Authorization": f"Bearer {settings.effective_rerank_api_key}",
        "Content-Type": "application/json",
    }
    docs = [f"[{c.heading_path}]\n{c.content}" for c in candidates]
    payload = {
        "model": settings.RERANK_MODEL,
        "query": query,
        "documents": docs,
        "top_n": min(top_k, len(candidates)),
    }

    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            results = data.get("results") or []
            reranked: list[RetrievedChunkItem] = []
            for entry in results:
                idx = int(entry["index"])
                rel_score = float(entry.get("relevance_score", 0.0))
                item = candidates[idx]
                item.rerank_score = round(rel_score, 4)
                reranked.append(item)
            if reranked:
                return reranked[:top_k], "cloud_reranker"
    except Exception:
        pass

    return _lexical_fusion_rerank(query, keywords, candidates, top_k=top_k)
