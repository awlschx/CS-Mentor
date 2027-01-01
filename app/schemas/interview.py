import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AliasChoices, AliasPath, BaseModel, ConfigDict, Field, StringConstraints

NonBlankText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
InterviewScore = Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)]


class InterviewTurnPublicRead(BaseModel):
    """学生在面试进行中可见的一轮对话。"""

    # 复盘视图继承本类，转回公开视图时需要按公开字段重新校验。
    model_config = ConfigDict(from_attributes=True, revalidate_instances="subclass-instances")

    turn_index: int
    question: str
    is_followup: bool
    answer: str | None


class InterviewSessionPublicRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: str
    current_turn: int
    max_turns: int
    turns: list[InterviewTurnPublicRead]


class InterviewAnswerRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    answer: str = Field(min_length=1, max_length=4000)


class InterviewTranscriptionRead(BaseModel):
    """模拟面试录音转写结果。"""

    text: NonBlankText
    raw_text: str | None = Field(
        default=None,
        description="语音模型原始转写文本（仅在触发技术术语后处理纠错时返回对照）",
    )
    post_corrected: bool = Field(
        default=False,
        description="是否经过上下文技术术语纠错且通过防作弊长度护栏",
    )
    model: str
    latency_ms: float


class InterviewStartRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    target_role: str = Field(min_length=1, max_length=100)
    focus_subjects: list[str] = Field(default_factory=list)
    max_turns: int = Field(default=4, ge=1)


class LLMInterviewQuestion(BaseModel):
    """面试官生成的题目，采分点和简历依据保存在本轮的 question_context。"""

    question: NonBlankText
    scoring_rubric: list[NonBlankText] = Field(min_length=1, description="可逐项核对的采分点")
    resume_anchor: NonBlankText | None = Field(default=None, description="本题参考的简历经历")


class LLMInterviewEvaluation(BaseModel):
    """对已提交回答的诊断，保存在本轮的 internal_eval_json，面试结束后可揭晓。"""

    score: InterviewScore
    matched_points: list[NonBlankText] = Field(default_factory=list)
    missing_points: list[NonBlankText] = Field(default_factory=list)
    misconceptions: list[NonBlankText] = Field(default_factory=list)
    feedback: NonBlankText = Field(description="结合候选人的实际回答给出具体点评")
    followup_reason: NonBlankText | None = Field(
        default=None, description="建议继续追问的具体疑点，回答充分时为 null"
    )


class InterviewDimensionScore(BaseModel):
    name: NonBlankText = Field(description="评分维度，如准确性、回答深度")
    score: InterviewScore


class InterviewReviewTask(BaseModel):
    title: NonBlankText
    suggestion: NonBlankText = Field(description="学生可以执行的具体复习动作")
    node_code: NonBlankText | None = Field(default=None, description="可跳转复习的知识点编码")


class LLMInterviewReport(BaseModel):
    """面试结束时生成的汇总，保存在会话的 report_json。"""

    summary: NonBlankText
    overall_score: InterviewScore | None = Field(description="整场百分制总分，无作答时为 null")
    dimension_scores: list[InterviewDimensionScore] = Field(description="有作答依据的各维度评分")
    review_tasks: list[InterviewReviewTask] = Field(default_factory=list)


class InterviewTurnReviewRead(InterviewTurnPublicRead):
    """逐轮复盘，读取出题时的考点快照和当轮诊断。"""

    node_code: str | None = None
    node_name: str | None = None
    subject: str | None = None
    difficulty: int
    scoring_rubric: list[str] = Field(
        default_factory=list,
        validation_alias=AliasChoices(
            "scoring_rubric", AliasPath("question_context", "scoring_rubric")
        ),
    )
    evaluation: LLMInterviewEvaluation | None = Field(
        default=None, validation_alias=AliasChoices("evaluation", "internal_eval_json")
    )


class InterviewReportRead(BaseModel):
    """已完成会话的报告，汇总来自会话，逐轮复盘来自实际问答记录。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    target_role: str
    status: Literal["completed"]
    completed_at: datetime
    report: LLMInterviewReport = Field(validation_alias=AliasChoices("report", "report_json"))
    turns: list[InterviewTurnReviewRead]
