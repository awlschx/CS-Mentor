import io
import json
import logging
import re
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from pypdf import PdfReader

from app.core.config import settings
from app.core.llm import get_chat_model
from app.schemas.profile import ParsedResume, ResumeProjectItem, SkillGapItem, SkillGapReport

logger = logging.getLogger("cs_mentor.resume")

MAX_RESUME_FILE_BYTES = 5 * 1024 * 1024  # 简历文件上传上限 5 MB


class ResumeFileValidationError(ValueError):
    """上传简历文件为空、体积超限、格式不支持或未能提取出有效文本。"""


_RESUME_PARSE_SYSTEM_PROMPT = """你是 CS-Mentor 计算机技术简历解析助手。
请从候选人提供的简历文本中提取真实出现过的技术栈与项目/实习经历，严禁编造原文未提及的项目或技术词。

提取准则：
1. tech_stack 只保留具体的编程语言、框架、数据库、中间件、协议与 AI/Agent 工程术语，统一规范大小写并去重。
2. projects 提取候选人的代表性项目或技术实习经历，summary 聚焦架构方案、核心难点与量化指标。
3. summary 用 1~2 句话客观概括候选人的主攻方向与技术栈特点。"""

_SKILL_GAP_SYSTEM_PROMPT = """你是 CS-Mentor 技术岗位能力差距诊断专家。
请综合对比【目标岗位 JD】、【候选人已解析简历】以及【候选人当前知识库考点掌握度账本】，输出严谨的岗位匹配度与能力缺口诊断报告。

诊断准则：
1. matched_strengths 只列举候选人简历真实具备、或当前知识库掌握度较高（>= 0.7）且契合 JD 的核心优势（2~5 条）。
2. skill_gaps 按对目标岗位的紧迫度排序（最多 5 项）：
   - 若缺口能对应到【可选知识库考点清单】中的某个考点，必须填写该考点的真实 node_code；
   - 若属于清单之外的纯工程栈缺口（如 JD 要求 Kafka / K8s 但知识库无对应节点），node_code 必须设为 null，严禁编造不存在的 node_code。
3. resume_probe_angles 站在技术面试官视角，结合 JD 要求与候选人简历项目经历，给出 2~4 个最可能被深挖追问的切入点。"""

# 常见计算机与 Agent 岗位技术术语词表（供无 LLM_API_KEY 时离线确定性提取）
_KNOWN_TECH_TERMS: tuple[tuple[str, str], ...] = (
    ("python", "Python"),
    ("fastapi", "FastAPI"),
    ("langgraph", "LangGraph"),
    ("langchain", "LangChain"),
    ("postgresql", "PostgreSQL"),
    ("postgres", "PostgreSQL"),
    ("pgvector", "pgvector"),
    ("mysql", "MySQL"),
    ("innodb", "InnoDB"),
    ("mvcc", "MVCC"),
    ("redis", "Redis"),
    ("sqlalchemy", "SQLAlchemy"),
    ("alembic", "Alembic"),
    ("pydantic", "Pydantic"),
    ("docker", "Docker"),
    ("kubernetes", "Kubernetes"),
    ("k8s", "Kubernetes"),
    ("react", "React"),
    ("typescript", "TypeScript"),
    ("javascript", "JavaScript"),
    ("java", "Java"),
    ("spring boot", "Spring Boot"),
    ("spring", "Spring"),
    ("golang", "Go"),
    ("c++", "C++"),
    ("linux", "Linux"),
    ("epoll", "epoll"),
    ("tcp", "TCP"),
    ("http", "HTTP"),
    ("kafka", "Kafka"),
    ("rabbitmq", "RabbitMQ"),
    ("celery", "Celery"),
    ("rag", "RAG"),
    ("mcp", "MCP"),
    ("langfuse", "Langfuse"),
    ("pytest", "Pytest"),
)

