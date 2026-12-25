# CS-Mentor 整体架构蓝图与第一阶段实施方案

> [!IMPORTANT]
> 本架构围绕 **“知识状态追踪（Knowledge Tracing）驱动的自适应学习与面试闭环”** 设计，核心技术栈收敛为 **Python 3.11 + FastAPI + LangGraph + PostgreSQL 16 (pgvector) + Redis 7 + React/TS**，兼顾个人开发效率与 Agent 岗位面试深度。

---

## 一、工程目录分层设计

当前工作区根目录已存在 PyCharm 创建的 `.venv` 与 `pyproject.toml`。建议**根目录直接作为 Python 后端工程根**（前端置于 `frontend/` 子目录），无需破坏现有虚拟环境配置，同时严格按照 **接入层 → 编排/服务层 → 仓储/模型层** 解耦：

```text
D:\AgentProject111\
├── app/
│   ├── main.py                     # FastAPI 入口、Lifespan 生命周期、CORS 与全局异常挂载
│   ├── core/                       # 基础设施与横切配置
│   │   ├── config.py               # Pydantic Settings 强类型环境变量管理
│   │   ├── database.py             # SQLAlchemy 2.0 AsyncEngine & AsyncSession 工厂
│   │   ├── redis.py                # Redis 异步连接池（缓存、限流、SSE 会话态）
│   │   ├── security.py             # JWT 签发校验 & Argon2 密码哈希
│   │   ├── llm.py                  # ChatModel / Embedding / Reranker 统一多厂商适配工厂
│   │   └── observability.py        # 结构化日志 & Langfuse Callback 预留钩子
│   ├── api/                        # HTTP & SSE 接口层（薄控制器，不含重业务逻辑）
│   │   ├── deps.py                 # 依赖注入（CurrentUser, DbSession, GraphCheckpointer）
│   │   └── v1/
│   │       ├── auth.py             # 注册、登录、Token 刷新
│   │       ├── profile.py          # 学习目标、目标岗位、学习画像与掌握度总览
│   │       ├── knowledge.py        # CS 学科知识树、知识库文档导入、RAG 检索接口
│   │       ├── learning.py         # 学习计划(含 HITL 确认)、Tutor 答疑(SSE)、Quiz 测验与错题复习
│   │       └── interview.py        # 模拟面试会话、多轮动态追问(SSE)、断点恢复、面试诊断报告
│   ├── models/                     # SQLAlchemy 2.0 ORM 实体
│   │   ├── base.py                 # DeclarativeBase、UUID 主键与时间戳 Mixin
│   │   ├── user.py                 # User, LearnerProfile
│   │   ├── knowledge.py            # KnowledgeNode, KnowledgePrerequisite, KbDocument, KbChunk
│   │   ├── mastery.py              # UserKnowledgeMastery, StudyPlan, StudyPlanItem
│   │   ├── practice.py             # Question, AttemptRecord, MistakeRecord
│   │   └── interview.py            # InterviewSession, InterviewTurn
│   ├── schemas/                    # Pydantic v2 API DTO & LLM 结构化输出 Schema
│   ├── repositories/               # 数据访问层（封装 Hybrid Search SQL、掌握度原子读写）
│   ├── services/                   # 确定性领域服务层
│   │   ├── auth_service.py         # 认证与用户初始化服务
│   │   ├── mastery_engine.py       # 知识掌握度计算引擎（得分更新、置信度、遗忘衰减、薄弱点聚合）
│   │   └── rag/                    # Agentic RAG 核心模块
│   │       ├── ingestion.py        # Markdown/PDF 层级感知切分（保留标题面包屑路径）与向量化
│   │       ├── rewriter.py         # Query 改写与子问题拆解
│   │       ├── retriever.py        # pgvector 向量召回 + PG 全文检索 + RRF 融合检索
│   │       └── reranker.py         # Cross-Encoder / API Rerank 重排与证据相关性校验
│   └── agents/                     # LangGraph 智能体编排层
│       ├── checkpointer.py         # AsyncPostgresSaver 状态持久化管理
│       ├── state.py                # 强类型 Graph State 定义
│       ├── graphs/
│       │   ├── learning_graph.py   # 自适应学习主图（规划 + HITL + 讲解 + 测评 + 掌握度闭环）
│       │   └── interview_graph.py  # 模拟面试状态机图（出题 + 动态追问 + 隐式评分 + 报告同步）
│       ├── nodes/                  # 单一职责节点（planner, tutor, quiz, evaluator, review, interviewer）
│       ├── prompts/                # 模块化 Prompt 模板
│       └── tools/                  # 内部检索/画像查询 Tools（预留 Phase 5 MCP 扩展接口）
├── migrations/                     # Alembic 异步数据库迁移版本库
├── data/
│   ├── seed/                       # CS 核心学科知识树拓扑种子数据 (JSON/YAML)
│   └── docs/                       # 示例高质量八股与系统设计 Markdown 知识库文档
├── tests/                          # Pytest 单元测试与 API 集成测试
├── evals/                          # Phase 5 Agent 评测集（Golden Dataset）与自动化评测流水线
├── frontend/                       # React + TypeScript + Vite 前端工程
├── docker-compose.yml              # PostgreSQL 16 (pgvector) + Redis 7
├── .env.example                    # 环境变量模板
└── pyproject.toml                  # uv 依赖锁定与 pytest / ruff 配置
```

