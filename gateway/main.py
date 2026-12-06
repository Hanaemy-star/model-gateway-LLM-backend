import httpx

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response, Depends

from redis.asyncio import Redis
from redis.exceptions import RedisError

from gateway.backends.factory import build_backends
from gateway.config import load_config
from gateway.routing.builder import build_model_routers
from gateway.cache import InMemoryTTLCache
from gateway.cache_policy import is_cacheable, make_cache_key
from gateway.redis_rate_limit import RedisSlidingWindow
from gateway.storage.api_keys import SQLiteAPIKeyStore
from gateway.auth import require_api_key
from gateway.storage.api_keys import APIKeyPrincipal
from gateway.storage.quota import SQLiteQuotaStore
from gateway.quota_policy import estimate_reservation_tokens
from gateway.admin import router as admin_router

from .schemas import ChatCompletionRequest

from prometheus_client import (
    generate_latest,
    CONTENT_TYPE_LATEST,
)

DB_PATH = (
    Path(__file__).resolve().parent.parent
    / "data"
    / "gateway.sqlite"
)

CONFIG_PATH = (
        Path(__file__).resolve().parent.parent
        / "configs"
        / "backends.yaml"
)

DEFAULT_MAX_TOKENS = 128

@asynccontextmanager
async def lifespan(app: FastAPI):
    async with httpx.AsyncClient(timeout=60.0, trust_env=False) as client:
        async with Redis.from_url(
            "redis://127.0.0.1:6379/0",
            decode_responses=True,
            socket_connect_timeout=1.0,
            socket_timeout=1.0,
        ) as redis:
            config = load_config(str(CONFIG_PATH))
            backends = build_backends(config, client)
            routers = build_model_routers(config, backends)
            cache = InMemoryTTLCache(ttl_seconds=60, max_entries=100)
            
            auth_store = SQLiteAPIKeyStore(DB_PATH)
            await auth_store.initialize()       

            quota_store = SQLiteQuotaStore(DB_PATH)
            await quota_store.initialize()
            
            app.state.routers = routers
            app.state.config = config
            app.state.cache = cache
            app.state.auth_store = auth_store
            app.state.quota_store = quota_store
            #временная переменная
            app.state.router = routers["qwen2.5:0.5b"]

            await redis.ping()

            app.state.rate_limiter = RedisSlidingWindow(
                redis=redis,
                limit=20,
                window_seconds=60,
            )
            yield


app = FastAPI(lifespan=lifespan)
app.include_router(admin_router)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "llm-gateway"}


@app.post("/v1/chat/completions")
async def completion(request: Request, 
                     payload: ChatCompletionRequest,
                     principal: APIKeyPrincipal = Depends(require_api_key)
                     ):
    # Пока не реализовали передачу SSE-потока, stream=True запрещён.
    if payload.stream:
        raise HTTPException(
            status_code=400,
            detail="Streaming пока не поддерживается",
        )

    model_name = payload.model
    router = request.app.state.routers.get(model_name)

    if router is None:
        raise HTTPException(
                 status_code=404,
                 detail="Запрашиваемый ресурс не найден"
                 )
    try:
        allowed = await request.app.state.rate_limiter.allow_request(
            identity=str(principal.id),
        )
    except RedisError as exc:
        raise HTTPException(
            status_code=503,
            detail="Rate limiting service unavailable",
        ) from exc
    if not allowed:
        raise HTTPException(
                status_code=429,
                detail="Rate limit exceeded",
                )
    payload_dump = payload.model_dump(exclude_none=True)
    payload_dump.setdefault(
            "max_tokens",
            DEFAULT_MAX_TOKENS,
            )
            
    if is_cacheable(payload_dump):
        key_hash = (
            f"{principal.id}:"
            f"{make_cache_key(payload_dump)}"
            )
        cached = request.app.state.cache.get(key_hash)
        if cached is not None:
            return cached

    quota_store = request.app.state.quota_store

    reserved_tokens = estimate_reservation_tokens(
                            payload_dump
                            )

    reservation_id = await quota_store.reserve(
                    key_id=principal.id,
                    tokens=reserved_tokens,
                    )
    if reservation_id is None:
        raise HTTPException(
             status_code=429,
             detail="Token quota exceeded",
             )
    actual_tokens = reserved_tokens
    try:         
        try:
            response = await router.generate(payload_dump)

            usage = (
                response.get("usage")
                if isinstance(response, dict)
                else getattr(response, "usage", None)
            )
            total_tokens = (
                usage.get("total_tokens")
                if isinstance(usage, dict)
                else getattr(usage, "total_tokens", None)
            )
            if (
                not isinstance(total_tokens, bool)
                and isinstance(total_tokens, int)
                and total_tokens >= 0
            ):
                actual_tokens = total_tokens
        except httpx.ConnectError as exc:
            raise HTTPException(
                status_code=503,
                detail="Нет соединения с LLM-бэкендом",
            ) from exc

        except httpx.TimeoutException as exc:
            raise HTTPException(
                status_code=504,
                detail="Превышено время ожидания LLM-бэкенда",
            ) from exc

        except httpx.HTTPStatusError as exc:
            upstream_status = exc.response.status_code
            passthrough_statuses = {400, 404, 422, 429, 503, 504}
            gateway_status = (
                upstream_status if upstream_status in passthrough_statuses else 502
            )

            raise HTTPException(
                status_code=gateway_status,
                detail=f"Ошибка LLM-бэкенда: HTTP {upstream_status}",
            ) from exc

    finally:
        await quota_store.settle(
            reservation_id=reservation_id,
            actual_tokens=actual_tokens,
        )
    if is_cacheable(payload_dump):
        key_hash = (f"{principal.id}:"
                   f"{make_cache_key(payload_dump)}"
                   )
        request.app.state.cache.put(key_hash, response)
    return response

@app.get("/metrics", include_in_schema=False)
def metrics():
    metrics_data= generate_latest()

    response = Response(
            content=metrics_data,
            media_type=CONTENT_TYPE_LATEST
            )
    return response
