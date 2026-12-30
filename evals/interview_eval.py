import argparse
import asyncio
import json
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

from app.agents.interview_graph import (
    InterviewState,
    InterviewTurnRecord,
    evaluate_answer,
    route_after_answer,
)
from app.core.config import settings

PROJECT_ROOT = Path(__file__).resolve().parents[1]
INTERVIEW_DATASET_PATH = PROJECT_ROOT / "evals" / "datasets" / "interview_golden.json"


@dataclass(slots=True)
class InterviewCaseResult:
    case_id: str
    scenario: str
    actual_score: float
    expected_band: tuple[float, float]
    band_hit: bool
    abs_error: float
    actual_route: str
    expected_route: str
    route_hit: bool


@dataclass(slots=True)
class InterviewEvalSummary:
    total_cases: int
    trajectory_accuracy: float
    score_band_hit_rate: float
    score_mae: float
    case_results: list[InterviewCaseResult]


async def evaluate_interview(
    dataset_path: Path = INTERVIEW_DATASET_PATH,
    *,
    offline: bool = False,
) -> InterviewEvalSummary:
    """运行模拟面试隐式评分 + 条件路由基准评测，统计轨迹准确率、分档一致率与 MAE。"""
    cases = json.loads(dataset_path.read_text(encoding="utf-8"))
    results: list[InterviewCaseResult] = []

    with ExitStack() as stack:
        if offline:
            stack.enter_context(patch.object(settings, "LLM_API_KEY", ""))

        for case in cases:
            topic = case["topic"]
            turn_record: InterviewTurnRecord = {
                "turn_index": int(case["current_turn"]),
                "followup_depth": int(case["followup_depth"]),
                "is_followup": int(case["followup_depth"]) > 0,
                "node_id": None,
                "node_code": topic["code"],
                "node_name": topic["name"],
                "subject": topic["subject"],
                "difficulty": int(topic["difficulty"]),
                "question": case["question"],
                "scoring_rubric": list(case["scoring_rubric"]),
                "resume_anchor": None,
                "answer": case["answer"],
                "evaluation": None,
            }
            state: InterviewState = {
                "target_role": "Agent / 后端开发工程师",
                "current_turn": int(case["current_turn"]),
                "max_turns": int(case["max_turns"]),
                "followup_depth": int(case["followup_depth"]),
                "current_topic": topic,
                "turns": [turn_record],
            }

            eval_patch = await evaluate_answer(state)
            merged_state: InterviewState = {**state, **eval_patch}
            actual_route = route_after_answer(merged_state)
            eval_dict = merged_state["turns"][-1]["evaluation"]
            assert eval_dict is not None
            actual_score = float(eval_dict["score"])

            low, high = float(case["expected_score_band"][0]), float(case["expected_score_band"][1])
            ref_mid = (low + high) / 2.0
            band_hit = low <= actual_score <= high
            abs_err = round(abs(actual_score - ref_mid), 2)
            expected_route = str(case["expected_route"])

            results.append(
                InterviewCaseResult(
                    case_id=case["id"],
                    scenario=case["scenario"],
                    actual_score=actual_score,
                    expected_band=(low, high),
                    band_hit=band_hit,
                    abs_error=abs_err,
                    actual_route=actual_route,
                    expected_route=expected_route,
                    route_hit=(actual_route == expected_route),
                )
            )

    total = max(1, len(results))
    traj_acc = round(sum(1 for r in results if r.route_hit) / total, 4)
    band_rate = round(sum(1 for r in results if r.band_hit) / total, 4)
    mae = round(sum(r.abs_error for r in results) / total, 2)

    return InterviewEvalSummary(
        total_cases=len(results),
        trajectory_accuracy=traj_acc,
        score_band_hit_rate=band_rate,
        score_mae=mae,
        case_results=results,
    )


def format_interview_report_markdown(summary: InterviewEvalSummary) -> str:
    lines = [
        "| 汇总指标 | 实测数值 |",
        "|---|---:|",
        f"| 评测样本总数 | {summary.total_cases} 条 |",
        f"| 路由轨迹决策准确率 (Trajectory Accuracy) | {summary.trajectory_accuracy:.1%} |",
        f"| 评分分档一致率 (Score Band Hit Rate) | {summary.score_band_hit_rate:.1%} |",
        f"| 评分平均绝对误差 (MAE vs 参考中位分) | {summary.score_mae:.2f} 分 |",
        "",
        "| 样本 ID | 场景 | AI 得分 | 参考区间 | 实际路由 / 预期路由 | 结果 |",
        "|---|---|---:|---:|---|---|",
    ]
    for r in summary.case_results:
        ok_mark = "✅" if (r.band_hit and r.route_hit) else "❌"
        lines.append(
            f"| `{r.case_id}` | {r.scenario} | {r.actual_score:.1f} | "
            f"[{r.expected_band[0]:.0f}, {r.expected_band[1]:.0f}] | "
            f"`{r.actual_route}` / `{r.expected_route}` | {ok_mark} |"
        )
    return "\n".join(lines)


async def _main() -> None:
    parser = argparse.ArgumentParser(description="CS-Mentor 模拟面试轨迹与评分对齐评测")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="测试离线确定性评分器与路由（不消耗云端 API Token）",
    )
    args = parser.parse_args()
    summary = await evaluate_interview(offline=args.offline)
    print("\n=== CS-Mentor 模拟面试轨迹与评分评测报告 ===")
    print(format_interview_report_markdown(summary))


if __name__ == "__main__":
    asyncio.run(_main())
