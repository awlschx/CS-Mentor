import copy
import uuid
from typing import Any

from langgraph.types import Command
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.interview_graph import InterviewState, get_interview_graph
from app.repositories.interview_repo import InterviewRepository
from app.repositories.user_repo import UserRepository
from app.schemas.interview import (
    InterviewAnswerRequest,
    InterviewReportRead,
    InterviewSessionPublicRead,
    InterviewStartRequest,
)


class InterviewNotFoundError(LookupError):
    """目标模拟面试会话不存在或不属于当前用户。"""


class InterviewStateConflictError(RuntimeError):
    """模拟面试当前状态不允许执行该操作（例如向已结束会话提交回答，或提前查看未完成报告）。"""


class InterviewService:
    """模拟面试领域服务：协调长期画像快照、InterviewGraph 状态机推进与数据库事务同步。"""

    def __init__(self, session: AsyncSession, graph: Any | None = None) -> None:
        self.session = session
        self.user_repo = UserRepository(session)
        self.interview_repo = InterviewRepository(session)
        self._graph = graph

    @property
    def graph(self) -> Any:
        return self._graph if self._graph is not None else get_interview_graph()

    async def start_session(
        self,
        *,
        user_id: uuid.UUID,
        req: InterviewStartRequest,
    ) -> InterviewSessionPublicRead:
        profile = await self.user_repo.get_or_create_profile(user_id)
        focus_subjects = list(req.focus_subjects) or list(profile.focus_subjects or [])
        resume_snapshot = (
            copy.deepcopy(profile.resume_parsed_json)
            if isinstance(profile.resume_parsed_json, dict)
            else None
        )
        candidate_topics = await self.interview_repo.list_candidate_topics(
            user_id=user_id,
            focus_subjects=focus_subjects,
        )

        thread_id = f"interview_{uuid.uuid4().hex}"
        initial_state: InterviewState = {
            "target_role": req.target_role,
            "max_turns": req.max_turns,
            "current_turn": 1,
            "current_difficulty": 3,
            "followup_depth": 0,
            "followup_reason": None,
            "resume_snapshot": resume_snapshot,
            "candidate_topics": candidate_topics,
            "turns": [],
            "early_exit": False,
            "report": None,
        }
        result = await self.graph.ainvoke(
            initial_state,
            {"configurable": {"thread_id": thread_id}},
        )
        turns = list(result.get("turns") or [])
        if not turns:
            raise RuntimeError("模拟面试开场失败：状态图未生成首道面试题")

        created = await self.interview_repo.create_session_with_opening_turn(
            user_id=user_id,
            thread_id=thread_id,
            target_role=req.target_role,
            focus_subjects=focus_subjects,
            max_turns=req.max_turns,
            current_turn=int(result.get("current_turn", 1)),
            current_difficulty=int(result.get("current_difficulty", 3)),
            resume_snapshot_json=resume_snapshot,
            opening_turn=turns[-1],
        )
        return InterviewSessionPublicRead.model_validate(created)

    async def list_sessions(
        self,
        *,
        user_id: uuid.UUID,
    ) -> list[InterviewSessionPublicRead]:
        sessions = await self.interview_repo.list_by_user(user_id=user_id)
        return [InterviewSessionPublicRead.model_validate(item) for item in sessions]

    async def get_session(
        self,
        *,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
    ) -> InterviewSessionPublicRead:
        interview_session = await self.interview_repo.get_by_id(session_id, user_id=user_id)
        if interview_session is None:
            raise InterviewNotFoundError("模拟面试会话不存在")
        return InterviewSessionPublicRead.model_validate(interview_session)

    async def submit_answer(
        self,
        *,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        req: InterviewAnswerRequest,
    ) -> InterviewSessionPublicRead:
        interview_session = await self.interview_repo.get_by_id(session_id, user_id=user_id)
        if interview_session is None:
            raise InterviewNotFoundError("模拟面试会话不存在")
        if interview_session.status != "in_progress":
            raise InterviewStateConflictError("该场模拟面试已结束，不能继续提交回答")

        config = {"configurable": {"thread_id": interview_session.thread_id}}
        snapshot = await self.graph.aget_state(config)
        if not snapshot.next:
            raise InterviewStateConflictError("该场模拟面试没有待恢复的作答挂起点")

        result = await self.graph.ainvoke(
            Command(resume={"answer": req.answer}),
            config,
        )
        after_snapshot = await self.graph.aget_state(config)
        completed = not bool(after_snapshot.next)

        updated = await self.interview_repo.sync_from_graph_state(
            interview_session.id,
            user_id=user_id,
            graph_state=result,
            completed=completed,
        )
        if updated is None:
            raise InterviewStateConflictError("模拟面试状态已变更，请刷新后重试")
        return InterviewSessionPublicRead.model_validate(updated)

    async def finish_session(
        self,
        *,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
    ) -> InterviewReportRead:
        interview_session = await self.interview_repo.get_by_id(session_id, user_id=user_id)
        if interview_session is None:
            raise InterviewNotFoundError("模拟面试会话不存在")
        if interview_session.status != "in_progress":
            raise InterviewStateConflictError("该场模拟面试已结束，请直接查询面评报告")

        config = {"configurable": {"thread_id": interview_session.thread_id}}
        snapshot = await self.graph.aget_state(config)
        if not snapshot.next:
            raise InterviewStateConflictError("该场模拟面试没有待恢复的挂起点")

        result = await self.graph.ainvoke(
            Command(resume={"early_exit": True}),
            config,
        )
        updated = await self.interview_repo.sync_from_graph_state(
            interview_session.id,
            user_id=user_id,
            graph_state=result,
            completed=True,
        )
        if updated is None:
            raise InterviewStateConflictError("模拟面试状态已变更，请刷新后重试")
        return InterviewReportRead.model_validate(updated)

    async def get_report(
        self,
        *,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
    ) -> InterviewReportRead:
        interview_session = await self.interview_repo.get_by_id(session_id, user_id=user_id)
        if interview_session is None:
            raise InterviewNotFoundError("模拟面试会话不存在")
        if interview_session.status != "completed" or interview_session.report_json is None:
            raise InterviewStateConflictError("模拟面试尚未结束，结场后方可查看完整面评报告")
        return InterviewReportRead.model_validate(interview_session)