_SUBJECT_JD_KEYWORDS: dict[str, tuple[str, ...]] = {
    "llm_agent": (
        "agent",
        "langgraph",
        "langchain",
        "rag",
        "大模型",
        "llm",
        "prompt",
        "向量",
        "embedding",
        "mcp",
        "rerank",
        "检索",
    ),
    "database": (
        "postgresql",
        "postgres",
        "mysql",
        "innodb",
        "mvcc",
        "redis",
        "sql",
        "索引",
        "事务",
        "数据库",
        "pgvector",
        "缓存",
    ),
    "network": (
        "tcp",
        "http",
        "https",
        "rpc",
        "grpc",
        "websocket",
        "网络",
        "协议",
        "连接",
    ),
    "os": (
        "linux",
        "epoll",
        "进程",
        "线程",
        "内存",
        "并发",
        "操作系统",
        "协程",
        "多路复用",
    ),
    "dsa": (
        "算法",
        "数据结构",
        "哈希",
        "树",
        "图",
        "复杂度",
        "排序",
        "动态规划",
    ),
}

_SECTION_IGNORE_RE = re.compile(
    r"^(个人简介|教育背景|专业技能|技术栈|求职意向|获奖经历|自我评价|联系方式|基本信息)$"
)
_PROJECT_HEADER_RE = re.compile(
    r"^(?:#{2,4}\s*|(?:\d+[.、]\s*)|(?:项目[一二三四1-4]?[：:]\s*))(.{2,80})$"
)
_NODE_WORD_RE = re.compile(r"[a-zA-Z0-9_+#.-]{2,}|[\u4e00-\u9fff]{2,}")


def extract_text_from_resume_file(
    *,
    file_bytes: bytes,
    filename: str | None,
    content_type: str | None,
) -> str:
    """从上传的 PDF / Markdown / TXT 简历文件中安全提取纯文本。"""
    if not file_bytes:
        raise ResumeFileValidationError(
            "上传的简历文件为空，请选择有效的 PDF、Markdown 或纯文本文件。"
        )

    if len(file_bytes) > MAX_RESUME_FILE_BYTES:
        raise ResumeFileValidationError("简历文件大小不能超过 5MB，请压缩 PDF 或直接粘贴简历文本。")

    lower_name = (filename or "").strip().lower()
    base_mime = (content_type or "").split(";")[0].strip().lower()
    ext = f".{lower_name.rsplit('.', 1)[-1]}" if "." in lower_name else ""

    is_pdf = ext == ".pdf" or (not ext and base_mime == "application/pdf")
    is_text = ext in {".md", ".markdown", ".txt"} or (
        not ext and base_mime in {"text/plain", "text/markdown", "text/x-markdown"}
    )

    if is_pdf:
        try:
            reader = PdfReader(io.BytesIO(file_bytes))
            page_texts = [(page.extract_text() or "").strip() for page in reader.pages]
        except Exception as exc:
            raise ResumeFileValidationError(
                "无法解析该 PDF 文件，请确认文件未损坏且未设置密码保护。"
            ) from exc

        extracted = "\n\n".join(part for part in page_texts if part).strip()
        if len(extracted) < 10:
            raise ResumeFileValidationError(
                "未能从 PDF 提取到有效文本（可能为纯图片扫描件），请上传文字版 PDF 或直接粘贴简历文本。"
            )
        return extracted[:15000]

    if is_text:
        if b"\x00" in file_bytes:
            raise ResumeFileValidationError(
                "检测到二进制文件内容，请上传合法的文本或文字版 PDF 简历。"
            )
        decoded: str | None = None
        for encoding in ("utf-8-sig", "gb18030"):
            try:
                decoded = file_bytes.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        if decoded is None:
            raise ResumeFileValidationError("无法识别文本文件编码，请另存为 UTF-8 格式后重试。")

        extracted = decoded.strip()
        if len(extracted) < 10:
            raise ResumeFileValidationError("简历文件内容过短（至少需要 10 个有效字符）。")
        return extracted[:15000]

    raise ResumeFileValidationError("仅支持上传 .pdf、.md 或 .txt 格式的简历文件。")


