from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.constants import END, START
from langgraph.graph import StateGraph
from langgraph.types import Command

from app.agents.interview_graph import (
    InterviewState,
    InterviewTopicInfo,
    InterviewTurnRecord,
    _adjust_difficulty,
    _select_next_topic,
    ask_followup,
    build_interview_graph,
    generate_report,
    next_question,
    route_after_answer,
    route_after_wait,
    wait_for_answer,
)
from app.core.config import settings
from app.schemas.interview import (
    InterviewDimensionScore,
    InterviewReviewTask,
    LLMInterviewReport,
)


@pytest.mark.parametrize(
    ("current_turn", "max_turns", "followup_reason", "followup_depth", "expected"),
    [
        # 最后一轮只要追问未达上限，仍可继续追问
        (4, 4, "回答中没有区分索引扫描和全表扫描。", 0, "ask_followup"),
        (4, 4, "还没有说明回表代价。", 1, "ask_followup"),
        # 最后一轮追问达上限或回答充分，进入结场报告
        (4, 4, "仍有细枝末节可展开。", 2, "generate_report"),
        (4, 4, None, 0, "generate_report"),
        (5, 4, None, 0, "generate_report"),
        # 中间轮次有疑点且未达上限，继续追问
        (2, 4, "只说了看执行计划，没说看哪个字段。", 0, "ask_followup"),
        # 中间轮次追问达上限或无追问理由，切换下一考点
        (2, 4, "仍有疑点。", 2, "next_question"),
        (2, 4, None, 0, "next_question"),
        (2, 4, "   ", 0, "next_question"),
    ],
)
def test_route_after_answer_prioritizes_bounded_followups_without_consuming_turns(
    current_turn: int,
    max_turns: int,
    followup_reason: str | None,
    followup_depth: int,
    expected: str,
) -> None:
    state: InterviewState = {
        "current_turn": current_turn,
        "max_turns": max_turns,
        "followup_reason": followup_reason,
        "followup_depth": followup_depth,
    }
    assert route_after_answer(state) == expected


def _pending_turn() -> InterviewTurnRecord:
    return {
        "turn_index": 1,
        "followup_depth": 0,
        "is_followup": False,
        "node_id": None,
        "node_code": "database.index.btree",
        "node_name": "B+Tree 索引机制",
        "subject": "database",
        "difficulty": 3,
        "question": "为什么 InnoDB 选用 B+Tree 而不是哈希索引作为默认索引？",
        "scoring_rubric": ["支持范围查询与有序遍历", "树高更低减少磁盘 I/O"],
        "resume_anchor": None,
        "answer": None,
        "evaluation": None,
    }


def _build_wait_harness():
    """用最小二节点图专门验证 wait_for_answer 的 interrupt 挂起、恢复与提前交卷路由。"""
    builder = StateGraph(InterviewState)
    builder.add_node("wait_for_answer", wait_for_answer)
    builder.add_node("evaluate_answer", lambda s: {"followup_reason": "reached_eval"})
    builder.add_node("generate_report", lambda s: {"report": {"summary": "early_report"}})

    builder.add_edge(START, "wait_for_answer")
    builder.add_conditional_edges("wait_for_answer", route_after_wait)
    builder.add_edge("evaluate_answer", END)
    builder.add_edge("generate_report", END)
    return builder.compile(checkpointer=InMemorySaver())


@pytest.mark.asyncio
async def test_wait_for_answer_interrupts_and_routes_normal_answer_to_evaluation() -> None:
    graph = _build_wait_harness()
    config = {"configurable": {"thread_id": "wait_normal"}}

    await graph.ainvoke({"turns": [_pending_turn()]}, config)
    snap = await graph.aget_state(config)
    assert snap.next == ("wait_for_answer",)

    resumed = await graph.ainvoke(
        Command(resume={"answer": "  B+Tree 叶子节点有双向链表支持范围查询。  "}),
        config,
    )
    assert resumed["early_exit"] is False
    assert resumed["turns"][-1]["answer"] == "B+Tree 叶子节点有双向链表支持范围查询。"
    assert resumed["followup_reason"] == "reached_eval"


