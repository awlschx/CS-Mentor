import logging
import re
import time

import httpx
from langchain_core.messages import HumanMessage, SystemMessage

from app.core.config import settings
from app.core.llm import get_chat_model
from app.schemas.interview import InterviewTranscriptionRead

logger = logging.getLogger("cs_mentor.asr")

MAX_AUDIO_BYTES = 10 * 1024 * 1024  # 单段口述录音上限 10 MB

# 过滤 SenseVoice 等多模态语音模型偶发输出的语种/情感/事件控制标签（如 <|zh|><|NEUTRAL|><|Speech|>）
_ASR_CONTROL_TAG_RE = re.compile(r"<\|[^|>]+?\|>")

_CS_ASR_PROMPT_GLOSSARY = (
    "计算机技术面试口述：Python, FastAPI, LangGraph, PostgreSQL, pgvector, InnoDB, "
    "MVCC, ReadView, Undo Log, Next-Key Lock, Redis, B+Tree, epoll, TCP, TIME_WAIT, "
    "CLOSE_WAIT, RAG, RRF, Rerank, Checkpoint."
)

_ASR_POST_CORRECT_SYSTEM_PROMPT = """你是计算机技术模拟面试的语音转写纠错器（ASR Post-Processor）。
你将收到面试官当前的提问（仅供对齐技术术语上下文）以及候选人口述录音的原始语音识别文本。

必须严格遵守以下防作弊准则：
1. 只能修正同音错别字、中英混杂技术术语拼写/大小写（例如“一诺db”->“InnoDB”、“换读”->“幻读”、“兰格拉夫”->“LangGraph”、“read view”->“ReadView”、“time wait”->“TIME_WAIT”）以及自然断句标点。
2. 严禁替候选人补充、扩写、解释或润色任何原文未口述过的技术论点！若候选人口述存在知识性错误，必须原样保留其错误意思，绝不能替他纠正原理。
3. 只输出纠错后的纯文本本身，不要输出任何前缀、引号或解释。"""


class AsrNotConfiguredError(RuntimeError):
    """未配置可用的语音识别服务密钥。"""


class AsrValidationError(ValueError):
    """上传音频为空、体积超限、格式非法或未识别出有效语音。"""


class AsrUpstreamError(RuntimeError):
    """上游语音识别模型调用失败。"""


def _normalize_mime(content_type: str | None) -> str:
    return (content_type or "").split(";")[0].strip().lower()


def _default_extension(base_mime: str) -> str:
    if "mp4" in base_mime or "m4a" in base_mime or "aac" in base_mime:
        return "m4a"
    if "ogg" in base_mime:
        return "ogg"
    if "wav" in base_mime:
        return "wav"
    if "mpeg" in base_mime or "mp3" in base_mime:
        return "mp3"
    return "webm"


def _strip_asr_control_tags(raw_text: str) -> str:
    cleaned = _ASR_CONTROL_TAG_RE.sub("", raw_text)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned.strip()


async def _post_correct_technical_transcript(
    raw_text: str,
    question_hint: str | None,
) -> tuple[str, bool]:
    """结合当前面试题上下文纠正计算机中英混杂同音词，并用长度膨胀上限防止模型替考生扩写作弊。"""
    if not settings.has_llm_key or len(raw_text) < 2:
        return raw_text, False

    clean_hint = (question_hint or "").strip()[:600]
    hint_section = f"【当前面试题上下文】\n{clean_hint}\n\n" if clean_hint else ""
    user_prompt = f"{hint_section}【原始语音识别文本】\n{raw_text}"

    try:
        llm = get_chat_model(temperature=0.0, streaming=False, timeout=10.0, max_retries=1)
        ai_msg = await llm.ainvoke(
            [
                SystemMessage(content=_ASR_POST_CORRECT_SYSTEM_PROMPT),
                HumanMessage(content=user_prompt),
            ]
        )
        candidate = str(getattr(ai_msg, "content", "") or "").strip()
    except Exception as exc:
        logger.warning("ASR 技术术语后处理纠错跳过，保留原始转写文本: %s", exc)
        return raw_text, False

    max_allowed_len = max(len(raw_text) + 12, int(len(raw_text) * 1.35))
    if not candidate or len(candidate) > max_allowed_len:
        logger.warning(
            "ASR 后处理触发防作弊长度护栏，已回退原始转写 (raw_len=%d, candidate_len=%d)",
            len(raw_text),
            len(candidate),
        )
        return raw_text, False

    if candidate == raw_text:
        return raw_text, False

    return candidate, True


