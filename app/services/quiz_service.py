import json
import logging
import uuid
from datetime import UTC, datetime, timedelta

from langchain_core.messages import HumanMessage, SystemMessage
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.llm import get_chat_model
from app.models.knowledge import KnowledgeNode
from app.models.quiz import QuizQuestion
from app.repositories.knowledge_repo import KnowledgeRepository
from app.repositories.plan_repo import PlanRepository
from app.repositories.quiz_repo import QuizRepository
from app.schemas.knowledge import RetrievedChunkItem, RetrieveRequest
from app.schemas.quiz import (
    LLMAnswerEvaluation,
    LLMGeneratedQuestion,
    QuestionType,
    QuizEvaluationRead,
    QuizGenerateRequest,
    QuizOptionItem,
    QuizQuestionPublicRead,
    QuizSubmitRequest,
)
from app.services.rag.pipeline import AgenticRagPipeline

_QUIZ_SYSTEM_PROMPT = """你是 CS-Mentor 计算机专业智能出题教练。
请严格基于给定的【知识点信息】与【知识库参考证据】生成一道高质量测试题，并给出标准答案与 3~5 条可逐项核对的采分点（scoring_rubric）。

硬性要求：
1. 若 question_type 为 "single_choice"，options 必须提供 A、B、C、D 四个选项，且仅有一个最优解；其他题型 options 必须为 null。
2. 题目难度必须匹配目标 difficulty（1=基础概念，3=核心机制与常见面试题，5=高并发/边界深挖场景）。
3. 若提供了学生【历史常见误区】，请在题干或选项设计中有针对性地检验该误区是否已澄清。
4. scoring_rubric 每条必须简明具体（包含关键技术术语或因果机制），便于判卷节点逐条核对。"""

_EVALUATOR_SYSTEM_PROMPT = """你是 CS-Mentor 技术面试与答卷诊断专家（Evaluator）。
请严格对照题目的【标准参考答案】与【采分点 Rubric】评估学生作答，禁止凭空放水或脱离采分点扣分。

评分与动作建议准则：
1. 逐条核对 scoring_rubric，将学生已答出的归入 matched_points，未答出或表述不全的归入 missing_points。
2. 若学生回答中存在事实性错误或概念混淆，精准提炼到 misconceptions（若只是漏答但无错误概念，misconceptions 留空列表）。
3. score 范围 0~100；通常 score >= 60 时 is_correct 为 true，否则为 false。
4. next_action 选择规则：score >= 80 选 "advance"；40 <= score < 80 选 "review_concept"；score < 40 选 "retry_easier"。"""


class ResourceNotFoundError(LookupError):
    """请求的目标知识点、题目或关联计划不存在."""


def pick_adaptive_difficulty(node_difficulty: int, mastery_score: float | None) -> int:
    """根据用户当前知识点掌握度动态计算目标出题难度 (1~5)."""
    if mastery_score is None or mastery_score < 0.35:
        return max(1, node_difficulty - 1)
    if mastery_score >= 0.75:
        return min(5, node_difficulty + 1)
    return min(5, max(1, node_difficulty))


def compute_mastery_update(
    *,
    mastery_before: float,
    practice_count: int,
    score: float,
    difficulty: int,
) -> tuple[float, float, datetime]:
    """基于难度加权 EMA 更新掌握度 (0~1)、置信度 (0~1) 与下次复习时间."""
    perf = min(1.0, max(0.0, score / 100.0))
    difficulty_factor = 0.85 + 0.05 * min(5, max(1, difficulty))
    weighted_target = min(1.0, perf * difficulty_factor)

    alpha = 0.55 if practice_count == 0 else 0.35
    mastery_after = round(
        min(1.0, max(0.0, (1.0 - alpha) * mastery_before + alpha * weighted_target)),
        4,
    )
    confidence_after = round(min(1.0, (practice_count + 1) / 5.0), 4)

    now = datetime.now(UTC)
    if score >= 85:
        review_delta = timedelta(days=7)
    elif score >= 60:
        review_delta = timedelta(days=3)
    else:
        review_delta = timedelta(days=1)

    return mastery_after, confidence_after, now + review_delta


