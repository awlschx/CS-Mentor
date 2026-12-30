import uuid
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.models import InterviewSession, InterviewTurn
from app.schemas.interview import (
    InterviewReportRead,
    InterviewSessionPublicRead,
    InterviewTurnPublicRead,
    LLMInterviewEvaluation,
    LLMInterviewQuestion,
    LLMInterviewReport,
)


def test_public_transcript_and_completed_report_for_the_same_session() -> None:
    question = LLMInterviewQuestion(
        question=" 如何判断查询是否使用索引？ ",
        scoring_rubric=[" 检查执行计划 ", "确认扫描方式"],
        resume_anchor="private_resume_detail",
    )
    evaluation = LLMInterviewEvaluation(
        score=65,
        matched_points=["检查执行计划"],
        missing_points=["确认扫描方式"],
        feedback="提到了执行计划，可以再说明要看哪个字段。",
        followup_reason="回答中没有区分索引扫描和全表扫描。",
    )
    session = InterviewSession(
        id=uuid.uuid4(),
        target_role="后端开发",
        thread_id="interview-checkpoint",
        resume_snapshot_json={"project": "private_resume_detail"},
        status="in_progress",
        current_turn=2,
        max_turns=4,
        turns=[
            InterviewTurn(
                turn_index=1,
                is_followup=False,
                difficulty=3,
                node_code="database.index",
                question=question.question,
                question_context=question.model_dump(exclude={"question"}),
                answer="我会看执行计划。",
                internal_eval_json=evaluation.model_dump(),
            ),
            InterviewTurn(
                turn_index=2,
                is_followup=True,
                difficulty=3,
                question="怎样区分两种扫描方式？",
                question_context={},
                answer=None,
            ),
        ],
    )
    public = InterviewSessionPublicRead.model_validate(session).model_dump()
    assert set(public) == {"id", "status", "current_turn", "max_turns", "turns"}
    assert all(
        set(turn) == {"turn_index", "question", "is_followup", "answer"} for turn in public["turns"]
    )
    assert [turn["answer"] for turn in public["turns"]] == ["我会看执行计划。", None]

    summary = LLMInterviewReport.model_validate(
        {
            "summary": "能描述验证方法，可以进一步练习阅读执行计划。",
            "overall_score": 65,
            "dimension_scores": [{"name": "准确性", "score": 80}, {"name": "深度", "score": 50}],
            "review_tasks": [
                {
                    "title": "读执行计划",
                    "suggestion": "比较两种扫描方式",
                    "node_code": "database.index",
                }
            ],
        }
    )
    session.report_json = summary.model_dump()
    session.completed_at = datetime.now(UTC)
    with pytest.raises(ValidationError) as exc:
        InterviewReportRead.model_validate(session)
    assert [issue["loc"] for issue in exc.value.errors()] == [("status",)]

    session.status = "completed"
    report = InterviewReportRead.model_validate(session)
    assert report.report == summary
    answered, pending = report.turns
    assert answered.question == "如何判断查询是否使用索引？"
    assert answered.scoring_rubric == ["检查执行计划", "确认扫描方式"]
    assert answered.evaluation == evaluation
    assert InterviewTurnPublicRead.model_validate(answered).model_dump() == public["turns"][0]
    assert pending.answer is None and pending.evaluation is None
    assert pending.scoring_rubric == []
    serialized = report.model_dump_json()
    assert "private_resume_detail" not in serialized
    assert InterviewReportRead.model_validate_json(serialized) == report


@pytest.mark.parametrize(
    ("question", "rubric"),
    [("  ", ["说明扫描方式"]), ("看哪个字段？", []), ("看哪个字段？", ["  "])],
)
def test_generated_question_requires_a_question_and_nonblank_points(
    question: str, rubric: list[str]
) -> None:
    with pytest.raises(ValidationError):
        LLMInterviewQuestion(question=question, scoring_rubric=rubric)


@pytest.mark.parametrize("score", [-1, 101, float("nan")])
def test_evaluator_requires_a_percentage_score(score: float) -> None:
    with pytest.raises(ValidationError):
        LLMInterviewEvaluation(score=score, feedback="已核对采分点。")
