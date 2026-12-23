FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN useradd --create-home appuser \
    && mkdir -p logs \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

# Schema init is idempotent; seeding is never automatic on start.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os, urllib.request; port = os.getenv('PORT') or os.getenv('APP_PORT') or '8000'; urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=4)" || exit 1

CMD ["sh", "-c", "python -m db.init && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-${APP_PORT:-8000}} --no-access-log"]
