"""MVP Admin API integration tests.

Run from the repository root:
    uv run python -m pytest tests/test_admin_api.py -v

Requires the same Redis server as the application's lifespan.
Uses temporary SQLite; doesn't touch production api_keys/quotas.
"""

import asyncio

import pytest
from fastapi.testclient import TestClient

from gateway.main import app
from gateway.storage.api_keys import SQLiteAPIKeyStore
from gateway.storage.quota import SQLiteQuotaStore


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def admin_ctx(tmp_path):
    db_path = tmp_path / "admin-test.sqlite"
    keys = SQLiteAPIKeyStore(db_path)
    quota = SQLiteQuotaStore(db_path)
    run(keys.initialize())
    run(quota.initialize())
    admin_key = run(keys.create_key("bootstrap-admin", is_admin=True))
    user_key = run(keys.create_key("regular-user"))
    admin_id = run(keys.authenticate(admin_key)).id
    user_id = run(keys.authenticate(user_key)).id

    with TestClient(app) as client:
        previous_keys = app.state.auth_store
        previous_quota = app.state.quota_store
        app.state.auth_store = keys
        app.state.quota_store = quota
        try:
            yield {
                "client": client,
                "keys": keys,
                "quota": quota,
                "admin_id": admin_id,
                "user_id": user_id,
                "admin_headers": {"Authorization": f"Bearer {admin_key}"},
                "user_headers": {"Authorization": f"Bearer {user_key}"},
            }
        finally:
            app.state.auth_store = previous_keys
            app.state.quota_store = previous_quota


def test_unauthenticated_and_regular_user_cannot_create_keys(admin_ctx):
    ctx = admin_ctx
    client = ctx["client"]
    assert client.post("/admin/keys", json={"name": "attempt"}).status_code == 401
    assert client.post(
        "/admin/keys",
        headers=ctx["user_headers"],
        json={"name": "attempt"},
    ).status_code == 403


def test_admin_can_create_non_admin_key_and_raw_key_is_issued_once(admin_ctx):
    ctx = admin_ctx
    res = ctx["client"].post(
        "/admin/keys",
        headers=ctx["admin_headers"],
        json={"name": "new-client"},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert isinstance(body["api_key"], str) and body["api_key"]
    assert body["name"] == "new-client"
    principal = run(ctx["keys"].authenticate(body["api_key"]))
    assert principal is not None
    assert principal.id == body["id"]
    assert principal.is_admin is False
    assert "api_key" not in str(principal)


def test_admin_cannot_create_other_admin_using_public_body(admin_ctx):
    ctx = admin_ctx
    res = ctx["client"].post(
        "/admin/keys",
        headers=ctx["admin_headers"],
        json={"name": "privileged", "is_admin": True},
    )
    assert res.status_code == 422, res.text


def test_admin_sets_and_reads_quota(admin_ctx):
    ctx = admin_ctx
    path = f'/admin/keys/{ctx["user_id"]}/quota'
    missing = ctx["client"].get(path, headers=ctx["admin_headers"])
    assert missing.status_code == 404

    response = ctx["client"].put(
        path,
        headers=ctx["admin_headers"],
        json={"token_limit": 1000},
    )
    assert response.status_code == 200, response.text
    assert response.json()["key_id"] == ctx["user_id"]
    assert response.json()["token_limit"] == 1000
    assert response.json()["tokens_used"] == 0
    assert response.json()["tokens_reserved"] == 0

    fetched = ctx["client"].get(path, headers=ctx["admin_headers"])
    assert fetched.status_code == 200, fetched.text
    assert fetched.json() == response.json()


def test_admin_quota_rejects_bad_values_and_unknown_key(admin_ctx):
    ctx = admin_ctx
    client = ctx["client"]
    path = f'/admin/keys/{ctx["user_id"]}/quota'
    for value in [-1, True, 2.5]:
        response = client.put(
            path, headers=ctx["admin_headers"], json={"token_limit": value}
        )
        assert response.status_code == 422, (value, response.text)

    nonexistent_id = 10_000_000
    response = client.put(
        f"/admin/keys/{nonexistent_id}/quota",
        headers=ctx["admin_headers"],
        json={"token_limit": 100},
    )
    assert response.status_code == 404, response.text


def test_regular_user_cannot_manage_quotas(admin_ctx):
    ctx = admin_ctx
    path = f'/admin/keys/{ctx["user_id"]}/quota'
    assert ctx["client"].put(
        path, headers=ctx["user_headers"], json={"token_limit": 2000}
    ).status_code == 403
    assert ctx["client"].get(
        path, headers=ctx["user_headers"]
    ).status_code == 403


def test_admin_revokes_other_key_but_not_own_key(admin_ctx):
    ctx = admin_ctx
    client = ctx["client"]
    self_response = client.delete(
        f'/admin/keys/{ctx["admin_id"]}', headers=ctx["admin_headers"]
    )
    assert self_response.status_code == 409, self_response.text

    revoked = client.delete(
        f'/admin/keys/{ctx["user_id"]}', headers=ctx["admin_headers"]
    )
    assert revoked.status_code == 204, revoked.text
    assert run(ctx["keys"].authenticate(ctx["user_headers"]["Authorization"].split(" ", 1)[1])) is None

    assert client.delete(
        "/admin/keys/10000000", headers=ctx["admin_headers"]
    ).status_code == 404
