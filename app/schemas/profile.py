import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.auth import UserRead


class ResumeProjectItem(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=150, description="项目或实习经历名称")
    role: str | None = Field(default=None, max_length=100, description="担任角色")
    tech_stack: list[str] = Field(default_factory=list, description="该项目涉及的核心技术词")
    summary: str = Field(min_length=1, max_length=600, description="核心工作内容与技术亮点")


class ParsedResume(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    summary: str = Field(min_length=1, max_length=600, description="候选人技术背景整体摘要")
    tech_stack: list[str] = Field(default_factory=list, description="去重后的核心技术栈")
    projects: list[ResumeProjectItem] = Field(
        default_factory=list, description="结构化项目经历列表"
    )


class ResumeParseRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    resume_text: str = Field(
        min_length=10,
        max_length=15000,
        description="候选人粘贴的简历纯文本或 Markdown 内容",
    )


class LearnerProfileRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: uuid.UUID
    target_role: str
    target_level: str
    weekly_hours: int
    learning_goal: str | None
    focus_subjects: list[str]
    weakness_summary: str | None
    resume_parsed_json: dict[str, Any] | None = None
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
