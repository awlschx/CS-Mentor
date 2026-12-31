import json
import logging
from typing import Any, Literal, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.constants import END, START
from langgraph.graph import StateGraph
from langgraph.types import interrupt

from app.agents.checkpointer import get_checkpointer
from app.core.config import settings
from app.core.llm import get_chat_model
from app.schemas.interview import (
    InterviewDimensionScore,
    InterviewReviewTask,
    LLMInterviewEvaluation,
    LLMInterviewQuestion,
    LLMInterviewReport,
)
from app.services.rag.tokenizer import extract_index_tokens

MAX_FOLLOWUP_DEPTH = 2

_INTERVIEWER_SYSTEM_PROMPT = """你是 CS-Mentor 资深技术面试官。
请围绕给定的【目标岗位】、【当前考察知识点】以及可选的【候选人简历快照】设计一道有区分度的技术面试主问题。

硬性要求：
1. 问题难度匹配目标 difficulty（1~2 考察基础概念，3 考察底层机制与对比，4~5 考察高并发/故障排查/架构权衡）。
2. 若【候选人简历快照】中有可自然结合的项目经历或技术栈，结合项目场景提问并将引用的简历片段写入 resume_anchor；无法自然结合时直接提问，resume_anchor 置为 null。
3. 若候选人在该考点有【历史常见误区】，在设问角度上检验该误区是否已厘清。
4. scoring_rubric 给出 3~4 条简明、可逐项核对的技术采分点。"""

_FOLLOWUP_SYSTEM_PROMPT = """你是 CS-Mentor 资深技术面试官，正在对候选人刚才的回答进行深挖追问。
请紧密围绕【本考点已进行的对话】与评分指出的【追问切入点 followup_reason】，提出一道短小锋利的追问题。

硬性要求：
1. 顺着刚暴露的漏洞、模糊表述或遗漏机制继续深挖，不要重复原题干，也不要切换到无关的新考点。
2. scoring_rubric 给出 2~3 条针对本次追问的具体核对要点，resume_anchor 默认置为 null。"""

_EVALUATOR_SYSTEM_PROMPT = """你是 CS-Mentor 技术面试隐式评估专家（Implicit Evaluator）。
请严格对照本题的【采分点 scoring_rubric】与【考察知识点】，对候选人回答做客观诊断。

评分与追问准则：
1. 逐项核对 scoring_rubric，已准确答出的放入 matched_points，漏答或含糊带过的放入 missing_points。
2. 存在事实性错误或概念混淆时提炼进 misconceptions；仅漏答无错误概念时留空列表。
3. score 为 0~100 百分制得分，feedback 结合候选人原话给出具体点评。
4. 若回答浅尝辄止或遗漏核心采分点（通常 score < 80 或有明显漏洞），在 followup_reason 中写明最值得追问的 1 个具体疑点；回答已扎实充分时 followup_reason 必须为 null。"""

_REPORT_SYSTEM_PROMPT = """你是 CS-Mentor 技术面试委员会主评官。
请根据整场模拟面试的【逐次问答与内部评估记录】，生成客观、可落地的结场复盘报告。

硬性要求：
1. summary 总结候选人的技术亮点、主要短板与改进建议。
2. dimension_scores 从「核心概念准确性」、「底层原理深度」、「工程实践与表达」等维度给出百分制评分。
3. review_tasks 针对失分或遗漏考点给出可执行复习动作；node_code 只能取自【可选知识点编码清单】，无对应编码时置为 null。"""


class InterviewTopicInfo(TypedDict, total=False):
    node_id: str | None
    code: str
    name: str
    subject: str
    difficulty: int
    key_concepts: list[str]
    evidence_snippet: str
    common_misconceptions: list[str]


class InterviewTurnRecord(TypedDict):
    turn_index: int
    followup_depth: int
    is_followup: bool
    node_id: str | None
    node_code: str | None
    node_name: str | None
    subject: str | None
    difficulty: int
    question: str
    scoring_rubric: list[str]
    resume_anchor: str | None
    answer: str | None
    evaluation: dict[str, Any] | None


