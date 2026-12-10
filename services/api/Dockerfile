FROM ghcr.io/astral-sh/uv:0.11.23 AS uv
FROM python:3.12-slim-bookworm AS builder
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/app/.venv UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy
WORKDIR /app
COPY services/api/pyproject.toml services/api/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY .build/wheels/miprism_protocol-1.2.0-py3-none-any.whl /tmp/wheels/
RUN uv pip install --python /app/.venv/bin/python --no-deps /tmp/wheels/miprism_protocol-1.2.0-py3-none-any.whl

FROM python:3.12-slim-bookworm AS runtime
ENV PATH=/app/.venv/bin:$PATH PYTHONPATH=/app/src PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
RUN groupadd --system miprism && useradd --system --gid miprism miprism
RUN install -d -o miprism -g miprism -m 0700 /var/lib/miprism-web
COPY --from=builder /app/.venv /app/.venv
COPY services/api/src/ src/
COPY services/api/alembic/ alembic/
COPY services/api/alembic.ini ./
USER miprism
EXPOSE 8000
CMD ["uvicorn", "miprism_web.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
