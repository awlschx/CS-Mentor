import logging
import time

import httpx

from app.core.config import settings
from app.schemas.interview import InterviewTranscriptionRead

logger = logging.getLogger("cs_mentor.asr")

MAX_AUDIO_BYTES = 10 * 1024 * 1024  # 单段口述录音上限 10 MB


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


async def transcribe_interview_audio(
    *,
    audio_bytes: bytes,
    filename: str | None,
    content_type: str | None,
) -> InterviewTranscriptionRead:
    """校验候选人口述音频并转发至兼容 OpenAI `/audio/transcriptions` 的云端语音模型。"""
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

    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=35.0) as client:
            resp = await client.post(
                url,
                headers=headers,
                files={"file": (safe_name, audio_bytes, base_mime or "audio/webm")},
                data={"model": settings.ASR_MODEL},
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

    text = str(payload.get("text") or "").strip()
    if not text:
        raise AsrValidationError("未识别到清晰人声，请靠近麦克风重试。")

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return InterviewTranscriptionRead(
        text=text,
        model=settings.ASR_MODEL,
        latency_ms=elapsed_ms,
    )
