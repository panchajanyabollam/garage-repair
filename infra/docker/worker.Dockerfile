# DoorDesk worker image: one container per queue, e.g. `python -m app.main_worker notifier`.
# Build context: ./backend
FROM python:3.12-slim
RUN pip install --no-cache-dir "uv==0.11.*"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv PATH="/opt/venv/bin:$PATH"
WORKDIR /srv
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY app ./app
COPY packs ./packs
COPY config ./config
RUN uv sync --frozen --no-dev && useradd --uid 10001 --no-create-home app \
 && python -c "from zoneinfo import ZoneInfo; ZoneInfo('America/Chicago'); ZoneInfo('Asia/Kolkata')"
USER app
ARG GIT_SHA=dev
ENV GIT_SHA=$GIT_SHA WORKER_HEARTBEAT_FILE=/tmp/worker-heartbeat
HEALTHCHECK --interval=10s --timeout=3s --retries=5 CMD ["python", "-m", "app.workers.healthcheck", "30"]
ENTRYPOINT ["python", "-m", "app.main_worker"]
CMD ["system"]
