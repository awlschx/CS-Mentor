import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.mastery import UserKnowledgeMastery
from app.models.plan import LearningPlan, LearningPlanItem
from app.models.quiz import QuizAttempt, QuizQuestion
from app.schemas.quiz import LLMAnswerEvaluation, LLMGeneratedQuestion


class QuizRepository:
    """智能出题、作答诊断与知识掌握度账本数据访问层."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_mastery(
        self,
        *,
        user_id: uuid.UUID,
        knowledge_node_id: uuid.UUID,
    ) -> UserKnowledgeMastery | None:
        stmt = select(UserKnowledgeMastery).where(
            UserKnowledgeMastery.user_id == user_id,
            UserKnowledgeMastery.knowledge_node_id == knowledge_node_id,
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_user_plan_item(
        self,
        plan_item_id: uuid.UUID,
        *,
        user_id: uuid.UUID,
    ) -> LearningPlanItem | None:
        stmt = (
            select(LearningPlanItem)
            .join(LearningPlan, LearningPlan.id == LearningPlanItem.plan_id)
            .where(
                LearningPlanItem.id == plan_item_id,
                LearningPlan.user_id == user_id,
            )
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def create_question(
        self,
        *,
        knowledge_node_id: uuid.UUID,
        created_by_user_id: uuid.UUID | None,
        plan_item_id: uuid.UUID | None,
        draft: LLMGeneratedQuestion,
        source_chunk_ids: list[str],
        metadata_json: dict[str, Any] | None = None,
    ) -> QuizQuestion:
        options_payload = (
            [opt.model_dump() for opt in draft.options] if draft.options else None
        )
        question = QuizQuestion(
            knowledge_node_id=knowledge_node_id,
            created_by_user_id=created_by_user_id,
            plan_item_id=plan_item_id,
            question_type=draft.question_type,
            difficulty=draft.difficulty,
            question_text=draft.question_text,
            options=options_payload,
            reference_answer=draft.reference_answer,
            scoring_rubric=list(draft.scoring_rubric),
            source_chunk_ids=list(source_chunk_ids),
            metadata_json=metadata_json or {},
        )
        self.session.add(question)
        await self.session.commit()
        await self.session.refresh(question)
        return question

    async def get_question_by_id(self, question_id: uuid.UUID) -> QuizQuestion | None:
        stmt = (
            select(QuizQuestion)
            .options(
                selectinload(QuizQuestion.knowledge_node),
                selectinload(QuizQuestion.plan_item),
            )
            .where(QuizQuestion.id == question_id)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def save_attempt_and_update_mastery(
        self,
        *,
        user_id: uuid.UUID,
        question: QuizQuestion,
        user_answer: str,
        evaluation: LLMAnswerEvaluation,
        mastery_before: float,
        mastery_after: float,
        confidence_after: float,
        next_review_at: datetime,
        plan_id: uuid.UUID | None = None,
        time_spent_seconds: int | None = None,
    ) -> QuizAttempt:
        """在同一事务内原子写入作答诊断、更新掌握度账本，并同步关联计划项进度."""
        now = datetime.now(UTC)

        try:
            stmt = (
                select(UserKnowledgeMastery)
                .where(
                    UserKnowledgeMastery.user_id == user_id,
                    UserKnowledgeMastery.knowledge_node_id == question.knowledge_node_id,
                )
                .with_for_update()
            )
            mastery = (await self.session.execute(stmt)).scalar_one_or_none()
            if mastery is None:
                mastery = UserKnowledgeMastery(
                    user_id=user_id,
                    knowledge_node_id=question.knowledge_node_id,
                    practice_count=0,
                    correct_count=0,
                    common_misconceptions=[],
                )
                self.session.add(mastery)

            # 合并历史误区（去重并保留最近 8 条，供后续针对性出题与面试追问）
            merged_misconceptions = list(mastery.common_misconceptions or [])
            seen = {m.lower() for m in merged_misconceptions}
            for item in evaluation.misconceptions:
                cleaned = item.strip()
                if cleaned and cleaned.lower() not in seen:
                    seen.add(cleaned.lower())
                    merged_misconceptions.append(cleaned)

            mastery.mastery_score = mastery_after
            mastery.confidence = confidence_after
            mastery.practice_count = (mastery.practice_count or 0) + 1
            if evaluation.is_correct:
                mastery.correct_count = (mastery.correct_count or 0) + 1
            mastery.common_misconceptions = merged_misconceptions[-8:]
            mastery.last_practiced_at = now
            mastery.next_review_at = next_review_at

            resolved_plan_id = plan_id
            if question.plan_item is not None:
                if resolved_plan_id is None:
                    resolved_plan_id = question.plan_item.plan_id
                if mastery_after >= question.plan_item.target_mastery:
                    question.plan_item.status = "completed"
                    if question.plan_item.completed_at is None:
                        question.plan_item.completed_at = now
                elif question.plan_item.status == "pending":
                    question.plan_item.status = "in_progress"

            attempt = QuizAttempt(
                user_id=user_id,
                question_id=question.id,
                knowledge_node_id=question.knowledge_node_id,
                plan_id=resolved_plan_id,
                user_answer=user_answer,
                score=evaluation.score,
                is_correct=evaluation.is_correct,
                mastery_before=mastery_before,
                mastery_after=mastery_after,
                matched_points=list(evaluation.matched_points),
                missing_points=list(evaluation.missing_points),
                misconceptions=list(evaluation.misconceptions),
                feedback=evaluation.feedback,
                next_action=evaluation.next_action,
                time_spent_seconds=time_spent_seconds,
                evaluation_raw=evaluation.model_dump(),
            )
            self.session.add(attempt)
            await self.session.commit()
            await self.session.refresh(attempt)
            return attempt
        except BaseException:
            await self.session.rollback()
            raise
