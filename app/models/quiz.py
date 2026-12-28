import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import Boolean, Float, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.knowledge import KnowledgeNode
    from app.models.plan import LearningPlan, LearningPlanItem
    from app.models.user import User


class QuizQuestion(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """智能出题表 (Quiz)：保存结构化题干、采分点 Rubric 与 RAG 知识库证据切片溯源."""

    __tablename__ = "quiz_questions"

    knowledge_node_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("knowledge_nodes.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    plan_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("learning_plan_items.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    # 题型: single_choice / short_answer / scenario / coding
    question_type: Mapped[str] = mapped_column(
        String(32),
        default="short_answer",
        index=True,
        nullable=False,
    )
    difficulty: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    options: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    reference_answer: Mapped[str] = mapped_column(Text, nullable=False)
    scoring_rubric: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    source_chunk_ids: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)

    knowledge_node: Mapped["KnowledgeNode"] = relationship("KnowledgeNode")
    plan_item: Mapped["LearningPlanItem | None"] = relationship("LearningPlanItem")
    attempts: Mapped[list["QuizAttempt"]] = relationship(
        "QuizAttempt",
        back_populates="question",
        cascade="all, delete-orphan",
    )


class QuizAttempt(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """用户作答与结构化诊断记录表 (Evaluator)：记录得分、命中/遗漏点、概念误区与掌握度变化."""

    __tablename__ = "quiz_attempts"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    question_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("quiz_questions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    knowledge_node_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("knowledge_nodes.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("learning_plans.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    user_answer: Mapped[str] = mapped_column(Text, nullable=False)
    score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    is_correct: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    mastery_before: Mapped[float | None] = mapped_column(Float, nullable=True)
    mastery_after: Mapped[float | None] = mapped_column(Float, nullable=True)
    matched_points: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    missing_points: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    misconceptions: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    feedback: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # 后续建议动作: advance / review_concept / retry_easier
    next_action: Mapped[str | None] = mapped_column(String(64), nullable=True)
    time_spent_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    evaluation_raw: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)

    user: Mapped["User"] = relationship("User", back_populates="quiz_attempts")
    question: Mapped["QuizQuestion"] = relationship("QuizQuestion", back_populates="attempts")
    knowledge_node: Mapped["KnowledgeNode"] = relationship("KnowledgeNode")
    plan: Mapped["LearningPlan | None"] = relationship("LearningPlan")