@pytest.mark.asyncio
async def test_wait_for_answer_early_exit_preserves_none_answer_and_skips_evaluation() -> None:
    graph = _build_wait_harness()
    config = {"configurable": {"thread_id": "wait_early_exit"}}

    await graph.ainvoke({"turns": [_pending_turn()]}, config)
    resumed = await graph.ainvoke(Command(resume={"early_exit": True}), config)

    assert resumed["early_exit"] is True
    assert resumed["turns"][-1]["answer"] is None
    assert resumed["turns"][-1]["evaluation"] is None
    assert resumed["report"] == {"summary": "early_report"}


@pytest.mark.parametrize(
    ("current_difficulty", "prev_scores", "expected"),
    [
        (3, [50.0, 90.0], 3),
        (3, [85.0], 4),
        (5, [95.0], 5),
        (3, [40.0, 45.0], 2),
        (1, [20.0], 1),
        (3, [], 3),
    ],
)
def test_adjust_difficulty_uses_previous_turn_average_and_clamps_bounds(
    current_difficulty: int,
    prev_scores: list[float],
    expected: int,
) -> None:
    # 混入第 1 轮满分记录，确认计算第 2 轮时不会被其他轮次污染
    other_turn: InterviewTurnRecord = {
        **_pending_turn(),
        "turn_index": 1,
        "answer": "已作答",
        "evaluation": {"score": 100.0},
    }
    target_turns: list[InterviewTurnRecord] = [
        {
            **_pending_turn(),
            "turn_index": 2,
            "followup_depth": idx,
            "is_followup": idx > 0,
            "answer": "已作答",
            "evaluation": {"score": sc},
        }
        for idx, sc in enumerate(prev_scores)
    ]
    assert _adjust_difficulty(current_difficulty, [other_turn, *target_turns], 2) == expected


def test_select_next_topic_matches_difficulty_prioritizes_misconceptions_and_falls_back() -> None:
    topics: list[InterviewTopicInfo] = [
        {"code": "os.process", "name": "进程调度", "difficulty": 2, "common_misconceptions": []},
        {
            "code": "db.index",
            "name": "B+Tree 索引",
            "difficulty": 3,
            "common_misconceptions": [],
        },
        {
            "code": "db.mvcc",
            "name": "MVCC 与幻读",
            "difficulty": 3,
            "common_misconceptions": ["混淆快照读与当前读", "误以为不用加锁"],
        },
        {
            "code": "agent.checkpoint",
            "name": "LangGraph 断点恢复",
            "difficulty": 4,
            "common_misconceptions": [],
        },
    ]

    # 1. 目标难度 4 -> 选难度最贴近的 agent.checkpoint
    picked_hard = _select_next_topic(
        topics, asked_codes=set(), target_difficulty=4, target_role="Agent 工程师"
    )
    assert picked_hard["code"] == "agent.checkpoint"

    # 2. 目标难度 3 -> db.index 与 db.mvcc 同为难度 3，优先选历史误区更多的 db.mvcc
    picked_weak = _select_next_topic(
        topics, asked_codes=set(), target_difficulty=3, target_role="Agent 工程师"
    )
    assert picked_weak["code"] == "db.mvcc"

    # 3. 过滤已考过的 db.mvcc 后，选剩下的 db.index
    picked_unasked = _select_next_topic(
        topics, asked_codes={"db.mvcc"}, target_difficulty=3, target_role="Agent 工程师"
    )
    assert picked_unasked["code"] == "db.index"

    # 4. 全部考点都已考过时退回候选池复用，不抛异常；空候选池返回通用兜底考点
    picked_reuse = _select_next_topic(
        [topics[0]], asked_codes={"os.process"}, target_difficulty=3, target_role="后端开发"
    )
    assert picked_reuse["code"] == "os.process"

    picked_empty = _select_next_topic(
        [], asked_codes=set(), target_difficulty=3, target_role="后端开发"
    )
    assert picked_empty["code"] == "cs.general"
    assert "后端开发" in picked_empty["name"]


