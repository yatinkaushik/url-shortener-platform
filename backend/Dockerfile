FROM python:3.14-alpine@sha256:fc403c2c50f4565c87acd31ec1c134cd3bbd7819a35f3018307515d7ed1f6c86 AS base

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

RUN addgroup -S -g 10001 appuser \
    && adduser -S -u 10001 -G appuser -H -s /sbin/nologin appuser

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/
COPY migrations/ ./migrations/

FROM base AS test

COPY requirements-dev.txt pyproject.toml ./
RUN pip install --no-cache-dir -r requirements-dev.txt

COPY tests/ ./tests/

CMD ["pytest", "-v"]

FROM base AS runtime

# Remove package manager and ensurepip wheels from immutable runtime image
# (eliminates vendored setuptools CVE-2025-47273 and runtime pip surface).
RUN python -m pip uninstall -y pip \
    && rm -rf /usr/local/lib/python3.14/ensurepip

USER 10001:10001

EXPOSE 8000

CMD ["sh", "-c", "rm -rf /tmp/prom_multiproc && mkdir -p /tmp/prom_multiproc && if [ \"${RUN_MIGRATIONS_BEFORE_START:-false}\" = \"true\" ]; then python -m app.db.migrate up; fi && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers ${UVICORN_WORKERS:-2} --timeout-keep-alive 30"]
