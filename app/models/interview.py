import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.knowledge import KnowledgeNode
    from app.models.user import User


class InterviewSession(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """一次模拟面试，通过 thread_id 关联 LangGraph 的断点。"""

    __tablename__ = "interview_sessions"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    thread_id: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    target_role: Mapped[str] = mapped_column(String(100), nullable=False)
    focus_subjects: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    max_turns: Mapped[int] = mapped_column(Integer, default=4, nullable=False)
    current_turn: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    current_difficulty: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), default="in_progress", index=True, nullable=False
    )
    # 保留开场时的简历，历史面评始终对应当时的内容。
    resume_snapshot_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    report_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped["User"] = relationship("User", back_populates="interview_sessions")
    turns: Mapped[list["InterviewTurn"]] = relationship(
        "InterviewTurn",
        back_populates="session",
        order_by="[InterviewTurn.turn_index, InterviewTurn.followup_depth]",
        cascade="all, delete-orphan",
    )


class InterviewTurn(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """一次问答，记录出题时的考点、候选人回答和面试官的内部评估。

    一轮对应一个考点：主问题 followup_depth=0，同轮追问依次为 1、2，追问不占用轮数。
    """

    __tablename__ = "interview_turns"

    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("interview_sessions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    turn_index: Mapped[int] = mapped_column(Integer, nullable=False)
    knowledge_node_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("knowledge_nodes.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    # 知识点改名或删除后，仍可按出题时的名称复盘。
    node_code: Mapped[str | None] = mapped_column(String(120), nullable=True)
    node_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    subject: Mapped[str | None] = mapped_column(String(50), nullable=True)
    difficulty: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    is_followup: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    followup_depth: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    # 保存本题的采分点 scoring_rubric 和简历锚点 resume_anchor。
    question_context: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    internal_eval_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )

    session: Mapped["InterviewSession"] = relationship("InterviewSession", back_populates="turns")
    knowledge_node: Mapped["KnowledgeNode | None"] = relationship("KnowledgeNode")

    __table_args__ = (
        UniqueConstraint(
            "session_id", "turn_index", "followup_depth", name="uq_interview_session_turn"
        ),
    )