@pytest.mark.asyncio
async def test_next_question_and_ask_followup_manage_turn_and_depth_counters() -> None:
    topics: list[InterviewTopicInfo] = [
        {
            "node_id": "00000000-0000-0000-0000-000000000001",
            "code": "database.tx.mvcc",
            "name": "InnoDB MVCC 与幻读",
            "subject": "database",
            "difficulty": 3,
            "key_concepts": ["ReadView", "Undo Log", "Next-Key Lock"],
            "common_misconceptions": [],
        },
        {
            "node_id": "00000000-0000-0000-0000-000000000002",
            "code": "llm_agent.langgraph.checkpoint",
            "name": "LangGraph Checkpoint",
            "subject": "llm_agent",
            "difficulty": 4,
            "key_concepts": ["thread_id", "interrupt"],
            "common_misconceptions": [],
        },
    ]
    state: InterviewState = {
        "target_role": "Agent 工程师",
        "max_turns": 4,
        "current_turn": 1,
        "current_difficulty": 3,
        "followup_depth": 0,
        "resume_snapshot": {
            "projects": [{"name": "CS-Mentor", "summary": "使用 PostgreSQL MVCC 事务隔离"}]
        },
        "candidate_topics": topics,
        "turns": [],
    }

    with patch.object(settings, "LLM_API_KEY", ""):
        # 1. 开场：turns 为空，生成第 1 轮主问题，匹配简历锚点
        out1 = await next_question(state)
        state = {**state, **out1}
        assert state["current_turn"] == 1
        assert state["followup_depth"] == 0
        assert len(state["turns"]) == 1
        assert state["turns"][0]["is_followup"] is False
        assert state["turns"][0]["node_code"] == "database.tx.mvcc"
        assert state["turns"][0]["resume_anchor"] is not None
        assert "CS-Mentor" in state["turns"][0]["resume_anchor"]

        # 模拟第 1 题已答且仅拿 60 分、存在 followup_reason -> ask_followup 不占轮数，depth 变 1
        state["turns"][0]["answer"] = "只答了 ReadView"
        state["turns"][0]["evaluation"] = {"score": 60.0}
        state["followup_reason"] = "未说明 Next-Key Lock 在当前读中的作用"

        out_fu = await ask_followup(state)
        state = {**state, **out_fu}
        assert state["current_turn"] == 1
        assert state["followup_depth"] == 1
        assert state["followup_reason"] is None
        assert len(state["turns"]) == 2
        assert state["turns"][1]["turn_index"] == 1
        assert state["turns"][1]["is_followup"] is True
        assert state["turns"][1]["followup_depth"] == 1

        # 模拟追问拿了 100 分（第 1 轮平均分 80 -> 难度升至 4） -> next_question 切到第 2 轮新考点且 depth 归零
        state["turns"][1]["answer"] = "完整说明了 Next-Key Lock"
        state["turns"][1]["evaluation"] = {"score": 100.0}

        out2 = await next_question(state)
        state = {**state, **out2}
        assert state["current_turn"] == 2
        assert state["current_difficulty"] == 4
        assert state["followup_depth"] == 0
        assert len(state["turns"]) == 3
        assert state["turns"][2]["turn_index"] == 2
        assert state["turns"][2]["is_followup"] is False
        assert state["turns"][2]["node_code"] == "llm_agent.langgraph.checkpoint"


