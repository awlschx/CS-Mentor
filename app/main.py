from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse

from app.agents.checkpointer import close_checkpointer, init_checkpointer
from app.api.v1.router import api_router
from app.core.config import settings
from app.core.database import engine
from app.core.observability import ObservabilityMiddleware
from app.core.redis import close_redis
from app.playground import router as playground_router

_FRONTEND_DIST = (Path(__file__).resolve().parents[1] / "frontend" / "dist").resolve()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    async with AsyncExitStack() as stack:
        stack.push_async_callback(engine.dispose)
        stack.push_async_callback(close_redis)
        await init_checkpointer()
        stack.push_async_callback(close_checkpointer)
        yield


def create_app() -> FastAPI:
    application = FastAPI(
        title=settings.APP_NAME,
        description=(
            "面向计算机专业学生的自适应学习与模拟面试 Agent 系统 "
            "(FastAPI + LangGraph + PostgreSQL/pgvector + Redis)"
        ),
        version="0.1.0",
        lifespan=lifespan,
    )

    application.add_middleware(ObservabilityMiddleware)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    application.include_router(api_router, prefix=settings.API_V1_PREFIX)
    application.include_router(playground_router)

    @application.get("/", include_in_schema=False, response_model=None)
    @application.get("/{full_path:path}", include_in_schema=False, response_model=None)
    async def serve_frontend_spa(full_path: str = "") -> FileResponse | RedirectResponse:
        normalized = full_path.strip("/")
        if normalized == "api" or normalized.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")

        index_file = _FRONTEND_DIST / "index.html"
        if not index_file.is_file():
            if not normalized:
                return RedirectResponse(url="/playground")
            raise HTTPException(status_code=404, detail="Not Found")

        if normalized:
            candidate = (_FRONTEND_DIST / normalized).resolve()
            if candidate.is_relative_to(_FRONTEND_DIST) and candidate.is_file():
                return FileResponse(candidate)
            if "." in Path(normalized).name:
                raise HTTPException(status_code=404, detail="Asset Not Found")

        return FileResponse(index_file)

    return application


app = create_app()