def _extract_tech_terms(text: str) -> list[str]:
    lowered = text.lower()
    found: list[str] = []
    seen: set[str] = set()
    for needle, canonical in _KNOWN_TECH_TERMS:
        if canonical in seen:
            continue
        if re.fullmatch(r"[a-z0-9]+", needle):
            matched = (
                re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", lowered) is not None
            )
        else:
            matched = needle in lowered
        if matched:
            seen.add(canonical)
            found.append(canonical)
    return found


def _parse_resume_offline(resume_text: str) -> ParsedResume:
    """未配置 LLM_API_KEY 时的确定性规则简历解析兜底。"""
    cleaned = resume_text.strip()
    tech_stack = _extract_tech_terms(cleaned)

    lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
    projects: list[ResumeProjectItem] = []
    current_name: str | None = None
    current_lines: list[str] = []

    def _flush_project() -> None:
        nonlocal current_name, current_lines
        if not current_name:
            return
        body = " ".join(current_lines).strip()
        if body:
            proj_tech = _extract_tech_terms(f"{current_name} {body}")
            projects.append(
                ResumeProjectItem(
                    name=current_name[:150],
                    role=None,
                    tech_stack=proj_tech,
                    summary=body[:600],
                )
            )
        current_name = None
        current_lines = []

    for line in lines:
        header_match = _PROJECT_HEADER_RE.match(line)
        if header_match:
            candidate_title = header_match.group(1).strip(" *-—:：")
            if _SECTION_IGNORE_RE.match(candidate_title):
                _flush_project()
                continue
            _flush_project()
            current_name = candidate_title
            continue

        clean_bullet = line.lstrip("-*• ").strip()
        if current_name is not None and clean_bullet:
            current_lines.append(clean_bullet)

    _flush_project()

    # 若简历未分段使用标题，但提到了明确的项目描述行，做一次单段兜底提取
    if not projects:
        for line in lines:
            if (
                any(kw in line for kw in ("项目", "系统", "平台", "Agent", "引擎"))
                and len(line) >= 12
            ):
                projects.append(
                    ResumeProjectItem(
                        name=line[:40].strip(" -*•:："),
                        role=None,
                        tech_stack=tech_stack[:6],
                        summary=cleaned[:400],
                    )
                )
                break

    tech_desc = (
        f"核心技术栈涵盖 {'、'.join(tech_stack[:6])}" if tech_stack else "具备计算机相关开发基础"
    )
    proj_desc = f"，包含 {len(projects)} 段项目实践经历" if projects else ""
    summary = f"候选人{tech_desc}{proj_desc}。"

    return ParsedResume(
        summary=summary[:600],
        tech_stack=tech_stack,
        projects=projects[:5],
    )


async def parse_resume_text(resume_text: str) -> ParsedResume:
    """解析简历文本，优先使用大模型结构化抽取，离线或云端失败时自动降级为规则提取。"""
    if settings.has_llm_key:
        try:
            llm = get_chat_model(temperature=0.1, streaming=False)
            structured_llm = llm.with_structured_output(ParsedResume, method="function_calling")
            return await structured_llm.ainvoke(
                [
                    SystemMessage(content=_RESUME_PARSE_SYSTEM_PROMPT),
                    HumanMessage(content=f"【候选人简历原文】\n{resume_text.strip()}"),
                ]
            )
        except Exception as exc:
            logger.warning("简历云端解析失败，自动降级为本地规则提取: %s", exc)
    return _parse_resume_offline(resume_text)


