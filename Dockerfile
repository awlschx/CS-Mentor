# ================= Stage 1: React + TypeScript 前端静态包构建 =================
FROM node:22-alpine AS frontend-builder
WORKDIR /frontend

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/ ./
RUN npm run build


# ================= Stage 2: FastAPI + LangGraph 轻量生产运行镜像 =================
FROM python:3.11-slim
COPY --from=ghcr.io/astral-sh/uv:0.6 /uv /uvx /bin/

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:$PATH"

# 先仅拷贝依赖锁文件安装生产依赖，充分利用 Docker 层缓存
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# 拷贝后端应用、Alembic 迁移、种子知识库与评测套件
COPY alembic.ini main.py ./
COPY app ./app
COPY migrations ./migrations
COPY data ./data
COPY scripts ./scripts
COPY evals ./evals

# 仅从第一阶段提取构建好的前端静态产物，丢弃 Node 编译环境与 node_modules
COPY --from=frontend-builder /frontend/dist ./frontend/dist

EXPOSE 8000

CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
