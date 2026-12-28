# CS-Mentor

**面向计算机专业学生的自适应学习与模拟面试 Agent 系统**

核心技术栈：**Python 3.11 + FastAPI + LangGraph + PostgreSQL 16 (pgvector) + Redis 7 + React/TypeScript**。  
完整架构设计见 [docs/architecture.md](docs/architecture.md)。

---

## 快速启动指南（Phase 1）

### 1. 启动基础设施（PostgreSQL + pgvector + Redis）

> 默认将 Docker PostgreSQL 映射至宿主机 **`5433`** 端口，避免与本机可能已安装的 Windows PostgreSQL (`5432`) 冲突。

```powershell
docker compose up -d
```

### 2. 安装依赖与执行数据库迁移

```powershell
uv sync --dev
uv run alembic upgrade head
```

### 3. 配置大模型 API Key（可选，未配置时支持离线检索预览模式）

编辑项目根目录下的 `.env` 文件（已由 `.env.example` 自动生成）：

- **硅基流动一站式配置（推荐，一张 Key 同时驱动 LLM + BGE-M3 向量 + BGE-Reranker）**：
  - `LLM_API_KEY=sk-xxx`（当 `EMBEDDING_API_KEY` 与 `RERANK_API_KEY` 留空时自动复用 `LLM_API_KEY`）
- **DeepSeek + 硅基流动组合配置**：
  - `LLM_BASE_URL=https://api.deepseek.com/v1`，`LLM_MODEL=deepseek-chat`，填入 `LLM_API_KEY`
  - `EMBEDDING_BASE_URL=https://api.siliconflow.cn/v1`，填入硅基流动的 `EMBEDDING_API_KEY`

> 注意：若从“离线特征向量模式”切换为“云端 `BAAI/bge-m3` 真实向量模式”，可在 `/playground` 点击重新导入或执行 `uv run python -m scripts.seed_kb`（加 `force_reindex=true` 调用 `/api/v1/knowledge/seed?force_reindex=true`）刷新切片向量。

### 4. 启动服务与可视化验证

在 **PyCharm** 中直接打开 [`main.py`](main.py) 点击绿色运行按钮，或在终端执行：

```powershell
uv run python main.py
```

启动后在浏览器直接访问（FastAPI 已内置托管 `frontend/dist` 前端静态包，无需单独开两个终端）：
- **React 自适应学习工作台（推荐）**：<http://127.0.0.1:8000>
- **开发者流式调试台**：<http://127.0.0.1:8000/playground>
- **Swagger 交互式接口文档**：<http://127.0.0.1:8000/docs>

### 5. 前端开发模式（仅在修改前端源码需要实时热更新时使用）

如果修改了 `frontend/src` 下的代码：
- **单端口模式**：在 `frontend/` 下执行 `npm run build` 重新打包，刷新 `http://127.0.0.1:8000` 即可生效；
- **HMR 热更新模式**：在 `frontend/` 下执行 `npm run dev`，访问 <http://127.0.0.1:5173>（Vite 会自动将 `/api` 代理到 `8000` 端口）。

### 6. 运行自动化测试套件

```powershell
uv run ruff check app tests scripts migrations
uv run pytest -v
```
