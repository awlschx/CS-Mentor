import uuid
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.agents.interview_graph import (
    InterviewState,
    InterviewTopicInfo,
    InterviewTurnRecord,
)
from app.models.interview import InterviewSession, InterviewTurn
from app.models.knowledge import KnowledgeNode
from app.models.mastery import UserKnowledgeMastery
from app.schemas.interview import LLMInterviewReport
from app.services.quiz_service import compute_mastery_update


def _parse_optional_uuid(raw: str | None) -> uuid.UUID | None:
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw))
    except (ValueError, TypeError):
        return None


def _build_question_context(turn_rec: InterviewTurnRecord) -> dict[str, Any]:
    ctx: dict[str, Any] = {
        "scoring_rubric": list(turn_rec.get("scoring_rubric") or []),
    }
    if turn_rec.get("resume_anchor"):
        ctx["resume_anchor"] = turn_rec["resume_anchor"]
    return ctx


class InterviewRepository:
    """模拟面试会话、问答轮次持久化与结场掌握度回写仓储层。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_candidate_topics(
        self,
        *,
        user_id: uuid.UUID,
        focus_subjects: list[str],
    ) -> list[InterviewTopicInfo]:
        """结合学科范围与用户当前掌握度账本，优先挑选薄弱或存在历史误区的候选考点。"""
        base_stmt = select(KnowledgeNode, UserKnowledgeMastery).outerjoin(
            UserKnowledgeMastery,
            (UserKnowledgeMastery.knowledge_node_id == KnowledgeNode.id)
            & (UserKnowledgeMastery.user_id == user_id),
        )
        cleaned_subjects = [s.strip() for s in focus_subjects if s and s.strip()]
        rows = []
        if cleaned_subjects:
            filtered_stmt = base_stmt.where(KnowledgeNode.subject.in_(cleaned_subjects))
            rows = list((await self.session.execute(filtered_stmt)).all())
        if not rows:
            rows = list((await self.session.execute(base_stmt)).all())

        scored_rows: list[tuple[tuple[float, int, float, str], InterviewTopicInfo]] = []
        for node, mastery in rows:
            misconceptions = (
                list(mastery.common_misconceptions or []) if mastery is not None else []
            )
            effective_mastery = float(mastery.mastery_score) if mastery is not None else 0.45
            sort_key = (
                -len(misconceptions),
                effective_mastery,
                -float(node.importance_weight or 1.0),
                node.code,
            )
            topic: InterviewTopicInfo = {
                "node_id": str(node.id),
                "code": node.code,
                "name": node.name,
                "subject": node.subject,
                "difficulty": int(node.difficulty),
                "key_concepts": list(node.key_concepts or []),
                "evidence_snippet": node.description or "",
                "common_misconceptions": misconceptions,
            }
            scored_rows.append((sort_key, topic))

        scored_rows.sort(key=lambda pair: pair[0])
        return [topic for _, topic in scored_rows]

    async def create_session_with_opening_turn(
        self,
        *,
        user_id: uuid.UUID,
        thread_id: str,
        target_role: str,
        focus_subjects: list[str],
        max_turns: int,
        current_turn: int,
        current_difficulty: int,
        resume_snapshot_json: dict[str, Any] | None,
        opening_turn: InterviewTurnRecord,
    ) -> InterviewSession:
        interview_session = InterviewSession(
            user_id=user_id,
            thread_id=thread_id,
            target_role=target_role,
            focus_subjects=list(focus_subjects),
            max_turns=max_turns,
            current_turn=current_turn,
            current_difficulty=current_difficulty,
            status="in_progress",
            resume_snapshot_json=resume_snapshot_json,
            turns=[
                InterviewTurn(
                    turn_index=opening_turn["turn_index"],
                    followup_depth=opening_turn["followup_depth"],
                    is_followup=opening_turn["is_followup"],
                    knowledge_node_id=_parse_optional_uuid(opening_turn.get("node_id")),
                    node_code=opening_turn.get("node_code"),
                    node_name=opening_turn.get("node_name"),
                    subject=opening_turn.get("subject"),
                    difficulty=opening_turn["difficulty"],
                    question=opening_turn["question"],
                    question_context=_build_question_context(opening_turn),
                    answer=None,
                    internal_eval_json=None,
                )
            ],
        )
        async with self._write():
            self.session.add(interview_session)
            await self.session.flush()
            session_id = interview_session.id

        reloaded = await self.get_by_id(session_id, user_id=user_id)
        assert reloaded is not None
        return reloaded

    async def list_by_user(
        self,
        *,
        user_id: uuid.UUID,
        limit: int = 20,
    ) -> list[InterviewSession]:
        stmt = (
            select(InterviewSession)
            .options(selectinload(InterviewSession.turns))
            .where(InterviewSession.user_id == user_id)
            .order_by(InterviewSession.updated_at.desc(), InterviewSession.created_at.desc())
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def get_by_id(
        self,
        session_id: uuid.UUID,
        *,
        user_id: uuid.UUID,
    ) -> InterviewSession | None:
        stmt = (
            select(InterviewSession)
            .options(selectinload(InterviewSession.turns))
            .where(
                InterviewSession.id == session_id,
                InterviewSession.user_id == user_id,
            )
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def sync_from_graph_state(
        self,
        session_id: uuid.UUID,
        *,
        user_id: uuid.UUID,
        graph_state: InterviewState,
        completed: bool,
    ) -> InterviewSession | None:
        """将状态图推进后的问答、评分与结场报告原子同步到业务表，并在结场时回写知识掌握度。"""
        now = datetime.now(UTC)
        async with self._write():
            stmt = (
                select(InterviewSession)
                .options(selectinload(InterviewSession.turns))
                .where(
                    InterviewSession.id == session_id,
                    InterviewSession.user_id == user_id,
                    InterviewSession.status == "in_progress",
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            interview_session = (await self.session.execute(stmt)).scalar_one_or_none()
            if interview_session is None:
                return None

            interview_session.current_turn = int(
                graph_state.get("current_turn", interview_session.current_turn)
            )
            interview_session.current_difficulty = int(
                graph_state.get("current_difficulty", interview_session.current_difficulty)
            )

            existing_by_key = {(t.turn_index, t.followup_depth): t for t in interview_session.turns}
            state_turns = list(graph_state.get("turns") or [])
            for turn_rec in state_turns:
                key = (int(turn_rec["turn_index"]), int(turn_rec["followup_depth"]))
                db_turn = existing_by_key.get(key)
                if db_turn is None:
                    ans = turn_rec.get("answer")
                    db_turn = InterviewTurn(
                        turn_index=key[0],
                        followup_depth=key[1],
                        is_followup=bool(turn_rec["is_followup"]),
                        knowledge_node_id=_parse_optional_uuid(turn_rec.get("node_id")),
                        node_code=turn_rec.get("node_code"),
                        node_name=turn_rec.get("node_name"),
                        subject=turn_rec.get("subject"),
                        difficulty=int(turn_rec["difficulty"]),
                        question=turn_rec["question"],
                        question_context=_build_question_context(turn_rec),
                        answer=ans,
                        answered_at=now if ans else None,
                        internal_eval_json=turn_rec.get("evaluation"),
                    )
                    interview_session.turns.append(db_turn)
                    existing_by_key[key] = db_turn
                else:
                    if turn_rec.get("answer") and db_turn.answer is None:
                        db_turn.answer = turn_rec["answer"]
                        db_turn.answered_at = now
                    if turn_rec.get("evaluation") is not None:
                        db_turn.internal_eval_json = turn_rec["evaluation"]

            if completed:
                raw_report = graph_state.get("report")
                if not raw_report:
                    raise ValueError("状态图已结束但未产出结场报告 report")
                validated_report = LLMInterviewReport.model_validate(raw_report)
                interview_session.status = "completed"
                interview_session.report_json = validated_report.model_dump()
                interview_session.completed_at = now
                await self._sync_mastery_from_turns(
                    user_id=user_id,
                    turns=state_turns,
                    now=now,
                )

            await self.session.flush()

        return await self.get_by_id(session_id, user_id=user_id)

    async def _sync_mastery_from_turns(
        self,
        *,
        user_id: uuid.UUID,
        turns: list[InterviewTurnRecord],
        now: datetime,
    ) -> None:
        """按考点聚合本场已作答轮次的平均得分与认知误区，回写 UserKnowledgeMastery。"""
        grouped_scores: dict[uuid.UUID, list[float]] = defaultdict(list)
        grouped_diffs: dict[uuid.UUID, list[int]] = defaultdict(list)
        grouped_misconceptions: dict[uuid.UUID, list[str]] = defaultdict(list)

        for turn in turns:
            eval_data = turn.get("evaluation")
            node_uuid = _parse_optional_uuid(turn.get("node_id"))
            if not turn.get("answer") or not eval_data or node_uuid is None:
                continue
            grouped_scores[node_uuid].append(float(eval_data["score"]))
            grouped_diffs[node_uuid].append(int(turn.get("difficulty", 3)))
            for item in eval_data.get("misconceptions") or []:
                if isinstance(item, str) and item.strip():
                    grouped_misconceptions[node_uuid].append(item.strip())

        for node_uuid, scores in grouped_scores.items():
            avg_score = sum(scores) / len(scores)
            avg_diff = round(sum(grouped_diffs[node_uuid]) / len(grouped_diffs[node_uuid]))

            stmt = (
                select(UserKnowledgeMastery)
                .where(
                    UserKnowledgeMastery.user_id == user_id,
                    UserKnowledgeMastery.knowledge_node_id == node_uuid,
                )
                .with_for_update()
            )
            mastery = (await self.session.execute(stmt)).scalar_one_or_none()
            if mastery is None:
                mastery = UserKnowledgeMastery(
                    user_id=user_id,
                    knowledge_node_id=node_uuid,
                    mastery_score=0.0,
                    confidence=0.0,
                    practice_count=0,
                    correct_count=0,
                    common_misconceptions=[],
                )
                self.session.add(mastery)

            practice_before = int(mastery.practice_count or 0)
            mastery_after, confidence_after, next_review_at = compute_mastery_update(
                mastery_before=float(mastery.mastery_score or 0.0),
                practice_count=practice_before,
                score=avg_score,
                difficulty=avg_diff,
            )

            merged = list(mastery.common_misconceptions or [])
            seen = {m.lower() for m in merged}
            for item in grouped_misconceptions[node_uuid]:
                if item.lower() not in seen:
                    seen.add(item.lower())
                    merged.append(item)

            mastery.mastery_score = mastery_after
            mastery.confidence = confidence_after
            mastery.practice_count = practice_before + 1
            if avg_score >= 60.0:
                mastery.correct_count = int(mastery.correct_count or 0) + 1
            mastery.common_misconceptions = merged[-8:]
            mastery.last_practiced_at = now
            mastery.next_review_at = next_review_at

    @asynccontextmanager
    async def _write(self) -> AsyncIterator[None]:
        try:
            yield
            await self.session.commit()
        except BaseException:
            await self.session.rollback()
            raise
