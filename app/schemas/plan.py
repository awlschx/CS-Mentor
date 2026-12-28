import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class LLMPlanItem(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    node_code: str = Field(min_length=1, max_length=120, description="知识树中的节点编码")
    week_number: int = Field(ge=1)
    estimated_hours: float = Field(gt=0, allow_inf_nan=False)
    target_mastery: float = Field(default=0.8, ge=0, le=1)
    reason: str = Field(min_length=1)
    learning_objectives: list[str] = Field(min_length=1)


class LLMPlanDraft(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    goal_summary: str = Field(min_length=1)
    items: list[LLMPlanItem] = Field(min_length=1, description="按学习顺序排列的计划项")

    @field_validator("items")
    @classmethod
    def validate_unique_nodes(cls, items: list[LLMPlanItem]) -> list[LLMPlanItem]:
        if len({item.node_code for item in items}) != len(items):
            raise ValueError("同一计划中的知识点编码不能重复")
        return items


class PlanCreateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    learning_goal: str | None = Field(default=None, min_length=1, max_length=1000)
    target_weeks: int = Field(default=4, ge=1)
    weekly_hours: int | None = Field(default=None, ge=1, le=120, description="省略时使用学习画像")


class PlanReviewRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    approved: bool
    feedback: str | None = Field(default=None, max_length=2000)


class PlanItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    knowledge_node_id: uuid.UUID
    order_index: int
    week_number: int
    estimated_hours: float
    target_mastery: float
    reason: str | None
    learning_objectives: list[str]
    status: str
    completed_at: datetime | None


class PlanRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    goal_summary: str | None
    target_weeks: int
    weekly_hours: int
    status: str
    version: int
    feedback_history: list[dict[str, Any]]
    confirmed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    items: list[PlanItemRead]
