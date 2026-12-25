---
title: Agentic RAG 混合检索与 LangGraph 状态机编排实战
subject: llm_agent
knowledge_node_code: llm_agent.rag.hybrid_search
---

# Agentic RAG 混合检索与 LangGraph 状态机编排实战

## 为什么普通 Naive RAG 在计算机技术场景容易失效

传统 Naive RAG 仅依赖单一向量检索（Dense Embedding），在计算机科学与代码技术问答中存在三大典型痛点：

1. **专有名词精确匹配弱**：例如查询 `epoll ET 模式`、`MVCC ReadView`、`エラー码` 或函数名时，纯语义向量容易召回泛泛谈论网络或数据库的切片，漏掉精确包含特定术语的核心段落。
2. **口语提问与文档表述鸿沟**：学生常问“为什么读已提交还是会有幻读”，而底层文档写的是“快照读依赖 ReadView，当前读依赖 Next-Key Lock 临键锁”。
3. **切片脱离章节上下文**：Markdown 文档按固定字数暴力截断后，一段讲“可见性判断步骤”的文字丢失了它所属的 `MySQL InnoDB > MVCC` 标题层级。

## Hybrid Search 双路召回与 RRF 倒数秩融合算法

在生产级 PostgreSQL + `pgvector` 单库架构中，标准混合检索由两路独立索引组成：

- **稠密向量检索路（pgvector HNSW 索引）**：捕获语义相似性与跨表述同义关联，使用余弦距离 `<=>` 排序。
- **稀疏词法全文检索路（PostgreSQL GIN TSVECTOR 索引）**：针对英文技术标识符与中文二元词组进行精确词法匹配，使用 `ts_rank_cd` 计算词频与位置紧凑度得分。

由于向量余弦分数与全文检索分数的量纲完全不同，直接线性相加极不稳定。工业界通用解法是 **Reciprocal Rank Fusion（RRF，倒数秩融合）**：

$$RRF(d) = \sum_{m \in \{vec, fts\}} \frac{w_m}{k + rank_m(d)}$$

其中平滑常数通常取 $k = 60$。无论单路原始分值分布如何剧烈波动，同时在向量路和全文路排名靠前的文档都会获得显著的融合增益。

## Cross-Encoder Rerank 重排与证据充分性校验

双路 RRF 召回 Top-20 候选集后，引入 **Cross-Encoder Reranker**（如 `BAAI/bge-reranker-v2-m3`）对 `(Query, Chunk)` 进行细粒度交叉注意力打分，选出最终 Top-K。

在 Agentic RAG 中，重排之后必须执行 **证据充分性校验（Evidence Sufficiency Check）**：若最高重排得分低于阈值，系统不应强行依据无关切片编造答案，而应触发 **Query 改写重试** 或显式告知用户知识库暂无直接证据。

## LangGraph 状态机核心机制：State、Checkpointer 与 HITL

与传统单向链式 DAG（Chain）不同，**LangGraph** 支持 **循环（Cycles）**、**强类型状态归约（State Reducers）** 与 **持久化断点（Checkpointer）**：

- **Checkpointer（如 `AsyncPostgresSaver`）**：每个超级步（Super-step）执行完毕后自动将图状态快照序列化存入 PostgreSQL，以 `thread_id` 隔离会话，天然支持模拟面试中断续面与故障恢复。
- **Human-in-the-loop（`interrupt()`）**：在生成个性化学习计划或高风险工具调用前，`interrupt()` 可安全挂起工作流并释放计算资源；待前端用户确认或提交修改意见后，通过 `Command(resume=...)` 从精确断点处恢复执行。