class InterviewState(TypedDict, total=False):
    target_role: str
    max_turns: int
    current_turn: int
    current_difficulty: int
    followup_depth: int
    followup_reason: str | None
    resume_snapshot: dict[str, Any] | None
    candidate_topics: list[InterviewTopicInfo]
    current_topic: InterviewTopicInfo
    turns: list[InterviewTurnRecord]
    early_exit: bool
    report: dict[str, Any] | None


async def wait_for_answer(state: InterviewState) -> dict[str, Any]:
    """挂起状态图等待候选人提交回答，或响应主动提前结束指令。"""
    turns = list(state.get("turns") or [])
    if not turns:
        raise ValueError("wait_for_answer 缺少待作答的面试题目")

    pending = turns[-1]
    decision = interrupt(
        {
            "turn_index": pending["turn_index"],
            "followup_depth": pending["followup_depth"],
            "is_followup": pending["is_followup"],
            "question": pending["question"],
        }
    )

    if isinstance(decision, dict) and decision.get("early_exit"):
        return {"early_exit": True}

    raw_answer = decision.get("answer", "") if isinstance(decision, dict) else str(decision)
    cleaned_answer = str(raw_answer).strip()
    if not cleaned_answer:
        raise ValueError("候选人回答不能为空")

    turns[-1] = {
        **pending,
        "answer": cleaned_answer,
    }
    return {
        "turns": turns,
        "early_exit": False,
    }


def route_after_wait(
    state: InterviewState,
) -> Literal["evaluate_answer", "generate_report"]:
    """正常交卷进入隐式评分；主动提前结束则跳过评分直接生成结场报告。"""
    if state.get("early_exit"):
        return "generate_report"
    return "evaluate_answer"


def route_after_answer(
    state: InterviewState,
) -> Literal["ask_followup", "next_question", "generate_report"]:
    """评分完成时决定下一跳：一轮对应一个考点，同轮追问不占用轮数。"""
    followup_reason = state.get("followup_reason")
    if (
        followup_reason
        and followup_reason.strip()
        and state.get("followup_depth", 0) < MAX_FOLLOWUP_DEPTH
    ):
        return "ask_followup"

    if state["current_turn"] >= state["max_turns"]:
        return "generate_report"

    return "next_question"


def _adjust_difficulty(
    current_difficulty: int,
    turns: list[InterviewTurnRecord],
    prev_turn_index: int,
) -> int:
    """按上一考点各次已评分问答的平均分动态升降难度（范围 1~5）。"""
    base = min(5, max(1, current_difficulty))
    scores = [
        float(t["evaluation"]["score"])
        for t in turns
        if t["turn_index"] == prev_turn_index
        and t.get("evaluation") is not None
        and "score" in t["evaluation"]
    ]
    if not scores:
        return base

    avg_score = sum(scores) / len(scores)
    if avg_score >= 80.0:
        return min(5, base + 1)
    if avg_score < 50.0:
        return max(1, base - 1)
    return base


def _select_next_topic(
    candidate_topics: list[InterviewTopicInfo],
    *,
    asked_codes: set[str],
    target_difficulty: int,
    target_role: str,
) -> InterviewTopicInfo:
    """过滤已考考点，按「难度贴近度 -> 历史误区数量 -> 原推荐顺序」选出下一考点。"""
    if not candidate_topics:
        return {
            "node_id": None,
            "code": "cs.general",
            "name": f"{target_role} 核心工程能力",
            "subject": "llm_agent",
            "difficulty": target_difficulty,
            "key_concepts": ["系统架构边界", "性能与一致性权衡"],
            "evidence_snippet": "",
            "common_misconceptions": [],
        }

    pool = [t for t in candidate_topics if t.get("code") not in asked_codes]
    if not pool:
        pool = list(candidate_topics)

    _, chosen = min(
        enumerate(pool),
        key=lambda pair: (
            abs(int(pair[1].get("difficulty", 3)) - target_difficulty),
            -len(pair[1].get("common_misconceptions") or []),
            pair[0],
        ),
    )
    return chosen


