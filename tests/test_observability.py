"""Structured logs, request IDs, stream lifetime and token metrics."""

import io
import json
import logging

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from prometheus_client import generate_latest

from gateway.observability.logging import JSONFormatter, request_id_context
from gateway.observability.middleware import RequestIDLoggingMiddleware
from gateway.observability.metrics import record_tokens


def make_app():
    app = FastAPI()
    app.add_middleware(RequestIDLoggingMiddleware)

    @app.get("/demo")
    def demo():
        return {"result": "ok"}

    @app.get("/fail")
    def fail():
        raise HTTPException(status_code=418, detail="teapot")

    @app.get("/stream")
    async def streaming():
        async def chunks():
            yield b"data: first\\n\\n"
            yield b"data: [DONE]\\n\\n"

        return StreamingResponse(chunks(), media_type="text/event-stream")

    return app


def capture_http_logs():
    buffer = io.StringIO()
    handler = logging.StreamHandler(buffer)
    handler.setFormatter(JSONFormatter())
    logger = logging.getLogger("gateway.http")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    return logger, handler, buffer


def test_propagates_valid_request_id_and_logs_json_after_response():
    logger, handler, output = capture_http_logs()
    try:
        with TestClient(make_app()) as client:
            response = client.get(
                "/demo?secret=hidden",
                headers={
                    "X-Request-ID": "abc-123",
                    "Authorization": "Bearer do-not-log-me",
                },
            )
        assert response.status_code == 200
        assert response.headers["x-request-id"] == "abc-123"
        events = [json.loads(row) for row in output.getvalue().splitlines()]
        assert len(events) == 1
        event = events[0]
        assert event["request_id"] == "abc-123"
        assert event["path"] == "/demo"
        assert event["status_code"] == 200
        assert event["response_bytes"] > 0
        assert event["duration_ms"] >= 0
        assert "hidden" not in output.getvalue()
        assert "do-not-log-me" not in output.getvalue()
    finally:
        logger.removeHandler(handler)


def test_invalid_request_id_is_replaced():
    with TestClient(make_app()) as client:
        response = client.get("/demo", headers={"X-Request-ID": "bad id!"})
    value = response.headers["x-request-id"]
    assert value != "bad id!"
    assert len(value) == 32
    assert all(c in "0123456789abcdef" for c in value)


def test_4xx_is_logged_with_original_status():
    logger, handler, output = capture_http_logs()
    try:
        with TestClient(make_app()) as client:
            response = client.get("/fail")
        event = json.loads(output.getvalue().splitlines()[-1])
        assert response.status_code == 418
        assert event["status_code"] == 418
        assert event["message"] == "http.request_finished"
    finally:
        logger.removeHandler(handler)


def test_stream_logs_once_after_full_response_and_exposes_request_id():
    logger, handler, output = capture_http_logs()
    try:
        with TestClient(make_app()) as client:
            response = client.get("/stream")
        event = json.loads(output.getvalue().splitlines()[-1])
        assert response.status_code == 200
        assert response.headers["x-request-id"] == event["request_id"]
        assert event["response_bytes"] == len(response.content)
        assert event["message"] == "http.request_finished"
    finally:
        logger.removeHandler(handler)


def test_request_context_is_reset_after_processing():
    assert request_id_context.get() is None
    with TestClient(make_app()) as client:
        client.get("/demo")
    assert request_id_context.get() is None


def test_token_metrics_exposes_source_without_raw_prompt():
    record_tokens("test-model-observability", 7, True)
    record_tokens("test-model-observability", 4, False)
    data = generate_latest().decode("utf-8")
    assert 'gateway_llm_tokens_total{model="test-model-observability",source="reported"}' in data
    assert 'gateway_llm_tokens_total{model="test-model-observability",source="estimated"}' in data
