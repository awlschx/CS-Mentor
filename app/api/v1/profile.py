from fastapi import APIRouter
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.models.mastery import UserKnowledgeMastery
from app.repositories.user_repo import UserRepository
from app.schemas.auth import UserRead
from app.schemas.profile import (
    KnowledgeMasteryRead,
    LearnerProfileRead,
    LearnerProfileUpdate,
    ProfileOverviewResponse,
    ResumeParseRequest,
)
from app.services.resume_service import parse_resume_text

router = APIRouter(prefix="/profile", tags=["学习画像与掌握度总览 (Profile)"])


@router.get(
    "/mastery", response_model=list[KnowledgeMasteryRead], summary="查看知识点掌握度与复习时间"
)
async def get_node_mastery(
    current_user: CurrentUser, session: DbSession
) -> list[KnowledgeMasteryRead]:
    rows = await session.scalars(
        select(UserKnowledgeMastery)
        .where(UserKnowledgeMastery.user_id == current_user.id)
        .order_by(UserKnowledgeMastery.last_practiced_at.desc().nulls_last())
    )
    return [KnowledgeMasteryRead.model_validate(row) for row in rows]


@router.get(
    "",
    response_model=ProfileOverviewResponse,
    summary="获取当前用户长期学习画像与学科掌握度总览",
)
async def get_my_profile(
    current_user: CurrentUser,
    session: DbSession,
) -> ProfileOverviewResponse:
    repo = UserRepository(session)
    profile = await repo.get_or_create_profile(current_user.id)
    total_nodes, practiced_nodes, subject_stats = await repo.get_mastery_stats(current_user.id)
    return ProfileOverviewResponse(
        user=UserRead.model_validate(current_user),
        profile=LearnerProfileRead.model_validate(profile),
        total_knowledge_nodes=total_nodes,
        practiced_knowledge_nodes=practiced_nodes,
        subject_stats=subject_stats,
    )


@router.patch(
    "",
    response_model=LearnerProfileRead,
    summary="更新目标岗位、每周可投入时长、学习目标与偏好设置",
)
async def update_my_profile(
    payload: LearnerProfileUpdate,
    current_user: CurrentUser,
    session: DbSession,
) -> LearnerProfileRead:
    repo = UserRepository(session)
    profile = await repo.get_or_create_profile(current_user.id)
    updates = payload.model_dump(exclude_unset=True)
    if updates:
        profile = await repo.update_profile(profile, updates)
    return LearnerProfileRead.model_validate(profile)


@router.post(
    "/resume",
    response_model=LearnerProfileRead,
    summary="解析简历文本并将结构化技术栈与项目经历存入长期画像",
)
async def upload_and_parse_resume(
    payload: ResumeParseRequest,
    current_user: CurrentUser,
    session: DbSession,
) -> LearnerProfileRead:
    parsed = await parse_resume_text(payload.resume_text)
    repo = UserRepository(session)
    profile = await repo.get_or_create_profile(current_user.id)
    profile = await repo.update_profile(profile, {"resume_parsed_json": parsed.model_dump()})
    return LearnerProfileRead.model_validate(profile)
