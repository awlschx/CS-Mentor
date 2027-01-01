import uuid

from fastapi import APIRouter, HTTPException, status

from app.api.deps import CurrentUser, DbSession
from app.core.rate_limit import RateLimit
from app.schemas.quiz import (
    QuizEvaluationRead,
    QuizGenerateRequest,
    QuizQuestionPublicRead,
    QuizSubmitRequest,
)
from app.services.quiz_service import QuizService, ResourceNotFoundError

router = APIRouter(prefix="/quizzes", tags=["自适应测验 (Quiz)"])


@router.post(
    "/generate",
    response_model=QuizQuestionPublicRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[RateLimit("quiz_ai")],
)
async def generate_quiz(
    payload: QuizGenerateRequest, current_user: CurrentUser, session: DbSession
) -> QuizQuestionPublicRead:
    try:
        return await QuizService(session).generate_question(user_id=current_user.id, req=payload)
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post(
    "/{question_id}/submit",
    response_model=QuizEvaluationRead,
    dependencies=[RateLimit("quiz_ai")],
)
async def submit_quiz(
    question_id: uuid.UUID,
    payload: QuizSubmitRequest,
    current_user: CurrentUser,
    session: DbSession,
) -> QuizEvaluationRead:
    try:
        return await QuizService(session).submit_answer(
            user_id=current_user.id, question_id=question_id, req=payload
        )
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