def _sanitize_skill_gap_report(
    report: SkillGapReport,
    *,
    target_role: str,
    node_by_code: dict[str, dict[str, Any]],
) -> SkillGapReport:
    """对模型产出的缺口报告执行 node_code 白名单清洗与真实掌握度对齐，杜绝死链幻觉。"""
    sanitized_gaps: list[SkillGapItem] = []
    seen_names: set[str] = set()

    for item in report.skill_gaps:
        code = (item.node_code or "").strip() or None
        matched_node = node_by_code.get(code) if code else None
        if matched_node is not None:
            real_mastery = round(float(matched_node.get("mastery_score") or 0.0), 2)
            subject = str(matched_node.get("subject") or "") or None
            node_name = item.node_name or str(matched_node.get("name") or code)
        else:
            code = None
            real_mastery = round(min(max(float(item.current_mastery), 0.0), 1.0), 2)
            subject = item.subject if item.subject in _SUBJECT_JD_KEYWORDS else None
            node_name = item.node_name

        dedup_key = (code or node_name).lower()
        if dedup_key in seen_names:
            continue
        seen_names.add(dedup_key)

        sanitized_gaps.append(
            SkillGapItem(
                node_code=code,
                node_name=node_name[:150],
                subject=subject,
                current_mastery=real_mastery,
                priority=item.priority,
                suggestion=item.suggestion[:500],
            )
        )
        if len(sanitized_gaps) >= 6:
            break

    return SkillGapReport(
        target_role=target_role[:100],
        match_score=round(min(max(float(report.match_score), 0.0), 100.0), 1),
        summary=report.summary[:800],
        matched_strengths=[s.strip() for s in report.matched_strengths if s and s.strip()][:6],
        skill_gaps=sanitized_gaps,
        resume_probe_angles=[p.strip() for p in report.resume_probe_angles if p and p.strip()][:4],
    )


