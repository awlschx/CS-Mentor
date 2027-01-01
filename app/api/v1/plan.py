import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, status
from langgraph.types import Command

from app.agents.planner_graph import CandidateNodeInfo, PlannerState, get_planner_graph
from app.api.deps import CurrentUser, DbSession
from app.core.rate_limit import RateLimit, SessionBusyError, acquire_session_lock
from app.repositories.knowledge_repo import KnowledgeRepository
from app.repositories.plan_repo import PlanRepository
from app.repositories.user_repo import UserRepository
from app.schemas.plan import LLMPlanDraft, PlanCreateRequest, PlanRead, PlanReviewRequest

router = APIRouter(prefix="/plans", tags=["个性化学习计划 (Planner)"])

_DEFAULT_LEARNING_GOAL = "系统掌握计算机核心高频考点与 Agent 工程实战"


@router.post(
    "/generate",
    response_model=PlanRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[RateLimit("planner_ai")],
    summary="生成初版个性化学习计划草稿（触发 LangGraph interrupt 等待人工审核）",
)
async def generate_learning_plan(
    payload: PlanCreateRequest,
    current_user: CurrentUser,
    session: DbSession,
) -> PlanRead:
    # 1. 读取用户学习画像，补齐默认学习目标与每周可投入时长
    profile = await UserRepository(session).get_or_create_profile(current_user.id)
    learning_goal = payload.learning_goal or profile.learning_goal or _DEFAULT_LEARNING_GOAL
    weekly_hours = (
        payload.weekly_hours if payload.weekly_hours is not None else profile.weekly_hours
    )
    learner_profile: dict[str, Any] = {
        "target_role": profile.target_role,
        "target_level": profile.target_level,
        "weekly_hours": weekly_hours,
        "focus_subjects": profile.focus_subjects or [],
        "weakness_summary": profile.weakness_summary,
        "preferences": profile.preferences or {},
    }

    # 2. 查询候选知识点清单及前置依赖关系
    nodes, prereq_map = await KnowledgeRepository(session).list_nodes_and_prereqs()
    if not nodes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="知识库尚未初始化知识点，请先调用 /api/v1/knowledge/seed 导入种子知识树",
        )

    candidate_nodes: list[CandidateNodeInfo] = [
        {
            "code": node.code,
            "name": node.name,
            "subject": node.subject,
            "difficulty": node.difficulty,
            "prerequisites": sorted(prereq_map.get(node.id, [])),
        }
        for node in nodes
    ]

    # 3. 生成唯一 thread_id，驱动 Planner 状态图运行至 human_review 的 interrupt 挂起点
    thread_id = f"plan_{uuid.uuid4().hex}"
    initial_state: PlannerState = {
        "learning_goal": learning_goal,
        "target_weeks": payload.target_weeks,
        "weekly_hours": weekly_hours,
        "learner_profile": learner_profile,
        "candidate_nodes": candidate_nodes,
        "version": 1,
        "approved": False,
        "feedback": None,
        "feedback_history": [],
    }
    result = await get_planner_graph().ainvoke(
        initial_state,
        {"configurable": {"thread_id": thread_id}},
    )

    # 4. 校验状态图产出的结构化草稿并写入业务表（status="draft"）
    raw_draft = result.get("draft_plan")
    if not raw_draft:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="学习计划生成失败：状态图未返回有效草稿",
        )
    draft = LLMPlanDraft.model_validate(raw_draft)

    try:
        plan = await PlanRepository(session).create_draft(
            user_id=current_user.id,
            thread_id=thread_id,
            target_weeks=payload.target_weeks,
            weekly_hours=weekly_hours,
            draft=draft,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return PlanRead.model_validate(plan)


@router.get(
    "/current",
    response_model=PlanRead,
    summary="获取当前用户最新已确认生效的学习计划",
)
async def get_current_learning_plan(
    current_user: CurrentUser,
    session: DbSession,
) -> PlanRead:
    plan = await PlanRepository(session).get_current(user_id=current_user.id)
    if plan is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="当前暂无已生效的学习计划，请先生成并确认学习计划",
        )
    return PlanRead.model_validate(plan)


@router.post(
    "/{plan_id}/review",
    response_model=PlanRead,
    dependencies=[RateLimit("planner_ai")],
    summary="人工审核学习计划草稿（HITL：确认生效或附修改意见打回重排）",
)
async def review_learning_plan(
    plan_id: uuid.UUID,
    payload: PlanReviewRequest,
    current_user: CurrentUser,
    session: DbSession,
) -> PlanRead:
    try:
        async with acquire_session_lock(f"plan:{plan_id}"):
            return await _review_learning_plan_locked(
                plan_id=plan_id,
                payload=payload,
                current_user=current_user,
                session=session,
            )
    except SessionBusyError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc


async def _review_learning_plan_locked(
    plan_id: uuid.UUID,
    payload: PlanReviewRequest,
    current_user: CurrentUser,
    session: DbSession,
) -> PlanRead:
    plan_repo = PlanRepository(session)
    plan = await plan_repo.get_by_id(plan_id, user_id=current_user.id)
    if plan is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="学习计划不存在",
        )
    if plan.status != "draft" or not plan.thread_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该学习计划已确认生效或处于不可审核状态",
        )

    expected_version = plan.version
    graph = get_planner_graph()
    config = {"configurable": {"thread_id": plan.thread_id}}

    snapshot = await graph.aget_state(config)
    if not snapshot.next:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该学习计划对应的状态图没有待恢复的审核挂起点",
        )

    result = await graph.ainvoke(
        Command(
            resume={
                "approved": payload.approved,
                "feedback": payload.feedback,
            }
        ),
        config,
    )

    if payload.approved:
        updated_plan = await plan_repo.activate(
            plan.id,
            user_id=current_user.id,
            expected_version=expected_version,
        )
    else:
        raw_draft = result.get("draft_plan")
        if not raw_draft:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="学习计划重排失败：状态图未返回有效草稿",
            )
        draft = LLMPlanDraft.model_validate(raw_draft)
        try:
            updated_plan = await plan_repo.revise_draft(
                plan.id,
                user_id=current_user.id,
                expected_version=expected_version,
                draft=draft,
                feedback=payload.feedback,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

    if updated_plan is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="学习计划状态或版本已变更，请刷新后重试",
        )

    return PlanRead.model_validate(updated_plan)
