import re

_ALNUM_TECH_RE = re.compile(r"[a-zA-Z0-9_+#.-]+")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_SAFE_TOKEN_RE = re.compile(r"[^a-z0-9\u4e00-\u9fff_+#.-]")

# 常见口语虚词单字/双字过滤，避免 OR 全文查询被高频无意义虚词稀释权重
_STOP_TOKENS = {
    "的",
    "了",
    "吗",
    "呢",
    "吧",
    "啊",
    "请",
    "问",
    "请问",
    "详细",
    "讲讲",
    "说说",
    "介绍",
    "一下",
    "什么",
    "是什么",
    "怎么",
    "如何",
    "为什么",
    "为何",
    "哪些",
    "一个",
    "我们",
    "可以",
    "这个",
    "那个",
    "以及",
    "或者",
    "如果",
    "因为",
    "所以",
    "the",
    "is",
    "are",
    "what",
    "how",
    "why",
    "and",
    "or",
    "in",
    "of",
    "to",
    "for",
}


def extract_index_tokens(text: str) -> list[str]:
    """针对中英文计算机技术文本提取全文检索词元.

    解决标准 PostgreSQL `simple` 分词器无法切分无空格连续中文的问题：
    - 英文与代码术语：保留完整术语（如 `b+tree`, `c++`, `mvcc`, `pgvector`, `http/3`）并补充子词元；
    - 中文连续片段：生成 overlapping 二元词组 (bigrams)，对单字片段保留单字。
    """
    lowered = text.lower()
    tokens: list[str] = []

    for match in _ALNUM_TECH_RE.finditer(lowered):
        raw = match.group(0).strip(".-_")
        if not raw:
            continue
        clean = _SAFE_TOKEN_RE.sub("", raw)
        if clean and clean not in _STOP_TOKENS:
            tokens.append(clean)
        # 对带连字符/点号的复合词补充拆分（如 next-key -> next, key）
        if any(sep in raw for sep in ("-", ".", "_")):
            for sub in re.split(r"[-._]+", raw):
                sub_clean = _SAFE_TOKEN_RE.sub("", sub)
                if len(sub_clean) >= 2 and sub_clean not in _STOP_TOKENS:
                    tokens.append(sub_clean)

    for match in _CJK_RUN_RE.finditer(lowered):
        run = match.group(0)
        if len(run) == 1:
            if run not in _STOP_TOKENS:
                tokens.append(run)
        else:
            for i in range(len(run) - 1):
                bg = run[i : i + 2]
                if bg not in _STOP_TOKENS:
                    tokens.append(bg)

    return tokens


def tokenize_for_fts(text: str) -> str:
    """生成写入 PostgreSQL `to_tsvector('simple', ...)` 的空格分隔词元串."""
    tokens = extract_index_tokens(text)
    if not tokens:
        return "empty"
    return " ".join(tokens)


def build_or_tsquery(query: str, extra_keywords: list[str] | None = None) -> str:
    """构建安全的 PostgreSQL `to_tsquery('simple', ...)` OR 查询表达式."""
    combined = query if not extra_keywords else f"{query} {' '.join(extra_keywords)}"
    raw_tokens = extract_index_tokens(combined)

    unique_tokens: list[str] = []
    seen: set[str] = set()
    for tok in raw_tokens:
        # 去除任何可能导致 tsquery 语法异常的引号或反斜杠，并用单引号包裹支持 b+tree / c++
        safe = tok.replace("'", "").replace("\\", "").strip()
        if not safe or safe in seen:
            continue
        seen.add(safe)
        unique_tokens.append(f"'{safe}'")
        if len(unique_tokens) >= 36:
            break

    return " | ".join(unique_tokens)
