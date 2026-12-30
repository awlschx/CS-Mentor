import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

QuestionType = Literal["single_choice", "short_answer", "scenario", "coding"]
NextActionType = Literal["advance", "review_concept", "retry_easier"]


class QuizOptionItem(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    key: str = Field(min_length=1, max_length=8, description="选项标识，如A，B，C，D")
    text: str = Field(min_length=1, description="选项具体内容")


class LLMGeneratedQuestion(BaseModel):
    """quiz出题器结构化输出契约"""

    model_config = ConfigDict(str_strip_whitespace=True)

    question_type: QuestionType = "short_answer"
    difficulty: int = Field(ge=1, le=5)
    question_text: str = Field(min_length=5, description="题干描述")
    options: list[QuizOptionItem] | None = Field(
        default=None,
        description="仅 single_choice 题型提供 4 个选项，简答/场景/代码题为 None",
    )
    reference_answer: str = Field(min_length=1, description="标准参考答案与解析")
    scoring_rubric: list[str] = Field(
        min_length=2,
        max_length=6,
        description="3~5 条可逐项核对的明确采分点",
    )


class LLMAnswerEvaluation(BaseModel):
    """Evaluator 判卷器结构化诊断契约."""

    model_config = ConfigDict(str_strip_whitespace=True)

    score: float = Field(ge=0, le=100, description="百分制综合得分 (0~100)")
    is_correct: bool = Field(description="回答是否达标（通常 score >= 60 为 True）")
    matched_points: list[str] = Field(default_factory=list, description="命中的采分点")
    missing_points: list[str] = Field(default_factory=list, description="遗漏的关键采分点")
    misconceptions: list[str] = Field(
        default_factory=list,
        description="暴露出的具体概念误区（无误区则为空列表）",
    )
    feedback: str = Field(min_length=1, description="针对性的导师点评与改进建议")
    next_action: NextActionType = Field(
        default="review_concept",
        description="下一步学习动作建议：advance(进阶) / review_concept(回看概念) / retry_easier(降难度重练)",
    )


class QuizGenerateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    knowledge_node_code: str = Field(min_length=1, max_length=120)
    question_type: QuestionType = "short_answer"
    difficulty: int | None = Field(
        default=None,
        ge=1,
        le=5,
        description="省略时根据用户当前知识点掌握度自适应匹配难度",
    )
    plan_item_id: uuid.UUID | None = None


class QuizSubmitRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    user_answer: str = Field(min_length=1, max_length=8000)
    plan_id: uuid.UUID | None = None
    time_spent_seconds: int | None = Field(default=None, ge=0)


class QuizQuestionPublicRead(BaseModel):
    """发卷视图（防作弊：隐藏 reference_answer 与 scoring_rubric）."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    knowledge_node_id: uuid.UUID
    plan_item_id: uuid.UUID | None
    question_type: str
    difficulty: int
    question_text: str
    options: list[QuizOptionItem] | None
    source_chunk_ids: list[str]
    created_at: datetime


class QuizEvaluationRead(BaseModel):
    """交卷诊断报告视图（包含评分明细、掌握度变化以及揭晓的标准答案）."""

    attempt_id: uuid.UUID
    question_id: uuid.UUID
    knowledge_node_id: uuid.UUID
    score: float
    is_correct: bool
    matched_points: list[str]
    missing_points: list[str]
    misconceptions: list[str]
    feedback: str
    next_action: str | None
    mastery_before: float
    mastery_after: float
    reference_answer: str
    scoring_rubric: list[str]
    created_at: datetime
