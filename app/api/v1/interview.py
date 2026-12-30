import uuid

from fastapi import APIRouter, HTTPException, status

from app.api.deps import CurrentUser, DbSession
from app.schemas.interview import (
    InterviewAnswerRequest,
    InterviewReportRead,
    InterviewSessionPublicRead,
    InterviewStartRequest,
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
    "/{session_id}/finish",
    response_model=InterviewReportRead,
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
