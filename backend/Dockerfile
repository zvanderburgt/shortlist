FROM ghcr.io/astral-sh/uv:0.13.15 AS uv
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN --mount=from=uv,source=/uv,target=/bin/uv \
    uv sync --locked --no-dev --no-install-project --no-cache

COPY app ./app
COPY alembic.ini ./
COPY alembic ./alembic

# Older upgrades can leave root-only files and directories in the build context.
RUN chmod -R a+rX app alembic alembic.ini

RUN addgroup --system shortlist \
    && adduser --system --ingroup shortlist --no-create-home shortlist \
    && install -d -m 0700 -o shortlist -g shortlist /var/lib/shortlist

USER shortlist

EXPOSE 8000

CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1"]
