import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.auth import UserRead


class LearnerProfileRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: uuid.UUID
    target_role: str
    target_level: str
    weekly_hours: int
    learning_goal: str | None
    focus_subjects: list[str]
    weakness_summary: str | None
    preferences: dict[str, Any]
    updated_at: datetime


class LearnerProfileUpdate(BaseModel):
    target_role: str | None = Field(default=None, max_length=100)
    target_level: str | None = Field(default=None, max_length=50)
    weekly_hours: int | None = Field(default=None, ge=1, le=120)
    learning_goal: str | None = Field(default=None, max_length=1000)
    focus_subjects: list[str] | None = None
    weakness_summary: str | None = Field(default=None, max_length=2000)
    preferences: dict[str, Any] | None = None


class SubjectMasteryStat(BaseModel):
    subject: str
    total_nodes: int
    practiced_nodes: int
    avg_mastery: float


class KnowledgeMasteryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    knowledge_node_id: uuid.UUID
    mastery_score: float
    confidence: float
    practice_count: int
    common_misconceptions: list[str]
    last_practiced_at: datetime | None
    next_review_at: datetime | None


class ProfileOverviewResponse(BaseModel):
    user: UserRead
    profile: LearnerProfileRead
    total_knowledge_nodes: int
    practiced_knowledge_nodes: int
    subject_stats: list[SubjectMasteryStat]
