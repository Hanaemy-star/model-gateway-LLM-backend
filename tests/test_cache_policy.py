"""Тесты политики кеширования LLM Gateway.

Контракт для gateway/cache_policy.py:
    is_cacheable(payload: dict) -> bool
    make_cache_key(payload: dict) -> str

Запуск:
    uv run python -m pytest tests/test_cache_policy.py -v
"""

import copy
import hashlib

import pytest

from gateway.cache_policy import is_cacheable, make_cache_key


def payload(**overrides):
    p = {
        "model": "qwen-auto",
        "messages": [{"role": "user", "content": "Привет!"}],
        "temperature": 0,
        "stream": False,
        "max_tokens": 30,
    }
    p.update(overrides)
    return p


@pytest.mark.parametrize("temperature", [0, 0.0])
def test_eligible_deterministic_nonstreaming_requests(temperature):
    assert is_cacheable(payload(temperature=temperature)) is True


@pytest.mark.parametrize("temperature", [0.2, 1, True, None, "0"])
def test_ineligible_temperatures(temperature):
    assert is_cacheable(payload(temperature=temperature)) is False


def test_explicit_temperature_is_required():
    p = payload()
    del p["temperature"]
    assert is_cacheable(p) is False


@pytest.mark.parametrize("stream", [True, None, "false"])
def test_streaming_and_invalid_stream_values_are_not_cached(stream):
    assert is_cacheable(payload(stream=stream)) is False


def test_explicit_false_stream_is_required():
    p = payload()
    del p["stream"]
    assert is_cacheable(p) is False


def test_no_model_or_messages_is_not_cacheable():
    assert is_cacheable(payload(model="")) is False
    assert is_cacheable(payload(messages=[])) is False


def test_key_ignores_json_object_key_order():
    a = payload()
    b = {
        "max_tokens": 30,
        "stream": False,
        "temperature": 0,
        "messages": [{"content": "Привет!", "role": "user"}],
        "model": "qwen-auto",
    }
    assert make_cache_key(a) == make_cache_key(b)


def test_key_is_stable_sha256_hex():
    key = make_cache_key(payload())
    assert isinstance(key, str)
    assert len(key) == 64
    int(key, 16)
    assert key == make_cache_key(payload())
    assert key != hashlib.sha256(b"unrelated").hexdigest()


@pytest.mark.parametrize(
    "change",
    [
        {"model": "qwen2.5:0.5b"},
        {"temperature": 1},
        {"max_tokens": 31},
        {"stream": True},
        {"messages": [{"role": "user", "content": "Пока!"}]},
    ],
)
def test_relevant_payload_changes_key(change):
    assert make_cache_key(payload()) != make_cache_key(payload(**change))


def test_message_order_changes_key():
    messages = [
        {"role": "system", "content": "Отвечай кратко"},
        {"role": "user", "content": "Объясни градиент"},
    ]
    assert make_cache_key(payload(messages=messages)) != make_cache_key(
        payload(messages=list(reversed(messages)))
    )


def test_key_generation_does_not_mutate_payload():
    p = payload()
    before = copy.deepcopy(p)
    make_cache_key(p)
    assert p == before
