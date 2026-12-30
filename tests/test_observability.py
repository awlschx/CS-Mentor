import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult

from app.core.observability import (
    LocalMetricsCallbackHandler,
    ObservabilityRegistry,
    observability_registry,
)
from app.main import app


@pytest.mark.asyncio
async def test_observability_middleware_injects_trace_headers_and_exposes_metrics() -> None:
    observability_registry.reset()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. 客户端传入自定义 X-Request-ID 时原样透传回响应头，并附带处理耗时头
        r1 = await client.get(
            "/api/v1/does-not-exist",
            headers={"X-Request-ID": "trace-demo-001"},
        )
        assert r1.status_code == 404
        assert r1.headers["x-request-id"] == "trace-demo-001"
        assert float(r1.headers["x-process-time-ms"]) >= 0.0

        # 2. 未传 X-Request-ID 时自动分配追踪号，并能在 /system/metrics 查到请求统计与 P95
        m_resp = await client.get("/api/v1/system/metrics")
        assert m_resp.status_code == 200
        assert len(m_resp.headers["x-request-id"]) >= 8
        snap = m_resp.json()
        assert snap["observability_mode"] == "local_ring_buffer"
        assert snap["http"]["total_requests"] >= 1
        assert snap["http"]["p95_latency_ms"] >= 0.0
        assert snap["http"]["recent_requests"][0]["request_id"] == "trace-demo-001"


@pytest.mark.asyncio
async def test_llm_callback_handler_records_token_usage_and_errors() -> None:
    reg = ObservabilityRegistry()
    handler = LocalMetricsCallbackHandler(registry=reg)

    # 1. 正常模型调用：自动提取 Prompt / Completion / Total Tokens 与耗时
    ok_run_id = uuid.uuid4()
    await handler.on_chat_model_start(
        {"kwargs": {"model_name": "deepseek-chat"}},
        [[]],
        run_id=ok_run_id,
    )
    ai_msg = AIMessage(
        content="ok",
        usage_metadata={"input_tokens": 120, "output_tokens": 45, "total_tokens": 165},
    )
    llm_res = LLMResult(generations=[[ChatGeneration(message=ai_msg)]])
    await handler.on_llm_end(llm_res, run_id=ok_run_id)

    # 2. 失败模型调用：记录错误计数与异常详情
    err_run_id = uuid.uuid4()
    await handler.on_chat_model_start(
        {"kwargs": {"model_name": "deepseek-chat"}},
        [[]],
        run_id=err_run_id,
    )
    await handler.on_llm_error(TimeoutError("upstream timeout"), run_id=err_run_id)

    snap = reg.snapshot()["llm"]
    assert snap["total_calls"] == 2
    assert snap["error_calls"] == 1
    assert snap["total_prompt_tokens"] == 120
    assert snap["total_completion_tokens"] == 45
    assert snap["total_tokens"] == 165
    assert "TimeoutError" in snap["recent_calls"][0]["error"]
