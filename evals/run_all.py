import argparse
import asyncio
from datetime import UTC, datetime
from pathlib import Path

from evals.interview_eval import evaluate_interview, format_interview_report_markdown
from evals.planner_eval import evaluate_planner, format_planner_report_markdown
from evals.rag_eval import evaluate_rag_strategies, format_rag_benchmark_markdown

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPORT_PATH = PROJECT_ROOT / "docs" / "eval_report.md"


async def run_all_evaluations(*, offline: bool = False) -> str:
    """一键运行 RAG 混合检索、Planner 拓扑合规与 Interview 轨迹对齐三大评测套件，生成 Markdown 总报告。"""
    rag_summaries = await evaluate_rag_strategies(offline=offline)
    planner_summary = await evaluate_planner(offline=offline)
    interview_summary = await evaluate_interview(offline=offline)

    mode_label = "离线确定性基准模式 (--offline)" if offline else "当前环境配置模式 (.env)"
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")

    sections = [
        "# CS-Mentor Agent 自动化评测总报告 (Evals)",
        "",
        f"- **生成时间**：`{generated_at}`",
        f"- **运行模式**：`{mode_label}`",
        "",
        "## 一、Agentic RAG 混合检索与超纲拒答对比实验",
        "",
        format_rag_benchmark_markdown(rag_summaries),
        "",
        "## 二、Planner 个性化排课 DAG 拓扑合规评测",
        "",
        format_planner_report_markdown(planner_summary),
        "",
        "## 三、Mock Interview 评分对齐与动态追问轨迹评测",
        "",
        format_interview_report_markdown(interview_summary),
        "",
    ]
    return "\n".join(sections)


async def _main() -> None:
    parser = argparse.ArgumentParser(description="一键运行 CS-Mentor 全量 Agent 评测套件")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="强制使用本地确定性向量/规则模式运行全套基准",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help=f"可选：将 Markdown 报告写入指定路径（例如 {DEFAULT_REPORT_PATH}）",
    )
    args = parser.parse_args()
    report_md = await run_all_evaluations(offline=args.offline)
    print(report_md)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report_md, encoding="utf-8")
        print(f"\n[已保存评测报告] -> {args.output}")


if __name__ == "__main__":
    asyncio.run(_main())
