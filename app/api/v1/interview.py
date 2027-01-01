import uuid
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status
from fastapi.responses import StreamingResponse

from app.api.deps import CurrentUser, DbSession
from app.core.rate_limit import RateLimit
from app.schemas.interview import (
    InterviewAnswerRequest,
    InterviewReportRead,
    InterviewSessionPublicRead,
    InterviewStartRequest,
    InterviewTranscriptionRead,
)
from app.services.asr_service import (
    MAX_AUDIO_BYTES,
    AsrNotConfiguredError,
    AsrUpstreamError,
    AsrValidationError,
    transcribe_interview_audio,
)
from app.services.interview_service import (
    InterviewNotFoundError,
    InterviewService,
    InterviewStateConflictError,
)

router = APIRouter(prefix="/interviews", tags=["模拟面试 (Interview)"])


@router.post(
    "",
    response_model=InterviewSessionPublicRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[RateLimit("interview_ai")],
    summary="开启一场模拟面试（快照简历与薄弱点，生成首题并挂起等待作答）",
)
async def start_interview(
    payload: InterviewStartRequest,
    current_user: CurrentUser,
    session: DbSession,
) -> InterviewSessionPublicRead:
    return await InterviewService(session).start_session(
        user_id=current_user.id,
        req=payload,
    )


@router.get(
    "",
    response_model=list[InterviewSessionPublicRead],
    summary="获取当前用户的模拟面试记录列表（支持断点续面）",
)
async def list_interviews(
    current_user: CurrentUser,
    session: DbSession,
) -> list[InterviewSessionPublicRead]:
    return await InterviewService(session).list_sessions(user_id=current_user.id)


@router.post(
    "/transcribe",
    response_model=InterviewTranscriptionRead,
    dependencies=[RateLimit("interview_asr")],
    summary="上传模拟面试口述音频并转写为文字（兼容 SenseVoice / Whisper）",
)
async def transcribe_voice_answer(
    current_user: CurrentUser,
    file: Annotated[
        UploadFile,
        File(description="浏览器录制的音频文件（webm / mp4 / wav / ogg，≤10MB）"),
    ],
    question_hint: Annotated[
        str | None,
        Form(max_length=1000, description="当前面试题干（用于计算机术语同音纠错上下文对齐）"),
    ] = None,
) -> InterviewTranscriptionRead:
    _ = current_user
    audio_bytes = await file.read(MAX_AUDIO_BYTES + 1)
    try:
        return await transcribe_interview_audio(
            audio_bytes=audio_bytes,
            filename=file.filename,
            content_type=file.content_type,
            question_hint=question_hint,
        )
    except AsrNotConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except AsrValidationError as exc:
        code = (
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
            if len(audio_bytes) > MAX_AUDIO_BYTES
            else status.HTTP_400_BAD_REQUEST
        )
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    except AsrUpstreamError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@router.get(
    "/{session_id}",
    response_model=InterviewSessionPublicRead,
    summary="查看单场模拟面试公开对话视图（隐藏采分点与内部评估）",
)
async def get_interview(
    session_id: uuid.UUID,
    current_user: CurrentUser,
    session: DbSession,
) -> InterviewSessionPublicRead:
    try:
        return await InterviewService(session).get_session(
            user_id=current_user.id,
            session_id=session_id,
        )
    except InterviewNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post(
    "/{session_id}/answer",
    response_model=InterviewSessionPublicRead,
    dependencies=[RateLimit("interview_ai")],
    summary="提交当前题目回答（自动隐式评分并路由至深挖追问、下一考点或末轮结场）",
)
async def submit_interview_answer(
    session_id: uuid.UUID,
    payload: InterviewAnswerRequest,
    current_user: CurrentUser,
    session: DbSession,
) -> InterviewSessionPublicRead:
    try:
        return await InterviewService(session).submit_answer(
            user_id=current_user.id,
            session_id=session_id,
            req=payload,
        )
    except InterviewNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InterviewStateConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post(
    "/{session_id}/answer/stream",
    dependencies=[RateLimit("interview_ai")],
    summary="流式提交当前题目回答（SSE 实时推送 LangGraph 节点阶段、新追问逐字流与最终公开会话）",
)
async def submit_interview_answer_stream(
    session_id: uuid.UUID,
    payload: InterviewAnswerRequest,
    current_user: CurrentUser,
    session: DbSession,
) -> StreamingResponse:
    try:
        event_stream = await InterviewService(session).prepare_answer_stream(
            user_id=current_user.id,
            session_id=session_id,
            req=payload,
        )
    except InterviewNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InterviewStateConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    return StreamingResponse(
        event_stream,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post(
    "/{session_id}/finish",
    response_model=InterviewReportRead,
    dependencies=[RateLimit("interview_ai")],
    summary="主动提前结束进行中的模拟面试并立即生成多维复盘报告",
)
async def finish_interview_early(
    session_id: uuid.UUID,
    current_user: CurrentUser,
    session: DbSession,
) -> InterviewReportRead:
    try:
        return await InterviewService(session).finish_session(
            user_id=current_user.id,
            session_id=session_id,
        )
    except InterviewNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InterviewStateConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.get(
    "/{session_id}/report",
    response_model=InterviewReportRead,
    summary="获取已结束模拟面试的完整面评报告、各维度评分与逐轮采分点复盘",
)
async def get_interview_report(
    session_id: uuid.UUID,
    current_user: CurrentUser,
    session: DbSession,
) -> InterviewReportRead:
    try:
        return await InterviewService(session).get_report(
            user_id=current_user.id,
            session_id=session_id,
        )
    except InterviewNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InterviewStateConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
