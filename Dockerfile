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

# Schema creation is idempotent (CREATE TABLE IF NOT EXISTS). Seeding is never
# automatic on start.
CMD ["sh", "-c", "python -m db.init && exec uvicorn app.main:app --host 0.0.0.0 --port ${APP_PORT:-8000} --no-access-log"]