def _extract_resume_anchor(
    resume_snapshot: dict[str, Any] | None,
    topic: InterviewTopicInfo,
) -> str | None:
    """离线模式下从简历快照中匹配可关联的项目或技能描述。"""
    if not resume_snapshot:
        return None

    projects = resume_snapshot.get("projects")
    topic_terms = {
        tok.lower()
        for tok in [
            topic.get("subject", ""),
            topic.get("name", ""),
            *(topic.get("key_concepts") or []),
        ]
        if tok
    }

    if isinstance(projects, list):
        for proj in projects:
            if isinstance(proj, dict):
                name = str(proj.get("name") or "").strip()
                summary = str(proj.get("summary") or proj.get("role") or "").strip()
                techs = " ".join(str(x) for x in (proj.get("tech_stack") or []))
                blob = f"{name} {summary} {techs}".lower()
                if name and (not topic_terms or any(term in blob for term in topic_terms)):
                    return f"项目「{name}」" + (f"：{summary[:60]}" if summary else "")
        first_proj = projects[0] if projects else None
        if isinstance(first_proj, dict) and first_proj.get("name"):
            return f"项目「{str(first_proj['name']).strip()}」"

    skills = resume_snapshot.get("tech_stack") or resume_snapshot.get("skills")
    if isinstance(skills, list) and skills:
        joined = "、".join(str(s).strip() for s in skills[:4] if str(s).strip())
        if joined:
            return f"简历技术栈：{joined}"

    return None


async def _generate_main_question(
    *,
    topic: InterviewTopicInfo,
    turn_index: int,
    max_turns: int,
    difficulty: int,
    target_role: str,
    resume_snapshot: dict[str, Any] | None,
) -> LLMInterviewQuestion:
    """调用大模型（或无 Key 离线模板）生成当前考点的主问题与采分点。"""
    if settings.has_llm_key:
        sections = [
            f"【目标岗位】{target_role}",
            f"【当前轮次与目标难度】第 {turn_index} / {max_turns} 轮，目标难度 {difficulty}/5",
            f"【考察知识点】\n{json.dumps(topic, ensure_ascii=False, indent=2)}",
        ]
        if resume_snapshot:
            sections.append(
                f"【候选人简历快照】\n{json.dumps(resume_snapshot, ensure_ascii=False, indent=2)}"
            )
        try:
            llm = get_chat_model(temperature=0.4, streaming=False)
            structured_llm = llm.with_structured_output(
                LLMInterviewQuestion, method="function_calling"
            )
            return await structured_llm.ainvoke(
                [
                    SystemMessage(content=_INTERVIEWER_SYSTEM_PROMPT),
                    HumanMessage(content="\n\n".join(sections)),
                ]
            )
        except Exception as exc:
            logging.getLogger("cs_mentor.interview").warning(
                "面试主问题云端生成失败，自动降级为本地确定性命题: %s", exc
            )

    name = topic.get("name") or "计算机核心机制"
    concepts = [c.strip() for c in (topic.get("key_concepts") or []) if c.strip()] or [
        name,
        "底层实现原理",
        "边界与权衡",
    ]
    rubric = [f"准确阐明「{c}」在 {name} 中的核心机制" for c in concepts[:3]]
    if len(rubric) < 2:
        rubric.append(f"结合工程场景分析 {name} 的性能或异常边界")
    anchor = _extract_resume_anchor(resume_snapshot, topic)
    prefix = f"结合你在{anchor}中的实践，" if anchor else f"在{target_role}场景下，"
    return LLMInterviewQuestion(
        question=(
            f"{prefix}请系统讲讲「{name}」的工作原理，并重点说明 "
            f"{'、'.join(concepts[:3])} 是如何协同解决核心问题的？（难度 {difficulty}/5）"
        ),
        scoring_rubric=rubric,
        resume_anchor=anchor,
    )


