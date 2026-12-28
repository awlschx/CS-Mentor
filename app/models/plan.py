import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.knowledge import KnowledgeNode
    from app.models.user import User


class LearningPlan(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """个性化学习计划主表：绑定 LangGraph thread_id，支撑 HITL 人工确认与多轮修订."""

    __tablename__ = "learning_plans"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    thread_id: Mapped[str | None] = mapped_column(
        String(128),
        unique=True,
        index=True,
        nullable=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    goal_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    target_weeks: Mapped[int] = mapped_column(Integer, default=4, nullable=False)
    weekly_hours: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    # 状态流转: draft (待人工确认/调整中) -> active (已确认生效) -> completed / archived
    status: Mapped[str] = mapped_column(String(32), default="draft", index=True, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    feedback_history: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        default=list,
        nullable=False,
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped["User"] = relationship("User", back_populates="learning_plans")
    items: Mapped[list["LearningPlanItem"]] = relationship(
        "LearningPlanItem",
        back_populates="plan",
        order_by="LearningPlanItem.order_index",
        cascade="all, delete-orphan",
    )


class LearningPlanItem(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """学习计划节点明细表：按前置依赖 DAG 拓扑排序后的具体学习任务项."""

    __tablename__ = "learning_plan_items"

    plan_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("learning_plans.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    knowledge_node_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("knowledge_nodes.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    order_index: Mapped[int] = mapped_column(Integer, nullable=False)
    week_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    estimated_hours: Mapped[float] = mapped_column(Float, default=2.0, nullable=False)
    target_mastery: Mapped[float] = mapped_column(Float, default=0.8, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    learning_objectives: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    # 状态流转: pending -> in_progress -> completed / skipped
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    plan: Mapped["LearningPlan"] = relationship("LearningPlan", back_populates="items")
    knowledge_node: Mapped["KnowledgeNode"] = relationship("KnowledgeNode")

    __table_args__ = (
        UniqueConstraint("plan_id", "knowledge_node_id", name="uq_plan_item_node"),
    )
