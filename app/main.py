from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse

from app.agents.checkpointer import close_checkpointer, init_checkpointer
from app.api.v1.router import api_router
from app.core.config import settings
from app.core.database import engine
from app.core.redis import close_redis
from app.playground import router as playground_router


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

    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    application.include_router(api_router, prefix=settings.API_V1_PREFIX)
    application.include_router(playground_router)

    @application.get("/", include_in_schema=False)
    async def root_redirect() -> RedirectResponse:
        return RedirectResponse(url="/playground")

    return application


app = create_app()