async def _generate_followup_question(
    *,
    topic: InterviewTopicInfo,
    same_topic_history: list[dict[str, Any]],
    followup_reason: str,
    followup_depth: int,
    target_role: str,
) -> LLMInterviewQuestion:
    """调用大模型（或无 Key 离线模板）围绕 followup_reason 生成深挖追问题。"""
    if settings.has_llm_key:
        sections = [
            f"【目标岗位】{target_role}",
            f"【当前考察知识点】\n{json.dumps(topic, ensure_ascii=False, indent=2)}",
            f"【本考点已进行的对话】\n{json.dumps(same_topic_history, ensure_ascii=False, indent=2)}",
            f"【本次追问切入点 (第 {followup_depth}/{MAX_FOLLOWUP_DEPTH} 次追问)】\n{followup_reason}",
        ]
        try:
            llm = get_chat_model(temperature=0.3, streaming=False)
            structured_llm = llm.with_structured_output(
                LLMInterviewQuestion, method="function_calling"
            )
            return await structured_llm.ainvoke(
                [
                    SystemMessage(content=_FOLLOWUP_SYSTEM_PROMPT),
                    HumanMessage(content="\n\n".join(sections)),
                ]
            )
        except Exception as exc:
            logging.getLogger("cs_mentor.interview").warning(
                "面试追问云端生成失败，自动降级为本地确定性追问: %s", exc
            )

    name = topic.get("name") or "当前考点"
    concepts = [c.strip() for c in (topic.get("key_concepts") or []) if c.strip()]
    focus = concepts[min(followup_depth, len(concepts) - 1)] if concepts else name
    clean_reason = followup_reason.rstrip("。")
    return LLMInterviewQuestion(
        question=(
            f"追问一下：刚才你的回答中「{clean_reason}」。"
            f"如果进一步从「{focus}」的底层细节与边界条件来看，具体会发生什么？"
        ),
        scoring_rubric=[
            f"针对追问疑点补齐：{clean_reason}",
            f"清晰给出「{focus}」在边界场景下的具体行为或权衡依据",
        ],
        resume_anchor=None,
    )


async def next_question(state: InterviewState) -> dict[str, Any]:
    """生成开场第 1 题或切换到下一考点主问题（换题时轮次 +1、动态调难度、追问深度归零）。"""
    turns = list(state.get("turns") or [])
    target_role = state.get("target_role") or "Agent / 后端开发工程师"
    candidate_topics = list(state.get("candidate_topics") or [])
    resume_snapshot = state.get("resume_snapshot")

    if not turns:
        turn_index = max(1, int(state.get("current_turn", 1)))
        target_difficulty = min(5, max(1, int(state.get("current_difficulty", 3))))
    else:
        prev_turn = int(state.get("current_turn", 1))
        turn_index = prev_turn + 1
        target_difficulty = _adjust_difficulty(
            int(state.get("current_difficulty", 3)),
            turns,
            prev_turn,
        )

    asked_codes = {t["node_code"] for t in turns if t.get("node_code")}
    topic = _select_next_topic(
        candidate_topics,
        asked_codes=asked_codes,
        target_difficulty=target_difficulty,
        target_role=target_role,
    )
    generated = await _generate_main_question(
        topic=topic,
        turn_index=turn_index,
        max_turns=int(state.get("max_turns", 4)),
        difficulty=target_difficulty,
        target_role=target_role,
        resume_snapshot=resume_snapshot,
    )

    turns.append(
        {
            "turn_index": turn_index,
            "followup_depth": 0,
            "is_followup": False,
            "node_id": topic.get("node_id"),
            "node_code": topic.get("code"),
            "node_name": topic.get("name"),
            "subject": topic.get("subject"),
            "difficulty": target_difficulty,
            "question": generated.question,
            "scoring_rubric": list(generated.scoring_rubric),
            "resume_anchor": generated.resume_anchor,
            "answer": None,
            "evaluation": None,
        }
    )
    return {
        "current_turn": turn_index,
        "current_difficulty": target_difficulty,
        "followup_depth": 0,
        "followup_reason": None,
        "current_topic": topic,
        "turns": turns,
    }


