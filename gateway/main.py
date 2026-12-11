import httpx
import anyio
import os

from contextlib import asynccontextmanager
from pathlib import Path
from typing import NoReturn

from fastapi import FastAPI, HTTPException, Request, Response, Depends
from fastapi.responses import StreamingResponse

from redis.asyncio import Redis
from redis.exceptions import RedisError

from gateway.backends.factory import build_backends
from gateway.config import load_config
from gateway.routing.builder import build_model_routers
from gateway.health import BackendHealthRegistry, BackendHealthChecker
from gateway.cache import InMemoryTTLCache
from gateway.cache_policy import is_cacheable, make_cache_key
from gateway.redis_rate_limit import RedisSlidingWindow
from gateway.storage.api_keys import SQLiteAPIKeyStore, APIKeyPrincipal
from gateway.storage.quota import SQLiteQuotaStore
from gateway.auth import require_api_key, require_admin
from gateway.quota_policy import estimate_reservation_tokens
from gateway.streaming import relay_sse_stream
from gateway.admin import router as admin_router
from .schemas import ChatCompletionRequest

from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
from prometheus_fastapi_instrumentator import Instrumentator

from gateway.observability.logging import configure_logging
from gateway.observability.middleware import RequestIDLoggingMiddleware
from gateway.observability.metrics import record_tokens


DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "gateway.sqlite"
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "configs" / "backends.yaml"

DB_PATH = Path(os.getenv("GATEWAY_DB_PATH", str(DEFAULT_DB_PATH)))
CONFIG_PATH = Path(os.getenv("GATEWAY_CONFIG_PATH", str(DEFAULT_CONFIG_PATH)))
REDIS_URL = os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0")

DEFAULT_MAX_TOKENS = 128


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with httpx.AsyncClient(timeout=60.0, trust_env=False) as client:
        async with Redis.from_url(
            REDIS_URL,
            decode_responses=True,
            socket_connect_timeout=1.0,
            socket_timeout=1.0,
        ) as redis:
            config = load_config(str(CONFIG_PATH))
            backends = build_backends(config, client)
            health_registry = BackendHealthRegistry(config.backends)
            routers = build_model_routers(config, backends, health_registry=health_registry)
            health_checker = BackendHealthChecker(
                client,
                config.backends,
                health_registry,
                interval_seconds=5.0,
                timeout_seconds=2.0,
            )
            cache = InMemoryTTLCache(ttl_seconds=60, max_entries=100)

            auth_store = SQLiteAPIKeyStore(DB_PATH)
            await auth_store.initialize()
            quota_store = SQLiteQuotaStore(DB_PATH)
            await quota_store.initialize()

            app.state.health_registry = health_registry
            app.state.routers = routers
            app.state.config = config
            app.state.cache = cache
            app.state.auth_store = auth_store
            app.state.quota_store = quota_store
            app.state.router = routers["qwen2.5:0.5b"]

            await redis.ping()
            app.state.rate_limiter = RedisSlidingWindow(
                redis=redis,
                limit=20,
                window_seconds=60,
            )
            health_checker.start()
            try:
                yield
            finally:
                await health_checker.stop()


configure_logging()
app = FastAPI(lifespan=lifespan)
app.include_router(admin_router)

# Instrument HTTP status and latency, without registering a second /metrics URL.
Instrumentator(excluded_handlers=["/metrics"]).instrument(app)
# Added last to keep request_id in the context throughout the full SSE response.
app.add_middleware(RequestIDLoggingMiddleware)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "llm-gateway"}


@app.get("/admin/backends/health")
async def backend_health(
    request: Request,
    admin: APIKeyPrincipal = Depends(require_admin),
):
    return {"backends": request.app.state.health_registry.snapshot()}


def _raise_backend_error(exc: Exception) -> NoReturn:
    if isinstance(exc, httpx.TimeoutException):
        raise HTTPException(
            status_code=504,
            detail="Превышено время ожидания LLM-бэкенда",
        ) from exc

    if isinstance(exc, (httpx.NetworkError, httpx.ProtocolError)):
        raise HTTPException(
            status_code=503,
            detail="Нет соединения с LLM-бэкендом",
        ) from exc

    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        passthrough_statuses = {400, 404, 422, 429, 503, 504}
        gateway_status = status if status in passthrough_statuses else 502
        raise HTTPException(
            status_code=gateway_status,
            detail=f"Ошибка LLM-бэкенда: HTTP {status}",
        ) from exc

    raise exc


@app.post("/v1/chat/completions")
async def completion(
    request: Request,
    payload: ChatCompletionRequest,
    principal: APIKeyPrincipal = Depends(require_api_key),
):
    model_name = payload.model
    router = request.app.state.routers.get(model_name)
    if router is None:
        raise HTTPException(
            status_code=404,
            detail="Запрашиваемый ресурс не найден",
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
    payload_dump.setdefault("max_tokens", DEFAULT_MAX_TOKENS)

    # Streaming never uses the in-memory response cache.
    if is_cacheable(payload_dump):
        key_hash = f"{principal.id}:{make_cache_key(payload_dump)}"
        cached = request.app.state.cache.get(key_hash)
        if cached is not None:
            return cached

    quota_store = request.app.state.quota_store
    reserved_tokens = estimate_reservation_tokens(payload_dump)
    reservation_id = await quota_store.reserve(
        key_id=principal.id,
        tokens=reserved_tokens,
    )
    if reservation_id is None:
        raise HTTPException(
            status_code=429,
            detail="Token quota exceeded",
        )

    if payload.stream:
        stream_payload = payload_dump.copy()
        stream_payload["stream"] = True
        stream_payload["stream_options"] = {"include_usage": True}

        try:
            session = await router.open_stream(stream_payload)
        except BaseException as exc:
            # The response has not started: settle and preserve HTTP errors.
            with anyio.CancelScope(shield=True):
                await quota_store.settle(
                    reservation_id=reservation_id,
                    actual_tokens=reserved_tokens,
                )
            if isinstance(exc, Exception):
                _raise_backend_error(exc)
            raise

        return StreamingResponse(
            relay_sse_stream(
                session=session,
                quota_store=quota_store,
                reservation_id=reservation_id,
                reserved_tokens=reserved_tokens,
                model_name=model_name,
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    actual_tokens = reserved_tokens
    reported_usage = False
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
                isinstance(total_tokens, int)
                and not isinstance(total_tokens, bool)
                and total_tokens >= 0
            ):
                actual_tokens = total_tokens
                reported_usage = True
        except (
            httpx.TimeoutException,
            httpx.NetworkError,
            httpx.ProtocolError,
            httpx.HTTPStatusError,
        ) as exc:
            _raise_backend_error(exc)
    finally:
        await quota_store.settle(
            reservation_id=reservation_id,
            actual_tokens=actual_tokens,
        )
        record_tokens(model_name, actual_tokens, reported_usage)

    if is_cacheable(payload_dump):
        key_hash = f"{principal.id}:{make_cache_key(payload_dump)}"
        request.app.state.cache.put(key_hash, response)

    return response


@app.get("/metrics", include_in_schema=False)
def metrics():
    metrics_data = generate_latest()
    return Response(
        content=metrics_data,
        media_type=CONTENT_TYPE_LATEST,
    )
