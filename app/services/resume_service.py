import logging
import re

from langchain_core.messages import HumanMessage, SystemMessage

from app.core.config import settings
from app.core.llm import get_chat_model
from app.schemas.profile import ParsedResume, ResumeProjectItem

_RESUME_PARSE_SYSTEM_PROMPT = """你是 CS-Mentor 计算机技术简历解析助手。
请从候选人提供的简历文本中提取真实出现过的技术栈与项目/实习经历，严禁编造原文未提及的项目或技术词。

提取准则：
1. tech_stack 只保留具体的编程语言、框架、数据库、中间件、协议与 AI/Agent 工程术语，统一规范大小写并去重。
2. projects 提取候选人的代表性项目或技术实习经历，summary 聚焦架构方案、核心难点与量化指标。
3. summary 用 1~2 句话客观概括候选人的主攻方向与技术栈特点。"""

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

_SECTION_IGNORE_RE = re.compile(
    r"^(个人简介|教育背景|专业技能|技术栈|求职意向|获奖经历|自我评价|联系方式|基本信息)$"
)
_PROJECT_HEADER_RE = re.compile(
    r"^(?:#{2,4}\s*|(?:\d+[.、]\s*)|(?:项目[一二三四1-4]?[：:]\s*))(.{2,80})$"
)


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
            logging.getLogger("cs_mentor.resume").warning(
                "简历云端解析失败，自动降级为本地规则提取: %s", exc
            )
    return _parse_resume_offline(resume_text)
