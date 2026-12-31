# CS-Mentor

**面向计算机专业学生的自适应学习与模拟面试 Agent 系统**

核心技术栈：**Python 3.11 + FastAPI + LangGraph + PostgreSQL 16 (pgvector) + Redis 7 + React / TypeScript**。  
完整架构蓝图见 [docs/architecture.md](docs/architecture.md)，自动化评测基准报告见 [docs/eval_report.md](docs/eval_report.md)。

---

## 一、核心能力与工程亮点

1. **知识状态追踪（Knowledge Tracing）闭环**
   - 持久化长期学习画像 `LearnerProfile`（目标岗位、薄弱点摘要、结构化简历 JSON）与知识点掌握度账本 `UserKnowledgeMastery`（掌握度分数、置信度、历史高频误区）。
   - 日常测验（Quiz）与模拟面试（Mock Interview）结场后均自动回写掌握度与认知误区，驱动后续排课与追问选题。
2. **LangGraph 双状态机编排与 Checkpoint 断点恢复**
   - **`PlannerGraph`**：结合知识树前置依赖 DAG 生成个性化学习计划，内置 **Kahn 拓扑排序 + 周次单调校准** 防幻觉/防倒挂护栏，并通过 `interrupt()` 支持人工审核（HITL）与打回重排。
   - **`InterviewGraph`**：快照候选人简历项目经历生成针对性面试主问题，隐式评估采分点并根据漏洞触发动态深挖追问（追问不占用考点轮数，单考点最多追问 2 次），支持浏览器关闭后跨天断点续面与提前交卷。
3. **单库混合检索 Agentic RAG 引擎**
   - 基于单套 PostgreSQL 同时承载业务表、`pgvector` HNSW 向量索引与 `TSVECTOR / GIN` 全文索引。
   - 完整执行 **Query 同义改写 ➔ 向量 + 词法双路召回（RRF 倒数秩融合）➔ Rerank 重排 ➔ 证据充分性阈值拦截**，杜绝超纲问题强行编造，并通过 `SSE` 流式输出引用溯源。
4. **生产级韧性、可观测性与自动化 Evals**
   - **Redis `Cache-Aside` 旁路缓存**：高频知识树查询走服务端 Redis 缓存，写操作通过 `SCAN` 游标主动失效，Redis 故障自动穿透降级直连 PostgreSQL。
   - **全链路模型容错**：显式超时 + 指数退避重试 + 节点级瀑布式离线确定性降级，确保上游 API 限流或抖动不损坏进行中的面试断点会话。
   - **可观测性**：内置 `X-Request-ID` 纯 ASGI 追踪中间件、HTTP/LLM **P95 延迟**与 Token 统计面板（`GET /api/v1/system/metrics`），支持按需挂载 `Langfuse`。

---

## 二、快速启动指南

### 方式 A：本地开发模式（PyCharm / 终端跑后端 + Docker 跑数据库）

1. **启动基础设施（PostgreSQL `5433` + Redis `6379`）**
   ```powershell
   docker compose up -d
   ```
2. **安装依赖与执行数据库迁移**
   ```powershell
   uv sync --dev
   uv run alembic upgrade head
   ```
3. **配置 `.env`（可选，未配置 API Key 时支持全功能确定性离线模式）**
   复制 `.env.example` 为 `.env`，按需填入 DeepSeek / 硅基流动 / 阿里百炼 / OpenAI 兼容密钥（**切勿将真实密钥写入 `.env.example`**）。
4. **启动应用**
   ```powershell
   uv run python main.py
   ```
   浏览器访问：
   - **React 自适应学习与模拟面试工作台**：<http://127.0.0.1:8000>
   - **Swagger 交互式接口文档**：<http://127.0.0.1:8000/docs>
   - **系统健康与可观测性指标**：<http://127.0.0.1:8000/api/v1/system/health> 、<http://127.0.0.1:8000/api/v1/system/metrics>

### 方式 B：全栈容器化一键部署（前后端多阶段镜像 + PG + Redis）

```powershell
docker compose --profile fullstack up -d --build
```
容器启动时会自动等待 PostgreSQL 与 Redis 健康检查就绪，执行 `alembic upgrade head` 迁移并托管前后端服务于 <http://127.0.0.1:8000>。

---

## 三、Agent 自动化评测（Evals）与测试门禁

1. **一键运行三大 Agent 评测套件（RAG 混合检索消融对比 + Planner 拓扑合规 + Interview 追问轨迹与评分对齐）**
   ```powershell
   uv run python -m evals.run_all --offline --output docs/eval_report.md
   ```
2. **运行代码检查与全量自动化测试**
   ```powershell
   uv run ruff check app evals tests scripts migrations
   uv run pytest -v
   ```