@pytest.mark.asyncio
async def test_compiled_interview_graph_full_loop_and_early_exit() -> None:
    topics: list[InterviewTopicInfo] = [
        {
            "node_id": "00000000-0000-0000-0000-000000000001",
            "code": "database.tx.mvcc",
            "name": "InnoDB MVCC 与幻读",
            "subject": "database",
            "difficulty": 3,
            "key_concepts": ["ReadView", "Undo Log", "Next-Key Lock"],
            "common_misconceptions": [],
        },
        {
            "node_id": "00000000-0000-0000-0000-000000000002",
            "code": "llm_agent.langgraph.checkpoint",
            "name": "LangGraph Checkpoint",
            "subject": "llm_agent",
            "difficulty": 4,
            "key_concepts": ["thread_id", "interrupt", "AsyncPostgresSaver"],
            "common_misconceptions": [],
        },
    ]
    graph = build_interview_graph(InMemorySaver())
    cfg = {"configurable": {"thread_id": "iv_full_e2e"}}
    init: InterviewState = {
        "target_role": "Agent 应用工程师",
        "max_turns": 2,
        "current_turn": 1,
        "current_difficulty": 3,
        "followup_depth": 0,
        "candidate_topics": topics,
        "turns": [],
    }

    with patch.object(settings, "LLM_API_KEY", ""):
        # 1. 开场挂起在 wait_for_answer
        s1 = await graph.ainvoke(init, cfg)
        assert (await graph.aget_state(cfg)).next == ("wait_for_answer",)
        assert len(s1["turns"]) == 1

        # 2. 第 1 轮只答一部分 -> 触发追问 1（轮次仍为 1）
        s2 = await graph.ainvoke(
            Command(resume={"answer": "InnoDB 通过 ReadView 判断可见性。"}), cfg
        )
        assert s2["current_turn"] == 1
        assert s2["followup_depth"] == 1
        assert s2["turns"][1]["is_followup"] is True

        # 3. 追问 1 完整补齐要点 -> 切到第 2 轮主问题
        s3 = await graph.ainvoke(
            Command(
                resume={
                    "answer": (
                        "快照读基于 ReadView 与 Undo Log 版本链读取历史快照，"
                        "当前读边界下依靠 Next-Key Lock 锁住记录与间隙防止幻读。"
                    )
                }
            ),
            cfg,
        )
        assert s3["current_turn"] == 2
        assert s3["followup_depth"] == 0
        assert s3["turns"][2]["node_code"] == "llm_agent.langgraph.checkpoint"

        # 4. 第 2 轮（末轮）连续简略回答 -> 追问满 2 次上限后自动生成结场报告并走向 END
        s4 = await graph.ainvoke(Command(resume={"answer": "只知道会保存状态。"}), cfg)
        assert s4["current_turn"] == 2 and s4["followup_depth"] == 1

        s5 = await graph.ainvoke(Command(resume={"answer": "不太确定怎么恢复。"}), cfg)
        assert s5["current_turn"] == 2 and s5["followup_depth"] == 2

        s6 = await graph.ainvoke(Command(resume={"answer": "应该靠会话标识关联。"}), cfg)
        assert (await graph.aget_state(cfg)).next == ()
        assert s6["report"] is not None
        assert s6["report"]["overall_score"] is not None

        # 5. 额外验证：开场 0 作答直接提前结束 -> overall_score 为 None，待答题保留空回答
        cfg_early = {"configurable": {"thread_id": "iv_early_zero"}}
        await graph.ainvoke(init, cfg_early)
        early_done = await graph.ainvoke(Command(resume={"early_exit": True}), cfg_early)
        assert (await graph.aget_state(cfg_early)).next == ()
        assert early_done["turns"][-1]["answer"] is None
        assert early_done["report"]["overall_score"] is None
        assert early_done["report"]["dimension_scores"] == []


@pytest.mark.asyncio
async def test_generate_report_strips_hallucinated_node_codes() -> None:
    fake_llm_report = LLMInterviewReport(
        summary="核心原理清楚，建议补齐 MVCC 细节。",
        overall_score=75.0,
        dimension_scores=[InterviewDimensionScore(name="准确性", score=75.0)],
        review_tasks=[
            InterviewReviewTask(
                title="复习 MVCC",
                suggestion="对比快照读与当前读",
                node_code="database.tx.mvcc",
            ),
            InterviewReviewTask(
                title="复习锁机制",
                suggestion="阅读临键锁文档",
                node_code="mysql.fake.hallucinated_code",
            ),
        ],
    )
    mock_structured = MagicMock()
    mock_structured.ainvoke = AsyncMock(return_value=fake_llm_report)
    mock_llm = MagicMock()
    mock_llm.with_structured_output.return_value = mock_structured

    answered_turn: InterviewTurnRecord = {
        **_pending_turn(),
        "node_code": "database.tx.mvcc",
        "answer": "已作答",
        "evaluation": {"score": 75.0},
    }
    with (
        patch.object(settings, "LLM_API_KEY", "fake-key"),
        patch("app.agents.interview_graph.get_chat_model", return_value=mock_llm),
    ):
        out = await generate_report(
            {
                "target_role": "后端开发",
                "max_turns": 4,
                "candidate_topics": [{"code": "database.tx.mvcc", "name": "MVCC"}],
                "turns": [answered_turn],
            }
        )

    tasks = out["report"]["review_tasks"]
    assert tasks[0]["node_code"] == "database.tx.mvcc"
    assert tasks[1]["node_code"] is None
