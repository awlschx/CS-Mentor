import heapq
import json
import logging
from operator import add
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.constants import END, START
from langgraph.graph import StateGraph
from langgraph.types import interrupt
from pydantic import BaseModel, ConfigDict, Field

from app.agents.checkpointer import get_checkpointer
from app.core.config import settings
from app.core.llm import get_chat_model
from app.schemas.plan import LLMPlanDraft, LLMPlanItem


class _RawLLMPlanDraft(BaseModel):
    """供大模型 Function Calling 解析的宽松草稿模型（交由 _sanitize_draft 去重与过滤幻觉节点）."""

    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    goal_summary: str = Field(min_length=1)
    items: list[LLMPlanItem] = Field(
        min_length=1, description="按学习顺序排列的计划项，node_code 不可重复"
    )


class CandidateNodeInfo(TypedDict):
    code: str
    name: str
    subject: str
    difficulty: int
    prerequisites: list[str]


class PlannerState(TypedDict, total=False):
    learning_goal: str
    target_weeks: int
    weekly_hours: int
    learner_profile: dict[str, Any]
    candidate_nodes: list[CandidateNodeInfo]

    # 循环演化状态
    version: int
    draft_plan: dict[str, Any]
    approved: bool
    feedback: str | None
    feedback_history: Annotated[list[dict[str, Any]], add]


_PLANNER_SYSTEM_PROMPT = """你是 CS-Mentor（计算机专业自适应学习规划导师）。
请根据学生的学习画像、目标周数、每周可投入时长以及候选知识点清单，制定循序渐进的个性化学习计划。

必须严格遵守以下硬性约束：
1. items 中的每个 node_code 必须原样取自给定的【候选知识点清单】，严禁编造或重复。
2. 每个计划项的 week_number 必须在 1 到 target_weeks 之间，按学习先后顺序排列。
3. 必须尊重前置依赖（prerequisites）：前置知识点必须排在依赖它的进阶知识点之前或同一周更早位置。
4. 每周各计划项的 estimated_hours 之和应贴合学生的 weekly_hours（每周可投入学时）。
5. 如果提供了【上一版计划草稿】与【学生修改意见】，请在上一版基础上针对修改意见精准调整。"""


def _build_ancestor_map(candidate_nodes: list[CandidateNodeInfo]) -> dict[str, set[str]]:
    """计算候选知识点的前置依赖传递闭包（包含直接前置与跨级祖先前置，自动防环）。"""
    direct_map = {n["code"]: set(n.get("prerequisites") or []) for n in candidate_nodes}
    ancestors: dict[str, set[str]] = {}
    for code in direct_map:
        visited: set[str] = set()
        stack = list(direct_map[code])
        while stack:
            pre = stack.pop()
            if pre != code and pre not in visited:
                visited.add(pre)
                stack.extend(direct_map.get(pre, ()))
        ancestors[code] = visited
    return ancestors


def _kahn_topological_order(
    codes: list[str],
    *,
    priority_key: dict[str, tuple[Any, ...]],
    ancestors_map: dict[str, set[str]],
) -> list[str]:
    """基于 Kahn 入度算法 + 小顶堆对选定知识点做拓扑排序（同入度 0 时保留原优先级，含环兜底）。"""
    selected_set = set(codes)
    in_degree = {c: 0 for c in codes}
    dependents: dict[str, list[str]] = {c: [] for c in codes}

    for code in codes:
        for anc in ancestors_map.get(code, ()):
            if anc in selected_set and anc != code:
                dependents[anc].append(code)
                in_degree[code] += 1

    heap: list[tuple[tuple[Any, ...], str]] = []
    for code in codes:
        if in_degree[code] == 0:
            heapq.heappush(heap, (priority_key[code], code))

    ordered: list[str] = []
    while heap:
        _, curr = heapq.heappop(heap)
        ordered.append(curr)
        for dep in dependents[curr]:
            in_degree[dep] -= 1
            if in_degree[dep] == 0:
                heapq.heappush(heap, (priority_key[dep], dep))

    if len(ordered) < len(codes):
        seen = set(ordered)
        ordered.extend(c for c in codes if c not in seen)
    return ordered


