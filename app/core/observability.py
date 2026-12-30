import logging
import math
import time
import uuid
from collections import deque
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from langchain_core.callbacks import AsyncCallbackHandler, BaseCallbackHandler
from langchain_core.outputs import LLMResult

from app.core.config import settings

logger = logging.getLogger("cs_mentor.observability")

_request_id_ctx: ContextVar[str] = ContextVar("cs_mentor_request_id", default="-")


def get_current_request_id() -> str:
    return _request_id_ctx.get()


def _percentile(sorted_values: list[float], p: float) -> float:
    if not sorted_values:
        return 0.0
    idx = min(len(sorted_values) - 1, max(0, math.ceil(p * len(sorted_values)) - 1))
    return round(sorted_values[idx], 2)


class ObservabilityRegistry:
    """进程内轻量可观测性指标与最近轨迹环形缓冲区（零外部依赖开箱即用）。"""

    def __init__(self, max_recent: int = 120) -> None:
        self._max_recent = max_recent
        self.reset()

    def reset(self) -> None:
        self.total_http_requests = 0
        self.error_http_requests = 0
        self._http_latencies: deque[float] = deque(maxlen=500)
        self._recent_http: deque[dict[str, Any]] = deque(maxlen=self._max_recent)

        self.total_llm_calls = 0
        self.error_llm_calls = 0
        self.total_prompt_tokens = 0
        self.total_completion_tokens = 0
        self.total_tokens = 0
        self._llm_latencies: deque[float] = deque(maxlen=500)
        self._recent_llm: deque[dict[str, Any]] = deque(maxlen=self._max_recent)

    def record_http_request(
        self,
        *,
        request_id: str,
        method: str,
        path: str,
        status_code: int,
        latency_ms: float,
    ) -> None:
        self.total_http_requests += 1
        if status_code >= 500:
            self.error_http_requests += 1
        rounded = round(latency_ms, 2)
        self._http_latencies.append(rounded)
        self._recent_http.appendleft(
            {
                "timestamp": datetime.now(UTC).isoformat(),
                "request_id": request_id,
                "method": method,
                "path": path,
                "status_code": status_code,
                "latency_ms": rounded,
            }
        )

    def record_llm_call(
        self,
        *,
        request_id: str,
        model: str,
        latency_ms: float,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
        status: str = "ok",
        error: str | None = None,
    ) -> None:
        self.total_llm_calls += 1
        if status != "ok":
            self.error_llm_calls += 1
        rounded = round(latency_ms, 2)
        self._llm_latencies.append(rounded)

        resolved_total = total_tokens or (prompt_tokens + completion_tokens)
        self.total_prompt_tokens += max(0, prompt_tokens)
        self.total_completion_tokens += max(0, completion_tokens)
        self.total_tokens += max(0, resolved_total)

        self._recent_llm.appendleft(
            {
                "timestamp": datetime.now(UTC).isoformat(),
                "request_id": request_id,
                "model": model,
                "status": status,
                "latency_ms": rounded,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": resolved_total,
                "error": error,
            }
        )

    def snapshot(self) -> dict[str, Any]:
        http_sorted = sorted(self._http_latencies)
        llm_sorted = sorted(self._llm_latencies)
        return {
            "observability_mode": (
                "langfuse + local_ring_buffer" if is_langfuse_active() else "local_ring_buffer"
            ),
            "langfuse_configured": settings.has_langfuse_config,
            "langfuse_active": is_langfuse_active(),
            "http": {
                "total_requests": self.total_http_requests,
                "error_requests": self.error_http_requests,
                "avg_latency_ms": (
                    round(sum(http_sorted) / len(http_sorted), 2) if http_sorted else 0.0
                ),
                "p95_latency_ms": _percentile(http_sorted, 0.95),
                "recent_requests": list(self._recent_http)[:15],
            },
            "llm": {
                "total_calls": self.total_llm_calls,
                "error_calls": self.error_llm_calls,
                "total_prompt_tokens": self.total_prompt_tokens,
                "total_completion_tokens": self.total_completion_tokens,
                "total_tokens": self.total_tokens,
                "avg_latency_ms": (
                    round(sum(llm_sorted) / len(llm_sorted), 2) if llm_sorted else 0.0
                ),
                "p95_latency_ms": _percentile(llm_sorted, 0.95),
                "recent_calls": list(self._recent_llm)[:15],
            },
        }


observability_registry = ObservabilityRegistry()


def _extract_token_usage(response: LLMResult) -> tuple[int, int, int]:
    """兼容 OpenAI / DeepSeek / 百炼 / LangChain 0.3 usage_metadata 的 Token 提取。"""
    llm_out = response.llm_output or {}
    usage = llm_out.get("token_usage") or llm_out.get("usage") or {}
    if isinstance(usage, dict) and usage:
        p = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
        c = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
        t = int(usage.get("total_tokens") or (p + c))
        if p or c or t:
            return p, c, t

    for gen_list in response.generations:
        for gen in gen_list:
            msg = getattr(gen, "message", None)
            meta = getattr(msg, "usage_metadata", None)
            if isinstance(meta, dict) and meta:
                p = int(meta.get("input_tokens") or meta.get("prompt_tokens") or 0)
                c = int(meta.get("output_tokens") or meta.get("completion_tokens") or 0)
                t = int(meta.get("total_tokens") or (p + c))
                return p, c, t
    return 0, 0, 0


