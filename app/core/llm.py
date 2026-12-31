import hashlib
import logging
import math
import re
from collections.abc import AsyncIterator

import httpx
from langchain_core.messages import BaseMessage
from langchain_openai import ChatOpenAI

from app.core.config import settings
from app.core.observability import build_llm_callbacks

logger = logging.getLogger("cs_mentor.llm")

_TOKEN_PATTERN = re.compile(r"[a-zA-Z0-9_+#.-]+|[\u4e00-\u9fff]")


def get_chat_model(
    temperature: float | None = None,
    streaming: bool = True,
    timeout: float = 45.0,
    max_retries: int = 2,
) -> ChatOpenAI:
    """构建兼容 OpenAI 协议的 ChatModel（含显式超时、指数退避重试与可观测性回调）."""
    if not settings.has_llm_key:
        raise RuntimeError("未配置 LLM_API_KEY，请在 .env 中填入有效的大模型 API Key。")
    return ChatOpenAI(
        api_key=settings.LLM_API_KEY,
        base_url=settings.LLM_BASE_URL,
        model=settings.LLM_MODEL,
        temperature=settings.LLM_TEMPERATURE if temperature is None else temperature,
        streaming=streaming,
        timeout=timeout,
        max_retries=max_retries,
        callbacks=build_llm_callbacks(),
    )


def build_deterministic_embedding(text: str, dim: int = 1024) -> list[float]:
    """当未配置云端 Embedding Key 时的本地确定性特征哈希向量 (L2 归一化).

    用于离线开发自检与自动化测试：基于英文词元及中文单字/二元语法特征映射，
    保证包含相同技术术语的文本在 pgvector 中具有显著更高的余弦相似度。
    """
    vec = [0.0] * dim
    cleaned = text.lower().strip()
    if not cleaned:
        vec[0] = 1.0
        return vec

    raw_tokens = _TOKEN_PATTERN.findall(cleaned)
    features: list[tuple[str, float]] = []
    cjk_buffer: list[str] = []

    for tok in raw_tokens:
        if "\u4e00" <= tok <= "\u9fff":
            features.append((tok, 0.6))
            cjk_buffer.append(tok)
        else:
            features.append((f"en:{tok}", 1.8))
            if len(cjk_buffer) >= 2:
                for i in range(len(cjk_buffer) - 1):
                    features.append((f"bg:{cjk_buffer[i]}{cjk_buffer[i + 1]}", 1.5))
            cjk_buffer.clear()

    if len(cjk_buffer) >= 2:
        for i in range(len(cjk_buffer) - 1):
            features.append((f"bg:{cjk_buffer[i]}{cjk_buffer[i + 1]}", 1.5))

    for feat, weight in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        h_val = int.from_bytes(digest, "little")
        idx = h_val % dim
        sign = 1.0 if ((h_val >> 63) & 1) == 0 else -1.0
        vec[idx] += sign * weight

    norm = math.sqrt(sum(v * v for v in vec))
    if norm < 1e-9:
        vec[0] = 1.0
        return vec
    return [round(v / norm, 6) for v in vec]


class EmbeddingService:
    """统一向量化客户端：优先调用兼容 OpenAI 的 /embeddings 接口，无 Key 时优雅降级本地特征向量."""

    def __init__(self) -> None:
        self.dim = settings.EMBEDDING_DIM

    @property
    def provider_mode(self) -> str:
        return "cloud_api" if settings.has_embedding_key else "local_hash_fallback"

    async def embed_texts(self, texts: list[str], batch_size: int = 16) -> list[list[float]]:
        if not texts:
            return []
        if not settings.has_embedding_key:
            return [build_deterministic_embedding(t, self.dim) for t in texts]

        url = f"{settings.EMBEDDING_BASE_URL.rstrip('/')}/embeddings"
        headers = {
            "Authorization": f"Bearer {settings.effective_embedding_api_key}",
            "Content-Type": "application/json",
        }
        all_embeddings: list[list[float]] = []

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                for start in range(0, len(texts), batch_size):
                    batch = [t if t.strip() else " " for t in texts[start : start + batch_size]]
                    payload: dict[str, object] = {
                        "model": settings.EMBEDDING_MODEL,
                        "input": batch,
                    }
                    # 阿里百炼 text-embedding-v3 / OpenAI text-embedding-3 支持指定 dimensions
                    if "text-embedding-" in settings.EMBEDDING_MODEL:
                        payload["dimensions"] = self.dim

                    resp = await client.post(url, headers=headers, json=payload)
                    resp.raise_for_status()
                    body = resp.json()
                    items = sorted(body["data"], key=lambda item: item["index"])
                    for item in items:
                        emb = item["embedding"]
                        if len(emb) != self.dim:
                            raise ValueError(
                                f"Embedding 维度不匹配: 模型返回 {len(emb)} 维，但 EMBEDDING_DIM 配置为 {self.dim}"
                            )
                        all_embeddings.append(emb)
            return all_embeddings
        except Exception as exc:
            logger.warning("云端 Embedding 调用失败，已自动降级为本地确定性特征向量: %s", exc)
            return [build_deterministic_embedding(t, self.dim) for t in texts]

    async def embed_query(self, query: str) -> list[float]:
        vectors = await self.embed_texts([query])
        return vectors[0]


async def stream_chat_or_fallback(
    messages: list[BaseMessage],
    fallback_context: str,
    question: str,
) -> AsyncIterator[str]:
    """流式调用大模型；未配置 Key 或云端异常时，平滑降级输出已召回的知识库证据摘要."""
    if settings.has_llm_key:
        try:
            llm = get_chat_model(streaming=True)
            async for chunk in llm.astream(messages):
                if chunk.content:
                    yield str(chunk.content)
            return
        except Exception as exc:
            logger.warning("Tutor 云端流式生成异常，自动降级输出检索证据摘要: %s", exc)

    reason_title = (
        "云端大模型服务暂时不可用，已自动切换至知识库证据降级模式"
        if settings.has_llm_key
        else "离线检索预览模式 — 尚未配置 `LLM_API_KEY`"
    )
    preview = (
        f"【{reason_title}】\n\n"
        f"已成功为你针对问题 **「{question}」** 完成 **Agentic RAG 混合检索与重排**！\n"
        f"在 `.env` 中配置有效的 `LLM_API_KEY` 后，此处将由大模型流式生成深度个性化讲解。\n\n"
        f"---\n### 当前召回的核心知识库证据摘要：\n{fallback_context}"
    )
    # 模拟 SSE 逐段流式推送，便于在 /playground 验证打字机效果
    step = 18
    for idx in range(0, len(preview), step):
        yield preview[idx : idx + step]


embedding_service = EmbeddingService()
