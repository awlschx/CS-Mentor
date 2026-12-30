import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.interview import InterviewSession
    from app.models.mastery import UserKnowledgeMastery
    from app.models.plan import LearningPlan
    from app.models.quiz import QuizAttempt


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    profile: Mapped["LearnerProfile"] = relationship(
        "LearnerProfile",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
    )
    masteries: Mapped[list["UserKnowledgeMastery"]] = relationship(
        "UserKnowledgeMastery",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    learning_plans: Mapped[list["LearningPlan"]] = relationship(
        "LearningPlan",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    quiz_attempts: Mapped[list["QuizAttempt"]] = relationship(
        "QuizAttempt",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    interview_sessions: Mapped[list["InterviewSession"]] = relationship(
        "InterviewSession",
        back_populates="user",
        cascade="all, delete-orphan",
    )


class LearnerProfile(TimestampMixin, Base):
    """用户长期学习画像：存储求职目标、每周可投入时长、薄弱点聚合摘要与偏好."""

    __tablename__ = "learner_profiles"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    target_role: Mapped[str] = mapped_column(
        String(100),
        default="Agent / 大模型应用开发工程师",
        nullable=False,
    )
    target_level: Mapped[str] = mapped_column(
        String(50),
        default="校招 / 实习冲刺",
        nullable=False,
    )
    weekly_hours: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    learning_goal: Mapped[str | None] = mapped_column(
        Text,
        default="夯实计算机四大件核心高频考点，系统掌握 RAG、LangGraph 编排与 Agent 工程落地",
        nullable=True,
    )
    focus_subjects: Mapped[list[str]] = mapped_column(
        JSONB,
        default=lambda: ["llm_agent", "database", "network", "os", "dsa"],
        nullable=False,
    )
    weakness_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    resume_parsed_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    preferences: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)

    user: Mapped["User"] = relationship("User", back_populates="profile")