async def transcribe_interview_audio(
    *,
    audio_bytes: bytes,
    filename: str | None,
    content_type: str | None,
    question_hint: str | None = None,
) -> InterviewTranscriptionRead:
    """校验候选人口述音频，转发云端语音模型并执行受防作弊护栏约束的计算机术语纠错。"""
    if not audio_bytes:
        raise AsrValidationError("录音内容为空，请录制语音后再试。")

    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise AsrValidationError("单段录音不能超过 10MB，请分段口述作答。")

    base_mime = _normalize_mime(content_type)
    if base_mime and not (
        base_mime.startswith("audio/") or base_mime in {"video/webm", "application/octet-stream"}
    ):
        raise AsrValidationError(f"不支持的音频文件类型：{base_mime}")

    if not settings.has_asr_key:
        raise AsrNotConfiguredError(
            "服务端尚未配置语音识别密钥，请在 .env 中设置 ASR_API_KEY"
            "（推荐硅基流动 FunAudioLLM/SenseVoiceSmall）。"
        )

    ext = _default_extension(base_mime)
    safe_name = (filename or "").strip() or f"interview_answer.{ext}"
    if "." not in safe_name:
        safe_name = f"{safe_name}.{ext}"

    url = f"{settings.ASR_BASE_URL.rstrip('/')}/audio/transcriptions"
    headers = {"Authorization": f"Bearer {settings.effective_asr_api_key}"}
    form_data: dict[str, str] = {"model": settings.ASR_MODEL}

    clean_hint = (question_hint or "").strip()
    model_lower = settings.ASR_MODEL.lower()
    if "whisper" in model_lower or "gpt-4o" in model_lower:
        form_data["prompt"] = (
            f"{_CS_ASR_PROMPT_GLOSSARY} 当前问题：{clean_hint[:120]}"
            if clean_hint
            else _CS_ASR_PROMPT_GLOSSARY
        )

    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=35.0) as client:
            resp = await client.post(
                url,
                headers=headers,
                files={"file": (safe_name, audio_bytes, base_mime or "audio/webm")},
                data=form_data,
            )
            resp.raise_for_status()
            payload = resp.json()
    except httpx.HTTPStatusError as exc:
        logger.warning(
            "ASR 上游接口返回 HTTP %s: %s", exc.response.status_code, exc.response.text[:200]
        )
        raise AsrUpstreamError(
            f"语音识别服务响应异常（HTTP {exc.response.status_code}），请检查 ASR_API_KEY 或模型配置。"
        ) from exc
    except Exception as exc:
        logger.warning("ASR 上游请求异常: %s", exc)
        raise AsrUpstreamError("语音识别服务连接超时或暂时不可用，请稍后重试。") from exc

    cleaned_raw = _strip_asr_control_tags(str(payload.get("text") or ""))
    if not cleaned_raw:
        raise AsrValidationError("未识别到清晰人声，请靠近麦克风重试。")

    final_text, corrected = await _post_correct_technical_transcript(cleaned_raw, clean_hint)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return InterviewTranscriptionRead(
        text=final_text,
        raw_text=cleaned_raw if corrected else None,
        post_corrected=corrected,
        model=settings.ASR_MODEL,
        latency_ms=elapsed_ms,
    )
