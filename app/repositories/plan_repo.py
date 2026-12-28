import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.knowledge import KnowledgeNode
from app.models.plan import LearningPlan, LearningPlanItem
from app.schemas.plan import LLMPlanDraft


class PlanRepository:
    """按用户读写学习计划及其明细。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_draft(
        self,
        *,
        user_id: uuid.UUID,
        thread_id: str,
        target_weeks: int,
        weekly_hours: int,
        draft: LLMPlanDraft,
    ) -> LearningPlan:
        plan = LearningPlan(
            user_id=user_id,
            thread_id=thread_id,
            target_weeks=target_weeks,
            weekly_hours=weekly_hours,
        )
        async with self._write():
            await self._apply_draft(plan, draft)
            self.session.add(plan)
        return plan

    async def get_by_id(self, plan_id: uuid.UUID, *, user_id: uuid.UUID) -> LearningPlan | None:
        stmt = (
            select(LearningPlan)
            .options(selectinload(LearningPlan.items))
            .where(LearningPlan.id == plan_id, LearningPlan.user_id == user_id)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_current(self, *, user_id: uuid.UUID) -> LearningPlan | None:
        stmt = (
            select(LearningPlan)
            .options(selectinload(LearningPlan.items))
            .where(LearningPlan.user_id == user_id, LearningPlan.status == "active")
            .order_by(
                LearningPlan.confirmed_at.desc().nulls_last(),
                LearningPlan.created_at.desc(),
                LearningPlan.id.desc(),
            )
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def revise_draft(
        self,
        plan_id: uuid.UUID,
        *,
        user_id: uuid.UUID,
        expected_version: int,
        draft: LLMPlanDraft,
        feedback: str | None = None,
    ) -> LearningPlan | None:
        """保存重排结果，草稿不存在或版本已变更时返回 None。"""
        async with self._write():
            plan = await self._get_draft_for_update(plan_id, user_id, expected_version)
            if plan is None:
                return None

            await self._apply_draft(plan, draft)
            plan.feedback_history = [
                *plan.feedback_history,
                {"version": plan.version, "feedback": feedback},
            ]
            plan.version += 1
            await self.session.flush()
            await self.session.refresh(plan, ["updated_at"])
        return plan

    async def activate(
        self, plan_id: uuid.UUID, *, user_id: uuid.UUID, expected_version: int
    ) -> LearningPlan | None:
        """确认当前版本的草稿，记录生效时间。"""
        async with self._write():
            plan = await self._get_draft_for_update(plan_id, user_id, expected_version)
            if plan is None:
                return None

            plan.status = "active"
            plan.confirmed_at = datetime.now(UTC)
            await self.session.flush()
            await self.session.refresh(plan, ["updated_at"])
        return plan

    async def _get_draft_for_update(
        self, plan_id: uuid.UUID, user_id: uuid.UUID, expected_version: int
    ) -> LearningPlan | None:
        stmt = (
            select(LearningPlan)
            .options(selectinload(LearningPlan.items))
            .where(
                LearningPlan.id == plan_id,
                LearningPlan.user_id == user_id,
                LearningPlan.status == "draft",
                LearningPlan.version == expected_version,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def _apply_draft(self, plan: LearningPlan, draft: LLMPlanDraft) -> None:
        if any(item.week_number > plan.target_weeks for item in draft.items):
            raise ValueError("计划项周次超出学习计划的总周数")

        codes = {item.node_code for item in draft.items}
        rows = await self.session.execute(
            select(KnowledgeNode.code, KnowledgeNode.id).where(KnowledgeNode.code.in_(codes))
        )
        node_ids = dict(rows.tuples().all())
        missing_codes = codes - node_ids.keys()
        if missing_codes:
            raise ValueError(f"知识点不存在：{', '.join(sorted(missing_codes))}")

        existing_items = {item.knowledge_node_id: item for item in plan.items}
        items: list[LearningPlanItem] = []
        for order_index, draft_item in enumerate(draft.items, start=1):
            node_id = node_ids[draft_item.node_code]
            item = existing_items.get(node_id)
            if item is None:
                item = LearningPlanItem(knowledge_node_id=node_id)
            item.order_index = order_index
            item.week_number = draft_item.week_number
            item.estimated_hours = draft_item.estimated_hours
            item.target_mastery = draft_item.target_mastery
            item.reason = draft_item.reason
            item.learning_objectives = list(draft_item.learning_objectives)
            items.append(item)

        plan.title = draft.title
        plan.goal_summary = draft.goal_summary
        plan.items = items

    @asynccontextmanager
    async def _write(self) -> AsyncIterator[None]:
        try:
            yield
            await self.session.commit()
        except BaseException:
            await self.session.rollback()
            raise
