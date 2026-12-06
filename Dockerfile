# syntax=docker/dockerfile:1

FROM ghcr.io/astral-sh/uv:latest AS uv-bin

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv

COPY --from=uv-bin /uv /uvx /bin/

WORKDIR /app

# Install locked runtime dependencies before copying application code.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY gateway ./gateway
COPY configs ./configs

RUN useradd --uid 10001 --user-group --create-home gateway \
    && mkdir -p /app/data \
    && chown -R gateway:gateway /app /opt/venv

ENV PATH="/opt/venv/bin:${PATH}" \
    GATEWAY_CONFIG_PATH=/app/configs/backends.docker.yaml \
    GATEWAY_DB_PATH=/app/data/gateway.sqlite \
    REDIS_URL=redis://redis:6379/0

USER 10001:10001

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=3s --start-period=30s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)" || exit 1

CMD ["python", "-m", "gateway", "serve", "--host", "0.0.0.0", "--port", "8000"]