class LocalMetricsCallbackHandler(AsyncCallbackHandler):
    """自动拦截所有 LangChain / LangGraph 模型调用，采集耗时、Token 与异常。"""

    def __init__(self, registry: ObservabilityRegistry | None = None) -> None:
        super().__init__()
        self._registry = registry or observability_registry
        self._starts: dict[uuid.UUID, tuple[float, str, str]] = {}

    async def on_chat_model_start(
        self,
        serialized: dict[str, Any],
        messages: list[list[Any]],
        *,
        run_id: uuid.UUID,
        **kwargs: Any,
    ) -> None:
        inv_params = kwargs.get("invocation_params") or {}
        model_name = str(
            inv_params.get("model_name")
            or inv_params.get("model")
            or (serialized.get("kwargs") or {}).get("model_name")
            or settings.LLM_MODEL
        )
        self._starts[run_id] = (time.perf_counter(), model_name, get_current_request_id())

    async def on_llm_start(
        self,
        serialized: dict[str, Any],
        prompts: list[str],
        *,
        run_id: uuid.UUID,
        **kwargs: Any,
    ) -> None:
        if run_id not in self._starts:
            self._starts[run_id] = (
                time.perf_counter(),
                settings.LLM_MODEL,
                get_current_request_id(),
            )

    async def on_llm_end(
        self,
        response: LLMResult,
        *,
        run_id: uuid.UUID,
        **kwargs: Any,
    ) -> None:
        t0, model_name, req_id = self._starts.pop(
            run_id, (time.perf_counter(), settings.LLM_MODEL, get_current_request_id())
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        p_tok, c_tok, t_tok = _extract_token_usage(response)
        self._registry.record_llm_call(
            request_id=req_id,
            model=model_name,
            latency_ms=elapsed_ms,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            total_tokens=t_tok,
            status="ok",
        )

    async def on_llm_error(
        self,
        error: BaseException,
        *,
        run_id: uuid.UUID,
        **kwargs: Any,
    ) -> None:
        t0, model_name, req_id = self._starts.pop(
            run_id, (time.perf_counter(), settings.LLM_MODEL, get_current_request_id())
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self._registry.record_llm_call(
            request_id=req_id,
            model=model_name,
            latency_ms=elapsed_ms,
            status="error",
            error=f"{type(error).__name__}: {error}",
        )


def _try_create_langfuse_handler() -> BaseCallbackHandler | None:
    if not settings.has_langfuse_config:
        return None
    try:
        from langfuse.callback import CallbackHandler as LangfuseCallbackHandler

        return LangfuseCallbackHandler(
            public_key=settings.LANGFUSE_PUBLIC_KEY.strip(),
            secret_key=settings.LANGFUSE_SECRET_KEY.strip(),
            host=settings.LANGFUSE_HOST.strip(),
        )
    except Exception as exc:
        logger.debug("未启用 Langfuse SDK Callback（将仅使用本地指标面板）: %s", exc)
        return None


def is_langfuse_active() -> bool:
    return _try_create_langfuse_handler() is not None


def build_llm_callbacks() -> list[BaseCallbackHandler]:
    callbacks: list[BaseCallbackHandler] = [LocalMetricsCallbackHandler()]
    lf_handler = _try_create_langfuse_handler()
    if lf_handler is not None:
        callbacks.append(lf_handler)
    return callbacks


class ObservabilityMiddleware:
    """纯 ASGI 请求追踪与耗时统计中间件（零缓冲兼容 SSE 流式响应）。"""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers") or [])
        incoming_req_id = headers.get(b"x-request-id", b"").decode("latin-1").strip()
        request_id = incoming_req_id or uuid.uuid4().hex[:16]
        token = _request_id_ctx.set(request_id)
        t0 = time.perf_counter()
        status_code = 500

        async def send_wrapper(message: dict[str, Any]) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                start_elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
                raw_headers = list(message.get("headers") or [])
                raw_headers.append((b"x-request-id", request_id.encode("latin-1")))
                raw_headers.append((b"x-process-time-ms", str(start_elapsed).encode("latin-1")))
                message = {**message, "headers": raw_headers}
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            total_elapsed_ms = (time.perf_counter() - t0) * 1000.0
            path = str(scope.get("path") or "")
            if path.startswith("/api/"):
                observability_registry.record_http_request(
                    request_id=request_id,
                    method=str(scope.get("method") or "GET"),
                    path=path,
                    status_code=status_code,
                    latency_ms=total_elapsed_ms,
                )
            _request_id_ctx.reset(token)