---

## 二、核心数据库表结构设计（PostgreSQL 16 + pgvector）

单套 PostgreSQL 统一承担 **业务关系存储**、**Hybrid Search（向量 + 全文）** 与 **LangGraph Checkpointer** 三项职责。完整业务模型划分为 5 个子域共 12 张核心表：

```mermaid
erDiagram
    USERS ||--|| LEARNER_PROFILES : "1:1 学习画像"
    USERS ||--o{ USER_KNOWLEDGE_MASTERY : "1:N 掌握度账本"
    USERS ||--o{ STUDY_PLANS : "1:N 学习计划"
    USERS ||--o{ ATTEMPT_RECORDS : "1:N 作答记录"
    USERS ||--o{ MISTAKE_RECORDS : "1:N 错题本"
    USERS ||--o{ INTERVIEW_SESSIONS : "1:N 模拟面试"

    KNOWLEDGE_NODES ||--o{ KNOWLEDGE_NODES : "父子层级"
    KNOWLEDGE_NODES ||--o{ KNOWLEDGE_PREREQUISITES : "前置拓扑依赖"
    KNOWLEDGE_NODES ||--o{ KB_CHUNKS : "关联知识切片"
    KNOWLEDGE_NODES ||--o{ USER_KNOWLEDGE_MASTERY : "对应知识点"
    KNOWLEDGE_NODES ||--o{ QUESTIONS : "归属考点"

    KB_DOCUMENTS ||--o{ KB_CHUNKS : "1:N 文档切片"
    STUDY_PLANS ||--o{ STUDY_PLAN_ITEMS : "1:N 计划项"
    QUESTIONS ||--o{ ATTEMPT_RECORDS : "1:N 测评快照"
    INTERVIEW_SESSIONS ||--o{ INTERVIEW_TURNS : "1:N 面试轮次"
```

### 各域核心表字段与设计要点

#### 1. 用户与长期学习画像域（Phase 1 落地）
| 表名 | 关键字段 | 核心作用与设计巧思 |
| :--- | :--- | :--- |
| `users` | `id (UUID)`, `email`, `username`, `hashed_password`, `is_active` | 基础账号体系 |
| `learner_profiles` | `user_id (PK/FK)`, `target_role`, `target_level`, `weekly_hours`, `resume_parsed_json (JSONB)`, `weakness_summary (TEXT)`, `preferences (JSONB)` | **长期记忆全局锚点**：`weakness_summary` 由评估结果定期聚合，避免每次把上百条历史记录塞进 Prompt |

