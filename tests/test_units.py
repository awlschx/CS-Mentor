import uuid
from datetime import timedelta
from unittest.mock import patch

import pytest

from app.core.config import settings
from app.core.llm import build_deterministic_embedding
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.schemas.knowledge import RetrievedChunkItem
from app.services.rag.ingestion import split_markdown_with_headings
from app.services.rag.reranker import rerank_candidates
from app.services.rag.rewriter import _rule_based_rewrite
from app.services.rag.tokenizer import build_or_tsquery, extract_index_tokens, tokenize_for_fts


def test_password_hash_and_jwt_lifecycle() -> None:
    hashed = hash_password("cs_mentor_pass_2026")
    assert hashed != "cs_mentor_pass_2026"
    assert verify_password("cs_mentor_pass_2026", hashed) is True
    assert verify_password("wrong_password", hashed) is False

    uid = str(uuid.uuid4())
    token = create_access_token(uid, expires_delta=timedelta(minutes=30))
    assert decode_access_token(token) == uid

    expired_token = create_access_token(uid, expires_delta=timedelta(seconds=-10))
    with pytest.raises(ValueError):
        decode_access_token(expired_token)


def test_cjk_and_tech_mixed_tokenizer() -> None:
    tokens = extract_index_tokens("请详细讲讲 MySQL InnoDB 的 B+Tree 与 MVCC 快照读原理")
    assert "mysql" in tokens
    assert "innodb" in tokens
    assert "b+tree" in tokens
    assert "mvcc" in tokens
    assert "快照" in tokens
    assert "原理" in tokens
    # 口语停用词已被过滤
    assert "请问" not in tokens

    fts_str = tokenize_for_fts("Linux epoll 红黑树与就绪链表")
    assert "epoll" in fts_str
    assert "红黑" in fts_str

    tsq = build_or_tsquery("C++ B+Tree 幻读怎么解决?", ["Next-Key"])
    assert "'c++'" in tsq
    assert "'b+tree'" in tsq
    assert " | " in tsq


def test_heading_aware_markdown_chunking_ignores_code_comments() -> None:
    md = """# MySQL 事务原理

## MVCC 实现机制

InnoDB 通过 ReadView 与 Undo Log 版本链实现快照读。

```python
# 这行是 Python 注释，绝不能当成 Markdown 一级标题切分！
def check_visibility(trx_id):
    return True
```

### ReadView 可见性规则

如果 trx_id 小于 min_trx_id，说明事务已提交。
"""
    chunks = split_markdown_with_headings(md, doc_title="MySQL 核心笔记", max_chars=500)
    assert len(chunks) == 2
    assert chunks[0].heading_path == "MySQL 核心笔记 > MySQL 事务原理 > MVCC 实现机制"
    assert "# 这行是 Python 注释" in chunks[0].content
    assert (
        chunks[1].heading_path
        == "MySQL 核心笔记 > MySQL 事务原理 > MVCC 实现机制 > ReadView 可见性规则"
    )


def test_deterministic_embedding_semantic_similarity() -> None:
    v_mvcc_1 = build_deterministic_embedding("MySQL InnoDB MVCC ReadView 快照读幻读", dim=1024)
    v_mvcc_2 = build_deterministic_embedding("InnoDB 可重复读 MVCC ReadView 解决幻读", dim=1024)
    v_tcp = build_deterministic_embedding("TCP 三次握手与四次挥手 TIME_WAIT 2MSL", dim=1024)

    sim_related = sum(a * b for a, b in zip(v_mvcc_1, v_mvcc_2, strict=True))
    sim_unrelated = sum(a * b for a, b in zip(v_mvcc_1, v_tcp, strict=True))
    assert sim_related > 0.45
    assert sim_related > sim_unrelated + 0.30


@pytest.mark.asyncio
async def test_rule_rewrite_and_reranker() -> None:
    rw = _rule_based_rewrite("为什么 InnoDB 还是会出现幻读？")
    assert "MVCC" in rw.keywords
    assert "Next-Key Lock" in rw.keywords

    doc_id = uuid.uuid4()
    c_irrelevant = RetrievedChunkItem(
        chunk_id=uuid.uuid4(),
        document_id=doc_id,
        document_title="TCP 协议",
        subject="network",
        heading_path="TCP > 四次挥手",
        content="TIME_WAIT 需要等待 2MSL。",
        vector_score=0.25,
        fts_score=0.01,
        rrf_score=0.016,
        recall_sources=["vector"],
    )
    c_relevant = RetrievedChunkItem(
        chunk_id=uuid.uuid4(),
        document_id=doc_id,
        document_title="MySQL InnoDB",
        subject="database",
        heading_path="MySQL > MVCC 与幻读",
        content="当前读依靠 Next-Key Lock 临键锁，快照读依靠 MVCC ReadView 解决幻读。",
        vector_score=0.62,
        fts_score=0.35,
        rrf_score=0.031,
        recall_sources=["vector", "fts"],
    )

    with (
        patch.object(settings, "RERANK_API_KEY", ""),
        patch.object(settings, "EMBEDDING_API_KEY", ""),
        patch.object(settings, "LLM_API_KEY", ""),
    ):
        ranked, mode = await rerank_candidates(
            query="InnoDB 幻读怎么解决",
            keywords=rw.keywords,
            candidates=[c_irrelevant, c_relevant],
            top_k=2,
            enabled=True,
        )
    assert mode == "lexical_rrf_fusion"
    assert ranked[0].chunk_id == c_relevant.chunk_id
    assert ranked[0].rerank_score > ranked[1].rerank_score