def _build_fallback_question(
    node: KnowledgeNode,
    *,
    question_type: QuestionType,
    difficulty: int,
    chunks: list[RetrievedChunkItem],
) -> LLMGeneratedQuestion:
    """未配置 LLM_API_KEY 时的确定性离线出题兜底."""
    concepts = list(node.key_concepts or []) or [node.name, "底层原理", "核心机制"]
    evidence_snippet = (
        chunks[0].content[:240].strip() if chunks else (node.description or node.name)
    )

    rubric = [f"准确阐明「{c}」在 {node.name} 中的作用与机制" for c in concepts[:4]]
    if len(rubric) < 2:
        rubric.append(f"结合实际工程或高频追问场景说明 {node.name} 的边界条件")

    if question_type == "single_choice":
        options = [
            QuizOptionItem(
                key="A", text=f"围绕 {', '.join(concepts[:2])} 构建核心机制（正确表述）"
            ),
            QuizOptionItem(key="B", text=f"{node.name} 完全不涉及任何并发或状态开销"),
            QuizOptionItem(key="C", text=f"{node.name} 只能在线性扫描且无索引场景下生效"),
            QuizOptionItem(key="D", text=f"{node.name} 与 {node.subject} 底层数据结构无关"),
        ]
        ref_answer = f"正确答案：A。解析：{evidence_snippet}"
        stem = f"【难度 {difficulty}】关于「{node.name}」的核心机制，下列哪项表述最准确？"
    else:
        options = None
        ref_answer = f"核心要点（{', '.join(concepts)}）：{evidence_snippet}"
        stem = (
            f"【难度 {difficulty}】请结合底层实现原理，阐述「{node.name}」的核心工作机制，"
            f"并重点说明 {', '.join(concepts[:3])} 是如何协同工作的？"
        )

    return LLMGeneratedQuestion(
        question_type=question_type,
        difficulty=difficulty,
        question_text=stem,
        options=options,
        reference_answer=ref_answer,
        scoring_rubric=rubric,
    )


def _build_fallback_evaluation(
    question: QuizQuestion,
    user_answer: str,
) -> LLMAnswerEvaluation:
    """未配置 LLM_API_KEY 时的确定性规则判卷兜底."""
    cleaned = user_answer.strip()
    lower_ans = cleaned.lower()

    if question.question_type == "single_choice":
        picked_a = lower_ans.startswith("a") or "选a" in lower_ans or "答案a" in lower_ans
        score = 100.0 if picked_a else 20.0
        matched = list(question.scoring_rubric) if picked_a else []
        missing = [] if picked_a else list(question.scoring_rubric)
    else:
        concepts = list(question.knowledge_node.key_concepts or [])
        matched: list[str] = []
        missing: list[str] = []
        for idx, point in enumerate(question.scoring_rubric):
            kw = concepts[idx].lower() if idx < len(concepts) else ""
            if (kw and kw in lower_ans) or any(
                tok.lower() in lower_ans for tok in point.split() if len(tok) >= 2
            ):
                matched.append(point)
            else:
                missing.append(point)
        ratio = len(matched) / max(1, len(question.scoring_rubric))
        length_bonus = 15.0 if len(cleaned) >= 25 else 0.0
        score = round(min(100.0, ratio * 85.0 + length_bonus), 1)

    is_correct = score >= 60.0
    if score >= 80.0:
        next_action = "advance"
        feedback = "回答覆盖了核心采分点，机制阐述清晰，可以进入更高难度或下一阶段学习。"
    elif score >= 40.0:
        next_action = "review_concept"
        feedback = "已掌握部分核心概念，但仍遗漏关键机制细节，建议对照参考答案复盘遗漏采分点。"
    else:
        next_action = "retry_easier"
        feedback = "当前回答尚未命中核心机制要点，建议先回看知识库基础概念后再降低难度重练。"

    return LLMAnswerEvaluation(
        score=score,
        is_correct=is_correct,
        matched_points=matched,
        missing_points=missing,
        misconceptions=[],
        feedback=feedback,
        next_action=next_action,
    )