#### 2. CS 知识拓扑与混合检索知识库域（Phase 1 落地）
| 表名 | 关键字段 | 核心作用与设计巧思 |
| :--- | :--- | :--- |
| `knowledge_nodes` | `id`, `code` (如 `os.vm.page_replacement`), `subject`, `name`, `parent_id`, `difficulty (1-5)`, `importance_weight`, `key_concepts (JSONB)` | 结构化知识骨架，贯穿出题、检索过滤、掌握度追踪与计划编排 |
| `knowledge_prerequisites` | `node_id (FK)`, `prerequisite_node_id (FK)` | 知识点前置依赖图（DAG），支撑 `Planner` 按拓扑顺序排课，以及答错高阶题时回溯基础薄弱点 |
| `kb_documents` | `id`, `title`, `subject`, `source_type`, `content_hash`, `status`, `metadata_json (JSONB)` | 原始文档管理与幂等去重（通过 `content_hash` 防止重复向量化消耗 Token） |
| `kb_chunks` | `id`, `document_id`, `knowledge_node_id (可空)`, `chunk_index`, `heading_path`, `content`, `embedding (VECTOR)`, `search_tsv (TSVECTOR)` | **单库 Hybrid Search 核心表**：<br>1. `heading_path` 保存如 `"MySQL > 事务 > MVCC"` 的标题链，解决切片脱离上下文问题；<br>2. `embedding` 建 **HNSW** 索引做语义召回；<br>3. `search_tsv`（配合 GIN 索引 / `pg_trgm`）做专有名词精确召回（如 `epoll`、`Redo Log`），通过 **RRF 算法** 融合 |

#### 3. 知识状态追踪与自适应学习计划域（Phase 1 建表预留，Phase 2-3 核心驱动）
| 表名 | 关键字段 | 核心作用与设计巧思 |
| :--- | :--- | :--- |
| `user_knowledge_mastery` | `user_id`, `knowledge_node_id`, `mastery_score (0~1)`, `confidence (0~1)`, `practice_count`, `common_misconceptions (JSONB)`, `last_practiced_at`, `next_review_at` | **区别于普通 RAG 项目的核心壁垒**：不仅存掌握分数，还用 `confidence` 区分“未测过”与“反复错”，并用 `common_misconceptions` 记录具体认知误区（供后续针对性追问） |
| `study_plans` | `id`, `user_id`, `thread_id`, `goal`, `status` (`pending_confirm`/`active`/`completed`), `version`, `adjustment_reason` | 绑定 LangGraph `thread_id` 支持 HITL 人工确认；`version` 记录计划动态调整历史 |
| `study_plan_items` | `id`, `plan_id`, `knowledge_node_id`, `order_index`, `target_mastery`, `status`, `reason` | 具体阶段学习任务项及推荐理由 |

#### 4. 练习测评与错题本域（Phase 2-3 落地）
| 表名 | 关键字段 | 核心作用与设计巧思 |
| :--- | :--- | :--- |
| `questions` | `id`, `knowledge_node_id`, `type`, `difficulty`, `stem`, `reference_answer`, `rubric_json (JSONB)`, `source` (`seed`/`llm_generated`) | 支持优质种子题与 LLM 动态生成题目沉淀；`rubric_json` 明确评分采分点，提升 `Evaluator` 评分一致性 |
| `attempt_records` | `id`, `user_id`, `question_id`, `scene` (`baseline`/`quiz`/`review`), `user_answer`, `score`, `eval_detail_json (JSONB)`, `mastery_delta` | 记录每次作答的结构化诊断及 `mastery_delta`（掌握度涨跌幅），前端可直接渲染能力变化曲线 |
| `mistake_records` | `id`, `user_id`, `question_id`, `knowledge_node_id`, `error_tags (JSONB)`, `review_stage`, `next_review_at`, `is_resolved` | 驱动 `Review` 节点的间隔重复复习决策 |