async def ask_followup(state: InterviewState) -> dict[str, Any]:
    """围绕当前考点的回答漏洞继续深挖追问（轮次不变，followup_depth + 1）。"""
    turns = list(state.get("turns") or [])
    if not turns:
        raise ValueError("ask_followup 需要至少存在上一条已作答的记录")

    last_turn = turns[-1]
    turn_index = int(state["current_turn"])
    next_depth = int(state.get("followup_depth", 0)) + 1
    difficulty = int(state.get("current_difficulty", last_turn["difficulty"]))
    followup_reason = (state.get("followup_reason") or "请进一步展开底层实现细节").strip()
    topic = state.get("current_topic") or {
        "node_id": last_turn.get("node_id"),
        "code": last_turn.get("node_code") or "",
        "name": last_turn.get("node_name") or "当前考点",
        "subject": last_turn.get("subject") or "",
        "difficulty": difficulty,
        "key_concepts": [],
        "evidence_snippet": "",
    }
    same_topic_history = [
        {
            "followup_depth": t["followup_depth"],
            "question": t["question"],
            "answer": t["answer"],
        }
        for t in turns
        if t["turn_index"] == turn_index
    ]

    generated = await _generate_followup_question(
        topic=topic,
        same_topic_history=same_topic_history,
        followup_reason=followup_reason,
        followup_depth=next_depth,
        target_role=state.get("target_role") or "Agent / 后端开发工程师",
    )

    turns.append(
        {
            "turn_index": turn_index,
            "followup_depth": next_depth,
            "is_followup": True,
            "node_id": last_turn.get("node_id"),
            "node_code": last_turn.get("node_code"),
            "node_name": last_turn.get("node_name"),
            "subject": last_turn.get("subject"),
            "difficulty": difficulty,
            "question": generated.question,
            "scoring_rubric": list(generated.scoring_rubric),
            "resume_anchor": generated.resume_anchor,
            "answer": None,
            "evaluation": None,
        }
    )
    return {
        "followup_depth": next_depth,
        "followup_reason": None,
        "turns": turns,
    }


def _point_matches_answer(
    point: str,
    *,
    concept_hint: str,
    lower_answer: str,
    answer_tokens: set[str],
) -> bool:
    if concept_hint and concept_hint.lower() in lower_answer:
        return True
    point_tokens = [
        tok
        for tok in extract_index_tokens(point)
        if tok
        not in {"准确", "阐明", "核心", "机制", "作用", "结合", "说明", "场景", "针对", "补齐"}
    ]
    if not point_tokens:
        return len(lower_answer) >= 30
    overlap = sum(1 for tok in set(point_tokens) if tok in answer_tokens or tok in lower_answer)
    required = 1 if len(set(point_tokens)) <= 3 else 2
    return overlap >= required


async def _evaluate_turn_answer(
    *,
    turn: InterviewTurnRecord,
    topic: InterviewTopicInfo,
    target_role: str,
) -> LLMInterviewEvaluation:
    """调用大模型（或无 Key 规则核对）评估当次回答并给出是否追问的疑点。"""
    if settings.has_llm_key:
        sections = [
            f"【目标岗位】{target_role}",
            f"【考察知识点】\n{json.dumps(topic, ensure_ascii=False, indent=2)}",
            f"【面试题目】\n{turn['question']}",
            f"【本题采分点 scoring_rubric】\n{json.dumps(turn['scoring_rubric'], ensure_ascii=False)}",
            f"【候选人回答】\n{turn['answer']}",
        ]
        try:
            llm = get_chat_model(temperature=0.1, streaming=False)
            structured_llm = llm.with_structured_output(
                LLMInterviewEvaluation, method="function_calling"
            )
            return await structured_llm.ainvoke(
                [
                    SystemMessage(content=_EVALUATOR_SYSTEM_PROMPT),
                    HumanMessage(content="\n\n".join(sections)),
                ]
            )
        except Exception as exc:
            logging.getLogger("cs_mentor.interview").warning(
                "面试隐式评分云端调用失败，自动降级为本地规则核对: %s", exc
            )

    answer = (turn.get("answer") or "").strip()
    lower_ans = answer.lower()
    answer_tokens = set(extract_index_tokens(answer))
    concepts = list(topic.get("key_concepts") or [])
    rubric = list(turn.get("scoring_rubric") or [])

    matched: list[str] = []
    missing: list[str] = []
    for idx, point in enumerate(rubric):
        hint = concepts[idx] if idx < len(concepts) else ""
        if _point_matches_answer(
            point,
            concept_hint=hint,
            lower_answer=lower_ans,
            answer_tokens=answer_tokens,
        ):
            matched.append(point)
        else:
            missing.append(point)

    ratio = len(matched) / max(1, len(rubric))
    depth_bonus = 15.0 if len(answer) >= 45 else (5.0 if len(answer) >= 20 else 0.0)
    score = round(min(100.0, ratio * 85.0 + depth_bonus), 1)
    if any(phrase in lower_ans for phrase in ("不知道", "不清楚", "不会", "忘了")) and not matched:
        score = min(score, 20.0)

    if not missing and score >= 80.0:
        feedback = "回答结构清晰，准确覆盖了本题的核心机制与采分要点。"
        followup_reason = None
    elif missing:
        feedback = (
            f"已覆盖 {len(matched)}/{len(rubric)} 个采分点，但对「{missing[0]}」展开不够具体。"
        )
        followup_reason = f"尚未展开说明：{missing[0]}"
    else:
        feedback = "提到了关键术语，但底层执行流程与边界推导偏简略。"
        followup_reason = "核心术语有了，但缺少底层流程与边界条件的完整推导。"

    return LLMInterviewEvaluation(
        score=score,
        matched_points=matched,
        missing_points=missing,
        misconceptions=[],
        feedback=feedback,
        followup_reason=followup_reason,
    )