class QuizService:
    """Quiz 智能出题与 Evaluator 结构化诊断领域服务."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.knowledge_repo = KnowledgeRepository(session)
        self.quiz_repo = QuizRepository(session)
        self.plan_repo = PlanRepository(session)

    async def generate_question(
        self,
        *,
        user_id: uuid.UUID,
        req: QuizGenerateRequest,
    ) -> QuizQuestionPublicRead:
        node = await self.knowledge_repo.get_node_by_code(
            req.knowledge_node_code
        )  # 为什么用await异步而不是同步呢
        if node is None:
            raise ResourceNotFoundError(f"知识点编码不存在：{req.knowledge_node_code}")

        if req.plan_item_id is not None:
            plan_item = await self.quiz_repo.get_user_plan_item(req.plan_item_id, user_id=user_id)
            if plan_item is None:
                raise ResourceNotFoundError("关联的学习计划项不存在或无权访问")
            if plan_item.knowledge_node_id != node.id:
                raise ValueError("关联的学习计划项与所选知识点不一致")

        mastery = await self.quiz_repo.get_mastery(user_id=user_id, knowledge_node_id=node.id)
        mastery_score = mastery.mastery_score if mastery is not None else None
        misconceptions = list(mastery.common_misconceptions or []) if mastery is not None else []
        target_difficulty = (
            req.difficulty
            if req.difficulty is not None
            else pick_adaptive_difficulty(node.difficulty, mastery_score)
        )

        # 调用 Agentic RAG 检索知识切片防幻觉（若该节点暂无直属切片，自动退回按学科召回）
        rag = AgenticRagPipeline(self.session)
        rag_query = f"{node.name} {' '.join(node.key_concepts or [])}".strip()
        retrieve_resp = await rag.retrieve(
            RetrieveRequest(
                query=rag_query,
                subject=node.subject,
                knowledge_node_code=node.code,
                top_k=3,
            )
        )
        if not retrieve_resp.items:
            retrieve_resp = await rag.retrieve(
                RetrieveRequest(query=rag_query, subject=node.subject, top_k=3)
            )

        chunks = retrieve_resp.items
        source_chunk_ids = [str(c.chunk_id) for c in chunks]

        draft: LLMGeneratedQuestion | None = None
        if settings.has_llm_key:
            evidence_text = (
                "\n\n".join(
                    f"[证据 {i}] 《{c.document_title}》({c.heading_path})\n{c.content}"
                    for i, c in enumerate(chunks, start=1)
                )
                if chunks
                else "（本地知识库暂无直接切片，请依据该知识点通用计算机科学标准原理命题）"
            )
            prompt_sections = [
                f"【目标知识点】{node.name} (code={node.code}, subject={node.subject})",
                f"【核心概念】{', '.join(node.key_concepts or []) or node.name}",
                f"【命题参数】question_type={req.question_type}, difficulty={target_difficulty}",
                f"【知识库参考证据】\n{evidence_text}",
            ]
            if misconceptions:
                prompt_sections.append(
                    f"【该学生历史常见误区（请针对性设问检验）】\n{json.dumps(misconceptions, ensure_ascii=False)}"
                )

            try:
                llm = get_chat_model(temperature=0.3, streaming=False)
                structured_llm = llm.with_structured_output(
                    LLMGeneratedQuestion,
                    method="function_calling",
                )
                raw_draft: LLMGeneratedQuestion = await structured_llm.ainvoke(
                    [
                        SystemMessage(content=_QUIZ_SYSTEM_PROMPT),
                        HumanMessage(content="\n\n".join(prompt_sections)),
                    ]
                )
                normalized_options = (
                    raw_draft.options if req.question_type == "single_choice" else None
                )
                draft = raw_draft.model_copy(
                    update={
                        "question_type": req.question_type,
                        "difficulty": target_difficulty,
                        "options": normalized_options,
                    }
                )
            except Exception as exc:
                logging.getLogger("cs_mentor.quiz").warning(
                    "Quiz 云端命题失败，自动降级为本地确定性命题: %s", exc
                )

        if draft is None:
            draft = _build_fallback_question(
                node,
                question_type=req.question_type,
                difficulty=target_difficulty,
                chunks=chunks,
            )

        question = await self.quiz_repo.create_question(
            knowledge_node_id=node.id,
            created_by_user_id=user_id,
            plan_item_id=req.plan_item_id,
            draft=draft,
            source_chunk_ids=source_chunk_ids,
            metadata_json={
                "knowledge_node_code": node.code,
                "adaptive_mastery_before": mastery_score,
            },
        )
        return QuizQuestionPublicRead.model_validate(question)

    async def submit_answer(
        self,
        *,
        user_id: uuid.UUID,
        question_id: uuid.UUID,
        req: QuizSubmitRequest,
    ) -> QuizEvaluationRead:
        question = await self.quiz_repo.get_question_by_id(question_id)
        if question is None or question.created_by_user_id != user_id:
            raise ResourceNotFoundError("测验题目不存在")

        if req.plan_id is not None:
            plan = await self.plan_repo.get_by_id(req.plan_id, user_id=user_id)
            if plan is None:
                raise ResourceNotFoundError("关联的学习计划不存在或无权访问")
            if question.plan_item is not None and question.plan_item.plan_id != plan.id:
                raise ValueError("关联的学习计划与题目所属计划项不一致")

        evaluation: LLMAnswerEvaluation | None = None
        if settings.has_llm_key:
            eval_sections = [
                f"【所属知识点】{question.knowledge_node.name} (难度 {question.difficulty})",
                f"【题型】{question.question_type}",
                f"【题干】\n{question.question_text}",
            ]
            if question.options:
                eval_sections.append(
                    f"【选项】\n{json.dumps(question.options, ensure_ascii=False, indent=2)}"
                )
            eval_sections.extend(
                [
                    f"【标准参考答案】\n{question.reference_answer}",
                    f"【采分点 Rubric】\n{json.dumps(question.scoring_rubric, ensure_ascii=False, indent=2)}",
                    f"【学生作答】\n{req.user_answer}",
                ]
            )
            try:
                llm = get_chat_model(temperature=0.0, streaming=False)
                structured_eval = llm.with_structured_output(
                    LLMAnswerEvaluation,
                    method="function_calling",
                )
                evaluation = await structured_eval.ainvoke(
                    [
                        SystemMessage(content=_EVALUATOR_SYSTEM_PROMPT),
                        HumanMessage(content="\n\n".join(eval_sections)),
                    ]
                )
            except Exception as exc:
                logging.getLogger("cs_mentor.quiz").warning(
                    "Quiz 云端判卷失败，自动降级为本地规则判卷: %s", exc
                )

        if evaluation is None:
            evaluation = _build_fallback_evaluation(question, req.user_answer)

        existing_mastery = await self.quiz_repo.get_mastery(
            user_id=user_id,
            knowledge_node_id=question.knowledge_node_id,
        )
        mastery_before = existing_mastery.mastery_score if existing_mastery is not None else 0.0
        practice_count = existing_mastery.practice_count if existing_mastery is not None else 0

        mastery_after, confidence_after, next_review_at = compute_mastery_update(
            mastery_before=mastery_before,
            practice_count=practice_count,
            score=evaluation.score,
            difficulty=question.difficulty,
        )

        attempt = await self.quiz_repo.save_attempt_and_update_mastery(
            user_id=user_id,
            question=question,
            user_answer=req.user_answer,
            evaluation=evaluation,
            mastery_before=mastery_before,
            mastery_after=mastery_after,
            confidence_after=confidence_after,
            next_review_at=next_review_at,
            plan_id=req.plan_id,
            time_spent_seconds=req.time_spent_seconds,
        )

        return QuizEvaluationRead(
            attempt_id=attempt.id,
            question_id=question.id,
            knowledge_node_id=question.knowledge_node_id,
            score=attempt.score,
            is_correct=attempt.is_correct,
            matched_points=attempt.matched_points,
            missing_points=attempt.missing_points,
            misconceptions=attempt.misconceptions,
            feedback=attempt.feedback,
            next_action=attempt.next_action,
            mastery_before=mastery_before,
            mastery_after=mastery_after,
            reference_answer=question.reference_answer,
            scoring_rubric=question.scoring_rubric,
            created_at=attempt.created_at,
        )