def _analyze_jd_skill_gap_offline(
    *,
    job_description: str,
    target_role: str,
    resume_json: dict[str, Any] | None,
    nodes_with_mastery: list[dict[str, Any]],
) -> SkillGapReport:
    """离线确定性 JD 差距诊断兜底：交叉比对岗位术语、简历技术栈与知识库实测掌握度。"""
    jd_lower = job_description.lower()
    jd_terms = _extract_tech_terms(job_description)
    jd_subjects = {
        subj for subj, kws in _SUBJECT_JD_KEYWORDS.items() if any(kw in jd_lower for kw in kws)
    }

    resume_stack = [str(t) for t in (resume_json or {}).get("tech_stack") or [] if t]
    resume_lower = {t.lower() for t in resume_stack}
    projects = [
        p
        for p in ((resume_json or {}).get("projects") or [])
        if isinstance(p, dict) and p.get("name")
    ]

    non_root_nodes = [n for n in nodes_with_mastery if not n.get("is_root")]
    candidate_pool = non_root_nodes if non_root_nodes else list(nodes_with_mastery)

    scored_nodes: list[tuple[float, dict[str, Any]]] = []
    for node in candidate_pool:
        rel = 0.0
        concepts = [str(c) for c in (node.get("key_concepts") or []) if len(str(c).strip()) >= 2]
        for concept in concepts:
            if concept.lower() in jd_lower:
                rel += 3.0
        name_tokens = _NODE_WORD_RE.findall(str(node.get("name") or ""))
        if any(tok.lower() in jd_lower for tok in name_tokens if len(tok) >= 2):
            rel += 2.5
        if str(node.get("subject") or "") in jd_subjects:
            rel += 1.5
        if rel > 0.0:
            rel += 0.25 * float(node.get("importance_weight") or 1.0)
            scored_nodes.append((rel, node))

    if not scored_nodes and candidate_pool:
        for node in candidate_pool:
            scored_nodes.append((float(node.get("importance_weight") or 1.0), node))

    scored_nodes.sort(
        key=lambda pair: (
            -pair[0],
            float(pair[1].get("mastery_score") or 0.0),
            str(pair[1].get("code") or ""),
        )
    )

    matched_terms = [t for t in jd_terms if t.lower() in resume_lower]
    missing_terms = [t for t in jd_terms if t.lower() not in resume_lower]

    strengths: list[str] = []
    if matched_terms:
        strengths.append(f"简历技术栈已覆盖岗位要求的 {'、'.join(matched_terms[:5])}")
    for proj in projects[:2]:
        proj_terms = [
            t
            for t in (proj.get("tech_stack") or [])
            if str(t).lower() in {x.lower() for x in jd_terms}
        ]
        if proj_terms:
            strengths.append(
                f"项目「{proj['name']}」具备 {'、'.join(str(x) for x in proj_terms[:4])} 实战经历支撑"
            )
    for _, node in scored_nodes:
        mastery = float(node.get("mastery_score") or 0.0)
        if mastery >= 0.7 and len(strengths) < 5:
            strengths.append(f"考点「{node['name']}」实测掌握度达 {round(mastery * 100)}%")
    if not strengths and resume_stack:
        strengths.append(f"已具备 {'、'.join(resume_stack[:4])} 工程基础，可向目标岗位快速迁移")

    gaps: list[SkillGapItem] = []
    covered_text_lower = ""
    for rel, node in scored_nodes:
        mastery = round(float(node.get("mastery_score") or 0.0), 2)
        if mastery >= 0.75:
            continue
        misconceptions = [str(m) for m in (node.get("common_misconceptions") or []) if m]
        concepts = [str(c) for c in (node.get("key_concepts") or []) if c]
        in_resume = any(c.lower() in resume_lower for c in concepts)
        priority: Any = "high" if (rel >= 2.5 and mastery < 0.55) or misconceptions else "medium"

        if misconceptions:
            suggestion = (
                f"历史练习存在误区「{misconceptions[0]}」，建议优先复盘 "
                f"{'、'.join(concepts[:3]) or node['name']} 并重做专项练习。"
            )
        elif in_resume and mastery < 0.6:
            suggestion = (
                f"简历已写入相关技术栈，但当前实测掌握度仅 {round(mastery * 100)}%，"
                f"面试极易在 {'、'.join(concepts[:3]) or node['name']} 细节上被追问失分。"
            )
        else:
            suggestion = (
                f"目标 JD 高频考察方向，建议系统梳理 {'、'.join(concepts[:3]) or node['name']} "
                "底层机制、工程权衡与边界条件。"
            )

        gaps.append(
            SkillGapItem(
                node_code=str(node["code"]),
                node_name=str(node["name"]),
                subject=str(node.get("subject") or "") or None,
                current_mastery=mastery,
                priority=priority,
                suggestion=suggestion[:500],
            )
        )
        covered_text_lower += f" {node['name']} {' '.join(concepts)}".lower()
        if len(gaps) >= 4:
            break

    for term in missing_terms:
        if len(gaps) >= 5:
            break
        if term.lower() in covered_text_lower:
            continue
        gaps.append(
            SkillGapItem(
                node_code=None,
                node_name=f"{term} 工程实践与核心原理",
                subject=None,
                current_mastery=0.0,
                priority="high" if len(gaps) < 2 else "medium",
                suggestion=(
                    f"目标岗位明确要求 {term}，当前简历与练习记录尚未覆盖，"
                    f"建议补充该技术的核心架构原理或结合现有项目准备对比选型依据。"
                ),
            )
        )

    # 计算综合匹配度：简历技术词覆盖率 (55%) + 相关考点有效掌握度 (45%)
    term_ratio = (
        (len(matched_terms) / len(jd_terms)) if jd_terms else (0.65 if resume_stack else 0.4)
    )
    if scored_nodes:
        top_nodes = [n for _, n in scored_nodes[:6]]
        effective_scores: list[float] = []
        for n in top_nodes:
            m = float(n.get("mastery_score") or 0.0)
            if not n.get("practiced") and any(
                str(c).lower() in resume_lower for c in (n.get("key_concepts") or [])
            ):
                m = max(m, 0.55)
            effective_scores.append(m)
        mastery_ratio = sum(effective_scores) / len(effective_scores)
    else:
        mastery_ratio = 0.5 if resume_stack else 0.3

    raw_score = term_ratio * 55.0 + mastery_ratio * 45.0
    match_score = round(min(max(raw_score, 18.0), 96.0), 1)

    probes: list[str] = []
    for proj in projects[:2]:
        focus = next(
            (str(t) for t in (proj.get("tech_stack") or []) if str(t) in jd_terms),
            str((proj.get("tech_stack") or [target_role])[0]),
        )
        probes.append(
            f"围绕项目「{proj['name']}」追问：{focus} 在高并发冲突、上游超时或异常恢复场景下的具体落地细节"
        )
    for gap in gaps[:2]:
        probes.append(f"针对薄弱项「{gap.node_name}」考察底层实现机制、性能瓶颈与线上故障排查思路")
    if not resume_json:
        probes.insert(
            0,
            "当前画像尚未绑定简历快照，建议先上传 PDF/Markdown 简历以获取项目级定制追问预测",
        )

    gap_preview = "、".join(g.node_name for g in gaps[:3]) if gaps else "高阶系统边界场景"
    summary = (
        f"针对「{target_role}」岗位 JD 综合匹配度为 {match_score} 分。"
        f"{'候选人已具备 ' + '、'.join(matched_terms[:4]) + ' 等岗位匹配项，' if matched_terms else ''}"
        f"建议面试前重点补齐 {gap_preview} 等薄弱环节。"
    )

    return SkillGapReport(
        target_role=target_role[:100],
        match_score=match_score,
        summary=summary[:800],
        matched_strengths=strengths[:6],
        skill_gaps=gaps[:6],
        resume_probe_angles=probes[:4],
    )