async def _synthesize_interview_report(
    *,
    answered_turns: list[InterviewTurnRecord],
    max_turns: int,
    target_role: str,
    valid_codes: set[str],
) -> LLMInterviewReport:
    """调用大模型（或无 Key 统计汇总）生成结场报告；0 作答时强制总分为 None。"""
    if not answered_turns:
        return LLMInterviewReport(
            summary=f"本次面向「{target_role}」的模拟面试在作答前提前结束，尚未产生可计分的回答记录。",
            overall_score=None,
            dimension_scores=[],
            review_tasks=[],
        )

    if settings.has_llm_key:
        sections = [
            f"【目标岗位】{target_role}",
            f"【有效作答次数】{len(answered_turns)}（总设定考点轮数：{max_turns}）",
            f"【可选知识点编码清单】\n{json.dumps(sorted(valid_codes), ensure_ascii=False)}",
            f"【逐次问答与内部评估记录】\n{json.dumps(answered_turns, ensure_ascii=False, indent=2)}",
        ]
        try:
            llm = get_chat_model(temperature=0.2, streaming=False)
            structured_llm = llm.with_structured_output(
                LLMInterviewReport, method="function_calling"
            )
            raw_report = await structured_llm.ainvoke(
                [
                    SystemMessage(content=_REPORT_SYSTEM_PROMPT),
                    HumanMessage(content="\n\n".join(sections)),
                ]
            )
            clean_tasks = [
                task.model_copy(
                    update={"node_code": task.node_code if task.node_code in valid_codes else None}
                )
                for task in raw_report.review_tasks
            ]
            overall = raw_report.overall_score
            if overall is None and raw_report.dimension_scores:
                overall = round(
                    sum(d.score for d in raw_report.dimension_scores)
                    / len(raw_report.dimension_scores),
                    1,
                )
            return raw_report.model_copy(
                update={"overall_score": overall, "review_tasks": clean_tasks}
            )
        except Exception as exc:
            logging.getLogger("cs_mentor.interview").warning(
                "结场报告云端生成失败，自动降级为本地统计汇总: %s", exc
            )

    all_scores = [float(t["evaluation"]["score"]) for t in answered_turns if t["evaluation"]]
    overall = round(sum(all_scores) / len(all_scores), 1)
    main_scores = [
        float(t["evaluation"]["score"])
        for t in answered_turns
        if not t["is_followup"] and t["evaluation"]
    ]
    followup_scores = [
        float(t["evaluation"]["score"])
        for t in answered_turns
        if t["is_followup"] and t["evaluation"]
    ]
    matched_cnt = sum(
        len(t["evaluation"].get("matched_points") or []) for t in answered_turns if t["evaluation"]
    )
    rubric_cnt = sum(len(t.get("scoring_rubric") or []) for t in answered_turns)
    coverage = round((matched_cnt / max(1, rubric_cnt)) * 100.0, 1)

    dimensions = [
        InterviewDimensionScore(
            name="核心概念准确性",
            score=round(sum(main_scores) / len(main_scores), 1) if main_scores else overall,
        ),
        InterviewDimensionScore(
            name="追问抗压与原理深度",
            score=round(sum(followup_scores) / len(followup_scores), 1)
            if followup_scores
            else overall,
        ),
        InterviewDimensionScore(name="采分点覆盖率", score=coverage),
    ]

    review_tasks: list[InterviewReviewTask] = []
    seen_keys: set[str] = set()
    for t in answered_turns:
        ev = t["evaluation"] or {}
        missing = list(ev.get("missing_points") or [])
        if not missing and float(ev.get("score", 100.0)) >= 80.0:
            continue
        raw_code = t.get("node_code")
        safe_code = raw_code if (raw_code and raw_code in valid_codes) else None
        dedup_key = safe_code or (t.get("node_name") or f"turn-{t['turn_index']}")
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)
        topic_title = t.get("node_name") or f"第 {t['turn_index']} 轮考点"
        detail = "；".join(missing[:2]) if missing else "结合具体工程场景补齐底层机制推导"
        review_tasks.append(
            InterviewReviewTask(
                title=f"复盘「{topic_title}」核心漏洞",
                suggestion=f"重点补齐：{detail}",
                node_code=safe_code,
            )
        )

    return LLMInterviewReport(
        summary=f"面向「{target_role}」共完成 {len(answered_turns)} 次有效问答，综合得分 {overall} 分。",
        overall_score=overall,
        dimension_scores=dimensions,
        review_tasks=review_tasks,
    )


