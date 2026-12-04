import pytest
from fastapi.testclient import TestClient

from gateway.main import app
from gateway.rate_limit import TokenBucketRateLimiter


PAYLOAD = {
    "model": "qwen-auto",
    "messages": [{"role": "user", "content": "2 + 2"}],
    "temperature": 0,
    "stream": False,
}

FAKE_RESPONSE = {
    "id": "chatcmpl-test",
    "object": "chat.completion",
    "created": 1,
    "model": "qwen2.5:0.5b",
    "choices": [{
        "index": 0,
        "message": {"role": "assistant", "content": "4"},
        "finish_reason": "stop",
    }],
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
}


class CountingRouter:
    def __init__(self):
        self.calls = 0

    async def generate(self, *args, **kwargs):
        self.calls += 1
        return FAKE_RESPONSE.copy()


@pytest.fixture
def client():
    # TestClient context runs the app lifespan and initializes app.state.
    with TestClient(app) as test_client:
        yield test_client


def install_test_components():
    app.state.rate_limiter = TokenBucketRateLimiter(
        capacity=1,
        refill_rate=1e-9,
    )
    fake_router = CountingRouter()
    app.state.routers["qwen-auto"] = fake_router
    return fake_router


def test_rate_limit_rejects_request_after_capacity_is_exhausted(client):
    fake_router = install_test_components()

    first = client.post("/v1/chat/completions", json=PAYLOAD)
    second = client.post("/v1/chat/completions", json=PAYLOAD)

    assert first.status_code == 200
    assert second.status_code == 429
    assert second.json() == {"detail": "Rate limit exceeded"}
    # The second request is rejected before cache lookup/router execution.
    assert fake_router.calls == 1


def test_unknown_model_does_not_consume_rate_limit_token(client):
    fake_router = install_test_components()
    unknown_payload = {**PAYLOAD, "model": "unknown-model"}

    unknown_response = client.post(
        "/v1/chat/completions",
        json=unknown_payload,
    )
    first_valid_response = client.post(
        "/v1/chat/completions",
        json=PAYLOAD,
    )
    second_valid_response = client.post(
        "/v1/chat/completions",
        json=PAYLOAD,
    )

    assert unknown_response.status_code == 404
    assert first_valid_response.status_code == 200
    assert second_valid_response.status_code == 429
    assert fake_router.calls == 1


def test_fastapi_validation_error_does_not_consume_rate_limit_token(client):
    fake_router = install_test_components()

    invalid_response = client.post("/v1/chat/completions", json={})
    first_valid_response = client.post(
        "/v1/chat/completions",
        json=PAYLOAD,
    )
    second_valid_response = client.post(
        "/v1/chat/completions",
        json=PAYLOAD,
    )

    assert invalid_response.status_code == 422
    assert first_valid_response.status_code == 200
    assert second_valid_response.status_code == 429
    assert fake_router.calls == 1
