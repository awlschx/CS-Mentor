from unittest.mock import patch

import pytest

from app.agents.planner_graph import _RawLLMPlanDraft, _sanitize_draft
from app.core.config import settings
from app.schemas.plan import LLMPlanItem
from evals.interview_eval import evaluate_interview
from evals.planner_eval import evaluate_planner, load_knowledge_dag
from evals.rag_eval import evaluate_rag_strategies, score_retrieval_case
from evals.run_all import run_all_evaluations


def test_score_retrieval_case_computes_hit_and_reciprocal_rank() -> None:
    headings = [
        "MySQL > 索引 > B+Tree",
        "Linux > epoll > LT 与 ET 对比",
        "TCP > 四次挥手",
    ]
    assert score_retrieval_case(headings, "B+Tree", k=3) == (1.0, 1.0)
    assert score_retrieval_case(headings, "LT 与 ET", k=3) == (1.0, 0.5)
    assert score_retrieval_case(headings, "四次挥手", k=3) == (1.0, 0.3333)
    assert score_retrieval_case(headings, "四次挥手", k=2) == (0.0, 0.0)
    assert score_retrieval_case(headings, "不存在的章节", k=3) == (0.0, 0.0)


@pytest.mark.asyncio
async def test_rag_ablation_benchmark_hybrid_rerank_outperforms_or_matches_baselines() -> None:
    with (
        patch.object(settings, "LLM_API_KEY", ""),
        patch.object(settings, "EMBEDDING_API_KEY", ""),
        patch.object(settings, "RERANK_API_KEY", ""),
    ):
        summaries = await evaluate_rag_strategies()

    by_name = {s.strategy: s for s in summaries}
    vec = by_name["vector_only"]
    hybrid = by_name["agentic_hybrid_rerank"]

    assert hybrid.hit_at_3 >= vec.hit_at_3
    assert hybrid.mrr_at_3 >= vec.mrr_at_3
    assert hybrid.hit_at_3 >= 0.85
    assert hybrid.ood_rejection_accuracy == 1.0


@pytest.mark.asyncio
async def test_planner_dag_benchmark_reaches_100_percent_and_repairs_inverted_llm_drafts() -> None:
    summary = await evaluate_planner(offline=True)
    assert summary.valid_node_rate == 1.0
    assert summary.week_bound_rate == 1.0
    assert summary.edge_dag_compliance == 1.0
    assert summary.plan_zero_violation_rate == 1.0

    # 进一步模拟大模型输出完全倒挂且跳过中间节点的计划（第1周学WAL、第2周学B+Tree、第3周才学祖先哈希表）
    all_nodes, _ = load_knowledge_dag()
    inverted_draft = _RawLLMPlanDraft(
        title="倒挂测试草稿",
        goal_summary="测试拓扑护栏纠偏",
        items=[
            LLMPlanItem(
                node_code="database.log.wal_crash_recovery",
                week_number=1,
                estimated_hours=4.0,
                target_mastery=0.8,
                reason="r1",
                learning_objectives=["o1"],
            ),
            LLMPlanItem(
                node_code="database.index.btree",
                week_number=2,
                estimated_hours=4.0,
                target_mastery=0.8,
                reason="r2",
                learning_objectives=["o2"],
            ),
            LLMPlanItem(
                node_code="dsa.hash_table",
                week_number=3,
                estimated_hours=4.0,
                target_mastery=0.8,
                reason="r3",
                learning_objectives=["o3"],
            ),
        ],
    )
    repaired = _sanitize_draft(inverted_draft, all_nodes, target_weeks=4)
    assert [it.node_code for it in repaired.items] == [
        "dsa.hash_table",
        "database.index.btree",
        "database.log.wal_crash_recovery",
    ]
    assert [it.week_number for it in repaired.items] == [3, 3, 3]


@pytest.mark.asyncio
async def test_interview_trajectory_and_run_all_suite() -> None:
    iv_summary = await evaluate_interview(offline=True)
    assert iv_summary.trajectory_accuracy == 1.0
    assert iv_summary.score_band_hit_rate >= 0.9
    assert iv_summary.score_mae <= 12.0

    report_md = await run_all_evaluations(offline=True)
    assert "Agentic RAG 混合检索与超纲拒答对比实验" in report_md
    assert "Planner 个性化排课 DAG 拓扑合规评测" in report_md
    assert "Mock Interview 评分对齐与动态追问轨迹评测" in report_md