#### 5. 模拟面试域（Phase 4 落地）
| 表名 | 关键字段 | 核心作用与设计巧思 |
| :--- | :--- | :--- |
| `interview_sessions` | `id`, `user_id`, `thread_id`, `target_role`, `focus_subjects (JSONB)`, `max_turns`, `current_turn`, `status`, `report_json (JSONB)` | `thread_id` 对接 LangGraph Checkpointer，天然支持浏览器关闭后断点续面 |
| `interview_turns` | `id`, `session_id`, `turn_index`, `knowledge_node_id`, `is_followup`, `question`, `answer`, `internal_eval_json (JSONB)` | `internal_eval_json` 保存对候选人隐藏的“面试官内心诊断笔记”与追问触发原因，面试结束后在复盘报告中揭晓 |

---

## 三、LangGraph 编排架构设计

遵循 **“先用强类型图节点解耦，不滥用多智能体自由对话”** 的原则，系统拆分为两个职责清晰的 StateGraph，共享底层的 `Agentic RAG`、`MasteryEngine` 与 `AsyncPostgresSaver`：

### 1. `LearningGraph`：自适应学习与闭环调整主图（Phase 2-3）

```mermaid
flowchart TD
    Start(["用户请求 / 学习事件"]) --> Router["Intent & Context Router<br/>加载 LearnerProfile + 相关知识点掌握度"]
    Router -->|"制定/重排计划"| Planner["Planner 节点<br/>结合前置拓扑 + 薄弱点生成计划草案"]
    Planner --> HITL{{"interrupt() 人工确认<br/>用户审批或微调学习目标"}}
    HITL -->|"修改意见"| Planner
    HITL -->|"确认通过"| SavePlan["持久化激活 StudyPlan"]

    Router -->|"知识讲解/答疑"| Tutor["Tutor 节点<br/>Agentic RAG 检索 + 结合用户掌握度深浅讲解"]
    Router -->|"刷题/复习"| Quiz["Quiz / Review 节点<br/>按当前掌握度与误区标签自适应选题/出题"]
    Quiz --> WaitAns{{"interrupt() 等待用户作答"}}
    WaitAns --> Evaluator["Evaluator 节点<br/>对照 Rubric + RAG 证据进行结构化诊断"]
    Evaluator --> MasteryUpd["MasteryEngine 状态更新<br/>更新分数/置信度/误区标签/错题本"]
    MasteryUpd --> ReplanCheck{"是否触发计划动态调整?<br/>(连续挫败或超预期掌握)"}
    ReplanCheck -->|"需要回补前置/跳级"| Planner
    ReplanCheck -->|"正常推进"| Feedback(["流式返回诊断反馈与下一步建议"])
```

### 2. `InterviewGraph`：动态追问模拟面试状态机（Phase 4）

```mermaid
flowchart TD
    Init(["开始/恢复面试 (thread_id)"]) --> LoadCtx["加载简历画像 + 历史薄弱知识点 + 目标岗位考纲"]
    LoadCtx --> Ask["Interviewer 节点<br/>生成主问题或深挖追问"]
    Ask --> WaitCandidate{{"interrupt() 等待候选人作答"}}
    WaitCandidate --> ImplicitEval["Evaluator 隐式诊断节点<br/>评估准确性、深度、是否存在模糊跳过"]
    ImplicitEval --> Decision{"路由决策 (route_after_answer)"}
    Decision -->|"回答浅尝辄止/有漏洞<br/>且当前考点追问 < 2 次"| Ask
    Decision -->|"回答充分或追问达上限<br/>且总轮次未结束"| SwitchTopic["切换下一考点 & 动态升降难度"]
    SwitchTopic --> Ask
    Decision -->|"达到面试总轮次或用户结束"| Report["生成多维面评报告<br/>并同步更新 UserKnowledgeMastery & 错题本"]
```

