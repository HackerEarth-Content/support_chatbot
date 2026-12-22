FROM python:3.14-slim

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first, so this layer is cached across code changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY . .

RUN useradd --system --uid 10001 app
USER app

# Client IPs (per-IP rate limits) come from X-Forwarded-For only when the connection is from
# one of these addresses: set it to the load balancer's range in each environment, or every
# user shares the load balancer's IP and its rate-limit bucket.
ENV FORWARDED_ALLOW_IPS=127.0.0.1
# Tracing (HTTP, SQL, and model/HubSpot calls via httpx), off until a collector is set:
# OTEL_SDK_DISABLED=false and OTEL_EXPORTER_OTLP_ENDPOINT=https://<collector>:4318.
ENV OTEL_SDK_DISABLED=true \
    OTEL_SERVICE_NAME=support-assistant \
    OTEL_TRACES_EXPORTER=otlp \
    OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf \
    OTEL_METRICS_EXPORTER=none \
    OTEL_LOGS_EXPORTER=none \
    OTEL_PYTHON_FASTAPI_EXCLUDED_URLS=health,ready

EXPOSE 8000
# On SIGTERM: stop accepting, give open reply streams 60 s, then the app drains detached
# replies for TURN_DRAIN_SECONDS. The orchestrator's stop grace must exceed both (100 s).
CMD ["opentelemetry-instrument", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--timeout-graceful-shutdown", "60"]
