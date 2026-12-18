# Architecture E retrieval service (T69). Dependencies only: the code (graph/, services/, contracts/, seed/chunking.py) is
# mounted read-only by deploy/docker-compose.yml, so no source, data, licence or secret is baked into the image.
# Build context is the repo root; services/retrieval/Dockerfile.dockerignore admits only pyproject.toml and uv.lock.
FROM ghcr.io/astral-sh/uv:python3.14-bookworm-slim
ARG EXTRAS=""
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv PYTHONPATH=/app PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project $EXTRAS && rm -rf /root/.cache
RUN useradd --uid 10001 --no-create-home retrieval
USER retrieval
EXPOSE 8091
CMD ["/opt/venv/bin/python", "-m", "services.retrieval.server", "--port", "8091"]