async def analyze_jd_skill_gap(
    *,
    job_description: str,
    target_role: str,
    resume_json: dict[str, Any] | None,
    nodes_with_mastery: list[dict[str, Any]],
) -> SkillGapReport:
    """对比目标岗位 JD、已解析简历与知识掌握度账本，生成经白名单校验的能力差距诊断报告。"""
    clean_role = (target_role or "计算机技术岗位").strip()[:100]
    node_by_code = {
        str(n["code"]): n for n in nodes_with_mastery if isinstance(n, dict) and n.get("code")
    }

    if settings.has_llm_key:
        try:
            compact_nodes = [
                {
                    "node_code": n["code"],
                    "name": n["name"],
                    "subject": n.get("subject"),
                    "mastery_score": round(float(n.get("mastery_score") or 0.0), 2),
                    "key_concepts": list(n.get("key_concepts") or [])[:4],
                    "misconceptions": list(n.get("common_misconceptions") or [])[:2],
                }
                for n in nodes_with_mastery
                if not n.get("is_root")
            ][:40]
            prompt_payload = (
                f"【目标岗位】{clean_role}\n\n"
                f"【目标岗位 JD】\n{job_description.strip()[:6000]}\n\n"
                f"【候选人已解析简历】\n"
                f"{json.dumps(resume_json, ensure_ascii=False) if resume_json else '（尚未上传简历）'}\n\n"
                f"【可选知识库考点与当前掌握度清单（node_code 仅限从此清单选取或设为 null）】\n"
                f"{json.dumps(compact_nodes, ensure_ascii=False)}"
            )
            llm = get_chat_model(temperature=0.1, streaming=False)
            structured_llm = llm.with_structured_output(SkillGapReport, method="function_calling")
            raw_report = await structured_llm.ainvoke(
                [
                    SystemMessage(content=_SKILL_GAP_SYSTEM_PROMPT),
                    HumanMessage(content=prompt_payload),
                ]
            )
            return _sanitize_skill_gap_report(
                raw_report,
                target_role=clean_role,
                node_by_code=node_by_code,
            )
        except Exception as exc:
            logger.warning("岗位 JD 差距云端诊断失败，自动降级为离线确定性诊断: %s", exc)

    return _analyze_jd_skill_gap_offline(
        job_description=job_description,
        target_role=clean_role,
        resume_json=resume_json,
        nodes_with_mastery=nodes_with_mastery,
    )
