from typing import Annotated

from fastapi import APIRouter, File, HTTPException, UploadFile, status
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.core.rate_limit import RateLimit
from app.models.knowledge import KnowledgeNode
from app.models.mastery import UserKnowledgeMastery
from app.repositories.user_repo import UserRepository
from app.schemas.auth import UserRead
from app.schemas.profile import (
    KnowledgeMasteryRead,
    LearnerProfileRead,
    LearnerProfileUpdate,
    ProfileOverviewResponse,
    ResumeParseRequest,
    SkillGapReport,
    SkillGapRequest,
)
from app.services.resume_service import (
    MAX_RESUME_FILE_BYTES,
    ResumeFileValidationError,
    analyze_jd_skill_gap,
    extract_text_from_resume_file,
    parse_resume_text,
)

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
    dependencies=[RateLimit("resume_ai")],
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


@router.post(
    "/resume/file",
    response_model=LearnerProfileRead,
    dependencies=[RateLimit("resume_ai")],
    summary="上传 PDF / Markdown / TXT 简历文件，提取文本并结构化存入长期画像",
)
async def upload_and_parse_resume_file(
    current_user: CurrentUser,
    session: DbSession,
    file: Annotated[
        UploadFile,
        File(description="文字版 PDF、Markdown (.md) 或纯文本 (.txt) 简历文件（≤5MB）"),
    ],
) -> LearnerProfileRead:
    file_bytes = await file.read(MAX_RESUME_FILE_BYTES + 1)
    try:
        resume_text = extract_text_from_resume_file(
            file_bytes=file_bytes,
            filename=file.filename,
            content_type=file.content_type,
        )
    except ResumeFileValidationError as exc:
        code = (
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
            if len(file_bytes) > MAX_RESUME_FILE_BYTES
            else status.HTTP_400_BAD_REQUEST
        )
        raise HTTPException(status_code=code, detail=str(exc)) from exc

    parsed = await parse_resume_text(resume_text)
    repo = UserRepository(session)
    profile = await repo.get_or_create_profile(current_user.id)
    profile = await repo.update_profile(profile, {"resume_parsed_json": parsed.model_dump()})
    return LearnerProfileRead.model_validate(profile)


@router.post(
    "/skill-gap",
    response_model=SkillGapReport,
    dependencies=[RateLimit("resume_ai")],
    summary="对比目标岗位 JD、已解析简历与历史知识掌握度账本，生成能力缺口诊断与复习路径",
)
async def diagnose_jd_skill_gap(
    payload: SkillGapRequest,
    current_user: CurrentUser,
    session: DbSession,
) -> SkillGapReport:
    repo = UserRepository(session)
    profile = await repo.get_or_create_profile(current_user.id)
    effective_role = (payload.target_role or profile.target_role or "计算机技术岗位").strip()

    stmt = (
        select(KnowledgeNode, UserKnowledgeMastery)
        .outerjoin(
            UserKnowledgeMastery,
            (UserKnowledgeMastery.knowledge_node_id == KnowledgeNode.id)
            & (UserKnowledgeMastery.user_id == current_user.id),
        )
        .order_by(KnowledgeNode.subject, KnowledgeNode.code)
    )
    rows = list((await session.execute(stmt)).all())
    nodes_with_mastery = [
        {
            "code": node.code,
            "name": node.name,
            "subject": node.subject,
            "difficulty": int(node.difficulty),
            "importance_weight": float(node.importance_weight or 1.0),
            "key_concepts": list(node.key_concepts or []),
            "is_root": node.parent_id is None or node.code.endswith(".root"),
            "mastery_score": float(mastery.mastery_score) if mastery is not None else 0.0,
            "practiced": mastery is not None and int(mastery.practice_count or 0) > 0,
            "common_misconceptions": (
                list(mastery.common_misconceptions or []) if mastery is not None else []
            ),
        }
        for node, mastery in rows
    ]

    resume_json = (
        profile.resume_parsed_json if isinstance(profile.resume_parsed_json, dict) else None
    )
    return await analyze_jd_skill_gap(
        job_description=payload.job_description,
        target_role=effective_role,
        resume_json=resume_json,
        nodes_with_mastery=nodes_with_mastery,
    )
