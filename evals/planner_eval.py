import argparse
import asyncio
import json
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from unittest.mock import patch

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.agents.planner_graph import CandidateNodeInfo, PlannerState, build_planner_graph
from app.core.config import settings
from app.services.seed_service import SEED_TREE_PATH

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLANNER_DATASET_PATH = PROJECT_ROOT / "evals" / "datasets" / "planner_golden.json"


@dataclass(slots=True)
class PlanCaseResult:
    case_id: str
    name: str
    item_count: int
    valid_unique_nodes: bool
    week_bounds_ok: bool
    checked_dep_pairs: int
    compliant_dep_pairs: int
    violations: list[str] = field(default_factory=list)

    @property
    def dag_pair_compliance(self) -> float:
        if self.checked_dep_pairs == 0:
            return 1.0
        return round(self.compliant_dep_pairs / self.checked_dep_pairs, 4)

    @property
    def plan_fully_compliant(self) -> bool:
        return self.valid_unique_nodes and self.week_bounds_ok and not self.violations


@dataclass(slots=True)
class PlannerEvalSummary:
    total_cases: int
    valid_node_rate: float
    week_bound_rate: float
    total_dep_pairs: int
    compliant_dep_pairs: int
    edge_dag_compliance: float
    plan_zero_violation_rate: float
    case_results: list[PlanCaseResult]


def load_knowledge_dag(
    tree_path: Path = SEED_TREE_PATH,
) -> tuple[list[CandidateNodeInfo], dict[str, set[str]]]:
    """加载真实种子知识树并计算每个节点的前置依赖传递闭包（Transitive Prerequisites）。"""
    raw = json.loads(tree_path.read_text(encoding="utf-8"))
    nodes: list[CandidateNodeInfo] = [
        {
            "code": item["code"],
            "name": item["name"],
            "subject": item["subject"],
            "difficulty": int(item.get("difficulty", 3)),
            "prerequisites": list(item.get("prerequisites") or []),
        }
        for item in raw["nodes"]
    ]
    direct_map = {n["code"]: set(n["prerequisites"]) for n in nodes}

    # 计算传递闭包：若 C 依赖 B 且 B 依赖 A，则 A 也是 C 的前置依赖
    transitive_map: dict[str, set[str]] = {}
    for code in direct_map:
        visited: set[str] = set()
        stack = list(direct_map[code])
        while stack:
            pre = stack.pop()
            if pre not in visited:
                visited.add(pre)
                stack.extend(direct_map.get(pre, ()))
        transitive_map[code] = visited

    return nodes, transitive_map


def evaluate_single_plan_items(
    *,
    case_id: str,
    name: str,
    items: list[dict],
    target_weeks: int,
    valid_codes: set[str],
    transitive_prereqs: dict[str, set[str]],
) -> PlanCaseResult:
    """对单份学习计划执行无幻觉校验、周次边界校验与 DAG 前置拓扑校验。"""
    codes = [str(it["node_code"]) for it in items]
    valid_unique = (
        bool(codes) and len(codes) == len(set(codes)) and all(c in valid_codes for c in codes)
    )
    week_bounds_ok = all(1 <= int(it["week_number"]) <= target_weeks for it in items)

    pos_map = {str(it["node_code"]): (idx, int(it["week_number"])) for idx, it in enumerate(items)}
    checked_pairs = 0
    compliant_pairs = 0
    violations: list[str] = []

    for node_code, (node_idx, node_week) in pos_map.items():
        for pre_code in sorted(transitive_prereqs.get(node_code, ())):
            if pre_code not in pos_map:
                continue
            checked_pairs += 1
            pre_idx, pre_week = pos_map[pre_code]
            if pre_idx < node_idx and pre_week <= node_week:
                compliant_pairs += 1
            else:
                violations.append(
                    f"{pre_code}(第{pre_week}周,#{pre_idx + 1}) 晚于后置课 "
                    f"{node_code}(第{node_week}周,#{node_idx + 1})"
                )

    return PlanCaseResult(
        case_id=case_id,
        name=name,
        item_count=len(items),
        valid_unique_nodes=valid_unique,
        week_bounds_ok=week_bounds_ok,
        checked_dep_pairs=checked_pairs,
        compliant_dep_pairs=compliant_pairs,
        violations=violations,
    )