def _build_fallback_draft(
    candidate_nodes: list[CandidateNodeInfo],
    *,
    learning_goal: str,
    target_weeks: int,
    weekly_hours: int,
    feedback: str | None,
) -> LLMPlanDraft:
    """当未配置 LLM_API_KEY 时的离线拓扑排课兜底（供本地无 Key 联调与自动化测试使用）."""
    if not candidate_nodes:
        raise ValueError("候选知识点清单不能为空")

    node_by_code = {n["code"]: n for n in candidate_nodes}
    ancestors_map = _build_ancestor_map(candidate_nodes)
    ordered_codes = _kahn_topological_order(
        list(node_by_code.keys()),
        priority_key={n["code"]: (n["difficulty"], n["code"]) for n in candidate_nodes},
        ancestors_map=ancestors_map,
    )
    selected = [
        node_by_code[c] for c in ordered_codes[: min(len(ordered_codes), max(2, target_weeks * 2))]
    ]
    hours_per_item = round(max(1.0, (target_weeks * weekly_hours) / len(selected)), 1)

    items: list[LLMPlanItem] = []
    for idx, node in enumerate(selected):
        week = min(target_weeks, (idx * target_weeks) // len(selected) + 1)
        items.append(
            LLMPlanItem(
                node_code=node["code"],
                week_number=week,
                estimated_hours=hours_per_item,
                target_mastery=0.8,
                reason=f"夯实 {node['subject']} 核心考点「{node['name']}」（难度 {node['difficulty']}）",
                learning_objectives=[
                    f"掌握 {node['name']} 的核心原理与常见追问",
                    f"完成 {node['name']} 配套练习并达到 80% 掌握度",
                ],
            )
        )

    summary = (
        f"围绕目标「{learning_goal}」规划 {target_weeks} 周学习路径（每周约 {weekly_hours} 小时）。"
    )
    if feedback:
        summary += f" 已根据反馈调整：{feedback}"

    return LLMPlanDraft(
        title=f"{target_weeks} 周计算机核心能力冲刺计划",
        goal_summary=summary,
        items=items,
    )


def _sanitize_draft(
    draft: LLMPlanDraft | _RawLLMPlanDraft,
    candidate_nodes: list[CandidateNodeInfo],
    target_weeks: int,
) -> LLMPlanDraft:
    """二次校验大模型输出：剔除幻觉与重复节点，并用 Kahn 拓扑排序与周次单调校准消除前置倒挂."""
    valid_codes = {node["code"] for node in candidate_nodes}
    seen_codes: set[str] = set()
    dedup_items: list[LLMPlanItem] = []

    for item in draft.items:
        if item.node_code not in valid_codes or item.node_code in seen_codes:
            continue
        seen_codes.add(item.node_code)
        clamped_week = min(target_weeks, max(1, item.week_number))
        dedup_items.append(item.model_copy(update={"week_number": clamped_week}))

    if not dedup_items:
        raise ValueError("大模型生成的计划项均不在候选知识点清单内")

    ancestors_map = _build_ancestor_map(candidate_nodes)
    item_by_code = {it.node_code: it for it in dedup_items}
    ordered_codes = _kahn_topological_order(
        [it.node_code for it in dedup_items],
        priority_key={it.node_code: (it.week_number, idx) for idx, it in enumerate(dedup_items)},
        ancestors_map=ancestors_map,
    )

    clean_items: list[LLMPlanItem] = []
    assigned_weeks: dict[str, int] = {}
    for code in ordered_codes:
        item = item_by_code[code]
        min_prereq_week = max(
            (assigned_weeks[anc] for anc in ancestors_map.get(code, ()) if anc in assigned_weeks),
            default=1,
        )
        final_week = min(target_weeks, max(item.week_number, min_prereq_week))
        assigned_weeks[code] = final_week
        clean_items.append(item.model_copy(update={"week_number": final_week}))

    return LLMPlanDraft(
        title=draft.title,
        goal_summary=draft.goal_summary,
        items=clean_items,
    )


async def generate_plan(state: PlannerState) -> dict[str, Any]:
    """Planner 核心节点：生成初版学习计划，或根据 HITL 反馈重排计划."""
    version = state.get("version", 1)
    learning_goal = state.get("learning_goal") or "系统掌握计算机核心高频考点与 Agent 工程实战"
    target_weeks = state.get("target_weeks", 4)
    weekly_hours = state.get("weekly_hours", 15)
    learner_profile = state.get("learner_profile") or {}
    candidate_nodes = state.get("candidate_nodes") or []
    previous_draft = state.get("draft_plan")
    feedback = state.get("feedback")

    if not candidate_nodes:
        raise ValueError("PlannerState 缺少候选知识点 candidate_nodes")

    draft: LLMPlanDraft | None = None
    if settings.has_llm_key:
        user_sections = [
            f"【学习目标】\n{learning_goal}",
            f"【计划周期】共 {target_weeks} 周，每周可投入 {weekly_hours} 小时",
            f"【学生画像】\n{json.dumps(learner_profile, ensure_ascii=False, indent=2)}",
            f"【候选知识点清单（只能从中选择 node_code）】\n{json.dumps(candidate_nodes, ensure_ascii=False, indent=2)}",
        ]
        if previous_draft and feedback:
            user_sections.append(
                f"【上一版计划草稿（第 {version - 1} 版）】\n"
                f"{json.dumps(previous_draft, ensure_ascii=False, indent=2)}"
            )
            user_sections.append(f"【学生本次打回修改意见】\n{feedback}")

        try:
            llm = get_chat_model(temperature=0.2, streaming=False)
            structured_llm = llm.with_structured_output(_RawLLMPlanDraft, method="function_calling")
            raw_draft = await structured_llm.ainvoke(
                [
                    SystemMessage(content=_PLANNER_SYSTEM_PROMPT),
                    HumanMessage(content="\n\n".join(user_sections)),
                ]
            )
            draft = _sanitize_draft(raw_draft, candidate_nodes, target_weeks)
        except Exception as exc:
            logging.getLogger("cs_mentor.planner").warning(
                "Planner 云端模型调用失败，自动降级为 Kahn 拓扑离线排课: %s", exc
            )

    if draft is None:
        draft = _build_fallback_draft(
            candidate_nodes,
            learning_goal=learning_goal,
            target_weeks=target_weeks,
            weekly_hours=weekly_hours,
            feedback=feedback,
        )

    return {
        "version": version,
        "draft_plan": draft.model_dump(),
        "approved": False,
    }


async def human_review(state: PlannerState) -> dict[str, Any]:
    current_version = state.get("version", 1)

    # 暂停点
    decision = interrupt(
        {
            "version": current_version,
            "draft_plan": state["draft_plan"],
        }
    )
    # 等待command
    approved = bool(decision.get("approved", False))
    raw_feedback = decision.get("feedback")
    feedback = str(raw_feedback).strip() if raw_feedback else None

    if approved:
        return {
            "approved": True,
            "feedback": feedback,
        }

    history = [{"version": current_version, "feedback": feedback}]
    return {
        "approved": False,
        "feedback": feedback,
        "feedback_history": history,
        "version": current_version + 1,
    }


def route_after_review(state: PlannerState) -> Literal["generate_plan", "__end__"]:
    if state.get("approved"):
        return END
    return "generate_plan"


# 组装图
_compiled_planner_graph = None


def build_planner_graph(checkpoint: BaseCheckpointSaver | None = None):
    builder = StateGraph(PlannerState)

    builder.add_node("generate_plan", generate_plan)
    builder.add_node("human_review", human_review)

    builder.add_edge(START, "generate_plan")
    builder.add_edge("generate_plan", "human_review")
    builder.add_conditional_edges("human_review", route_after_review)

    saver = get_checkpointer() if checkpoint is None else checkpoint
    return builder.compile(checkpointer=saver)


def get_planner_graph():
    global _compiled_planner_graph
    saver = get_checkpointer()
    if _compiled_planner_graph is None or _compiled_planner_graph.checkpointer is not saver:
        _compiled_planner_graph = build_planner_graph(saver)
    return _compiled_planner_graph