async def evaluate_answer(state: InterviewState) -> dict[str, Any]:
    """隐式评估当次回答，写回内部诊断并输出追问疑点供 route_after_answer 决策。"""
    turns = list(state.get("turns") or [])
    if not turns or not turns[-1].get("answer"):
        raise ValueError("evaluate_answer 缺少已作答的当轮记录")

    current_turn_record = turns[-1]
    evaluation = await _evaluate_turn_answer(
        turn=current_turn_record,
        topic=state.get("current_topic") or {},
        target_role=state.get("target_role") or "Agent / 后端开发工程师",
    )
    turns[-1] = {
        **current_turn_record,
        "evaluation": evaluation.model_dump(),
    }
    return {
        "turns": turns,
        "followup_reason": evaluation.followup_reason,
    }


async def generate_report(state: InterviewState) -> dict[str, Any]:
    """汇总已作答轮次生成多维结场报告，并对复习任务的 node_code 做白名单清洗。"""
    turns = list(state.get("turns") or [])
    valid_codes = {
        code
        for code in (
            *(t.get("code") for t in (state.get("candidate_topics") or [])),
            *(t.get("node_code") for t in turns),
        )
        if code and code != "cs.general"
    }
    answered_turns = [t for t in turns if t.get("answer") and t.get("evaluation")]
    report = await _synthesize_interview_report(
        answered_turns=answered_turns,
        max_turns=int(state.get("max_turns", 4)),
        target_role=state.get("target_role") or "Agent / 后端开发工程师",
        valid_codes=valid_codes,
    )
    return {"report": report.model_dump()}


_compiled_interview_graph = None


def build_interview_graph(checkpoint: BaseCheckpointSaver | None = None):
    builder = StateGraph(InterviewState)

    builder.add_node("next_question", next_question)
    builder.add_node("ask_followup", ask_followup)
    builder.add_node("wait_for_answer", wait_for_answer)
    builder.add_node("evaluate_answer", evaluate_answer)
    builder.add_node("generate_report", generate_report)

    builder.add_edge(START, "next_question")
    builder.add_edge("next_question", "wait_for_answer")
    builder.add_edge("ask_followup", "wait_for_answer")
    builder.add_conditional_edges("wait_for_answer", route_after_wait)
    builder.add_conditional_edges("evaluate_answer", route_after_answer)
    builder.add_edge("generate_report", END)

    saver = get_checkpointer() if checkpoint is None else checkpoint
    return builder.compile(checkpointer=saver)


def get_interview_graph():
    global _compiled_interview_graph
    saver = get_checkpointer()
    if _compiled_interview_graph is None or _compiled_interview_graph.checkpointer is not saver:
        _compiled_interview_graph = build_interview_graph(saver)
    return _compiled_interview_graph