> [!TIP]
> **面试亮点闭环**：模拟面试暴露出的知识盲区，在面试结束节点会直接写回 `user_knowledge_mastery` 和 `mistake_records`，从而自动触发日常 `StudyPlan` 的复习权重上调，真正把“学-练-面”打通成一个闭环系统。

---

## 四、第一阶段（Phase 1）详细实施方案

第一阶段的目标是 **“把地基一次打牢，并跑通端到端可验证的 Agentic RAG + 用户画像闭环”**，具体拆分为 5 个交付步骤：

### Step 1：工程初始化与 Docker 基础设施
1. 更新 `pyproject.toml`，通过 `uv` 安装并锁定核心依赖（`fastapi`, `uvicorn`, `sqlalchemy[asyncio]`, `asyncpg`, `alembic`, `pgvector`, `pydantic-settings`, `redis`, `pyjwt`, `pwdlib[argon2]`, `langchain-core`, `langchain-openai`, `langgraph`, `langgraph-checkpoint-postgres`, `httpx`, `pytest`, `pytest-asyncio`, `ruff`）。
2. 编写 `docker-compose.yml`（`pgvector/pgvector:pg16` + `redis:7-alpine`）及初始化 SQL（自动启用 `vector` 与 `pg_trgm` 扩展）。
3. 建立 `.env.example` 与 `app/core/config.py`，支持任意 OpenAI 兼容大模型接口（如 DeepSeek、通义千问 Qwen、SiliconFlow、OpenAI）。

### Step 2：数据库层与 Alembic 异步迁移
1. 实现 `app/core/database.py` 异步连接池管理与 `DeclarativeBase`。
2. 编写 Phase 1 核心 ORM 模型：`User`、`LearnerProfile`、`KnowledgeNode`、`KnowledgePrerequisite`、`KbDocument`、`KbChunk`（同时建好 `UserKnowledgeMastery` 基础表，确保知识树与掌握度初始化一步到位）。
3. 配置异步 Alembic，生成并执行首个迁移脚本（包含 `pgvector` HNSW 索引与全文检索 GIN 索引）。

### Step 3：用户认证与学习画像 API
1. 实现 `POST /api/v1/auth/register`、`POST /api/v1/auth/login`、`GET /api/v1/auth/me`。
2. 实现 `GET / PATCH /api/v1/profile`：支持设置目标岗位（如 Agent 工程师 / 后端工程师）、目标水平与每周可投入时长。

### Step 4：CS 知识树种子数据与 Agentic RAG 引擎
1. **知识树种子脚本**：预置计算机核心模块（操作系统、计算机网络、数据库、数据结构、LLM & Agent 应用开发）层级节点与前置依赖关系，支持一键导入。
2. **层级感知文档切片入库 (`ingestion.py`)**：解析 Markdown 技术文档，提取标题面包屑路径（`heading_path`），计算切片 Embedding + `tsvector` 写入 `kb_chunks`，提供 `POST /api/v1/knowledge/documents` 导入接口。
3. **Agentic RAG 检索管道 (`rag/`)**：
   - **Query Rewrite**：针对模糊问题改写并提取技术关键词；
   - **Hybrid Search (RRF)**：在 Repository 层融合 `pgvector` 余弦距离排序与 PostgreSQL 关键词匹配排序，支持按学科/知识点过滤；
   - **Rerank & 证据校验**：支持接入 Rerank 模型 API（无配置时自动降级为 RRF / LLM 轻量相关性校验），若最高分低于阈值则显式标记“知识库证据不足”，杜绝强行编造；
   - **最小流式答疑验证接口**：提供 `POST /api/v1/knowledge/retrieve`（检索调试接口，返回召回详情与耗时）和 `POST /api/v1/learning/ask`（SSE 流式回答 + 引用切片 Citations），在 Phase 1 即可直观验收 RAG 质量。

### Step 5：Pytest 自动化测试验收
1. 编写认证鉴权、学习画像读写、知识树拓扑查询、Markdown 切片入库及 RRF 混合检索的 `pytest` 测试用例。
2. 输出简明本地启动与调试手册。
