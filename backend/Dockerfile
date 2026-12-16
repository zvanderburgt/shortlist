FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY pyproject.toml ./
COPY app ./app
COPY alembic.ini ./
COPY alembic ./alembic

RUN pip install --no-cache-dir . \
    && addgroup --system shortlist \
    && adduser --system --ingroup shortlist --no-create-home shortlist \
    && install -d -m 0700 -o shortlist -g shortlist /var/lib/shortlist /var/lib/matching \
    && chown -R shortlist:shortlist /app

USER shortlist

EXPOSE 8000

CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1"]
