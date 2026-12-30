import json
import re
from dataclasses import dataclass

from langchain_core.messages import HumanMessage, SystemMessage

from app.core.config import settings
from app.core.llm import get_chat_model

# 常见计算机面试口语到精准技术检索术语的同义扩展表（供规则增强及 LLM 降级兜底）
_CS_SYNONYM_MAP: dict[str, list[str]] = {
    "幻读": ["MVCC", "Next-Key Lock", "临键锁", "快照读", "当前读"],
    "突然冒出来": ["幻读", "MVCC", "Next-Key Lock", "快照读", "当前读"],
    "读已提交": ["RC", "ReadView", "事务隔离级别"],
    "可重复读": ["RR", "ReadView", "MVCC"],
    "mvcc": ["ReadView", "undo log", "版本链", "事务隔离级别"],
    "旧版本": ["undo log", "DB_Roll_PTR", "版本链", "MVCC"],
    "回表": ["聚簇索引", "二级索引", "覆盖索引", "B+树"],
    "三次握手": ["TCP", "SYN", "ACK", "半连接队列", "全连接队列"],
    "四次挥手": ["TCP", "FIN", "TIME_WAIT", "CLOSE_WAIT", "2MSL"],
    "被动关闭": ["CLOSE_WAIT", "四次挥手", "FIN", "close"],
    "拥塞": ["慢启动", "拥塞避免", "快重传", "快恢复", "cwnd"],
    "缺页": ["虚拟内存", "缺页中断", "页面置换", "LRU", "TLB"],
    "epoll": ["IO多路复用", "红黑树", "就绪链表", "LT水平触发", "ET边缘触发"],
    "全量遍历": ["epoll", "select", "poll", "红黑树", "就绪链表"],
    "langgraph": ["StateGraph", "Checkpoint", "interrupt", "Human-in-the-loop"],
    "混合检索": ["Hybrid Search", "RRF", "pgvector", "BM25", "Rerank"],
}

_TECH_KEYWORD_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9_+#.-]{1,24}")


@dataclass
class RewriteResult:
    rewritten_query: str
    keywords: list[str]
    mode: str


def _rule_based_rewrite(query: str) -> RewriteResult:
    cleaned = query.strip()
    expansions: list[str] = []
    lower_q = cleaned.lower()

    for trigger, terms in _CS_SYNONYM_MAP.items():
        if trigger in lower_q:
            expansions.extend(terms)

    en_terms = _TECH_KEYWORD_RE.findall(cleaned)
    keywords: list[str] = []
    seen: set[str] = set()
    for kw in [*en_terms, *expansions]:
        norm = kw.strip()
        if norm and norm.lower() not in seen:
            seen.add(norm.lower())
            keywords.append(norm)

    rewritten = f"{cleaned} {' '.join(expansions[:6])}".strip() if expansions else cleaned
    return RewriteResult(
        rewritten_query=rewritten,
        keywords=keywords[:10],
        mode="rule_enhanced",
    )


async def rewrite_query(query: str, enabled: bool = True) -> RewriteResult:
    """将口语化学生提问改写为适合向量+全文检索的专业计算机术语查询."""
    if not enabled:
        return RewriteResult(rewritten_query=query.strip(), keywords=[], mode="disabled")

    if not settings.has_llm_key:
        return _rule_based_rewrite(query)

    try:
        llm = get_chat_model(temperature=0.0, streaming=False)
        sys_prompt = (
            "你是计算机专业知识库检索改写器。请将用户的口语化提问改写为精准的技术检索语句，"
            "并提取 3~6 个核心中英文技术关键词（如 MVCC、ReadView、epoll、RRF 等）。\n"
            '严格只输出 JSON，格式为: {"rewritten_query": "...", "keywords": ["..."]}'
        )
        resp = await llm.ainvoke(
            [SystemMessage(content=sys_prompt), HumanMessage(content=query.strip())]
        )
        raw = str(resp.content).strip()
        # 兼容模型可能包裹的 ```json 代码块
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE).strip()
        parsed = json.loads(raw)
        rq = str(parsed.get("rewritten_query") or query).strip()
        kws = [str(k).strip() for k in (parsed.get("keywords") or []) if str(k).strip()]
        return RewriteResult(rewritten_query=rq, keywords=kws[:10], mode="llm")
    except Exception:
        return _rule_based_rewrite(query)