async def evaluate_planner(
    dataset_path: Path = PLANNER_DATASET_PATH,
    *,
    offline: bool = False,
) -> PlannerEvalSummary:
    cases = json.loads(dataset_path.read_text(encoding="utf-8"))
    all_nodes, transitive_prereqs = load_knowledge_dag()
    valid_codes = {n["code"] for n in all_nodes}

    graph = build_planner_graph(InMemorySaver())
    results: list[PlanCaseResult] = []

    with ExitStack() as stack:
        if offline:
            stack.enter_context(patch.object(settings, "LLM_API_KEY", ""))

        for case in cases:
            focus = set(case.get("focus_subjects") or [])
            candidate_nodes = (
                [n for n in all_nodes if n["subject"] in focus] if focus else list(all_nodes)
            )
            cfg = {"configurable": {"thread_id": f"eval_{case['id']}"}}
            init_state: PlannerState = {
                "learning_goal": case["learning_goal"],
                "target_weeks": int(case["target_weeks"]),
                "weekly_hours": int(case["weekly_hours"]),
                "learner_profile": {
                    "target_role": "Agent 开发工程师",
                    "weekly_hours": int(case["weekly_hours"]),
                    "focus_subjects": list(focus),
                },
                "candidate_nodes": candidate_nodes,
                "version": 1,
                "approved": False,
                "feedback": None,
                "feedback_history": [],
            }
            out = await graph.ainvoke(init_state, cfg)
            if case.get("revision_feedback"):
                out = await graph.ainvoke(
                    Command(resume={"approved": False, "feedback": case["revision_feedback"]}),
                    cfg,
                )

            items = list((out.get("draft_plan") or {}).get("items") or [])
            results.append(
                evaluate_single_plan_items(
                    case_id=case["id"],
                    name=case["name"],
                    items=items,
                    target_weeks=int(case["target_weeks"]),
                    valid_codes=valid_codes,
                    transitive_prereqs=transitive_prereqs,
                )
            )

    total = max(1, len(results))
    total_pairs = sum(r.checked_dep_pairs for r in results)
    compliant_pairs = sum(r.compliant_dep_pairs for r in results)

    return PlannerEvalSummary(
        total_cases=len(results),
        valid_node_rate=round(sum(1 for r in results if r.valid_unique_nodes) / total, 4),
        week_bound_rate=round(sum(1 for r in results if r.week_bounds_ok) / total, 4),
        total_dep_pairs=total_pairs,
        compliant_dep_pairs=compliant_pairs,
        edge_dag_compliance=round(compliant_pairs / max(1, total_pairs), 4),
        plan_zero_violation_rate=round(
            sum(1 for r in results if r.plan_fully_compliant) / total, 4
        ),
        case_results=results,
    )


def format_planner_report_markdown(summary: PlannerEvalSummary) -> str:
    lines = [
        "| 汇总指标 | 实测数值 |",
        "|---|---:|",
        f"| 评测用例总数 | {summary.total_cases} 组 |",
        f"| 合法且无重复节点率 (Valid & Unique Node Rate) | {summary.valid_node_rate:.1%} |",
        f"| 周次边界合规率 (Week Bound Compliance) | {summary.week_bound_rate:.1%} |",
        f"| 依赖对级拓扑合规率 (Edge-level DAG Compliance) | {summary.edge_dag_compliance:.1%} ({summary.compliant_dep_pairs}/{summary.total_dep_pairs}) |",
        f"| 整份课表零倒挂通过率 (Plan-level Pass Rate) | {summary.plan_zero_violation_rate:.1%} |",
        "",
        "| 用例 ID | 场景 | 排课数 | 依赖对合规 | 拓扑倒挂明细 |",
        "|---|---|---:|---:|---|",
    ]
    for r in summary.case_results:
        detail = "无倒挂 ✅" if not r.violations else "；".join(r.violations)
        lines.append(
            f"| `{r.case_id}` | {r.name} | {r.item_count} | "
            f"{r.compliant_dep_pairs}/{r.checked_dep_pairs} ({r.dag_pair_compliance:.1%}) | {detail} |"
        )
    return "\n".join(lines)


async def _main() -> None:
    parser = argparse.ArgumentParser(description="CS-Mentor Planner 拓扑依赖与排课合规评测")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="测试离线确定性排课器（不消耗云端 API Token）",
    )
    args = parser.parse_args()
    summary = await evaluate_planner(offline=args.offline)
    print("\n=== CS-Mentor Planner 拓扑合规评测报告 ===")
    print(format_planner_report_markdown(summary))


if __name__ == "__main__":
    asyncio.run(_main())
