from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from app.api.deps import DbSession, OptionalUser
from app.core.rate_limit import RateLimit
from app.schemas.knowledge import TutorAskRequest
from app.services.rag.pipeline import AgenticRagPipeline

router = APIRouter(prefix="/learning", tags=["自适应学习与流式答疑 (Learning)"])


@router.post(
    "/ask",
    dependencies=[RateLimit("tutor_ai")],
    summary="CS-Mentor Tutor 流式答疑接口 (SSE：先推送检索证据卡片，再流式输出解答)",
)
async def ask_tutor_stream(
    payload: TutorAskRequest,
    session: DbSession,
    current_user: OptionalUser,
) -> StreamingResponse:
    pipeline = AgenticRagPipeline(session)
    return StreamingResponse(
        pipeline.stream_tutor_answer(payload, user=current_user),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
