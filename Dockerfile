FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PRICEPULSE_DB_PATH=/app/data/pricepulse.db \
    PRICEPULSE_HEADLESS=true

WORKDIR /app

COPY pyproject.toml requirements.txt README.md ./
COPY src ./src
COPY static ./static
COPY config ./config

RUN pip install --upgrade pip \
    && pip install -e . \
    && playwright install --with-deps chromium

RUN mkdir -p /app/data

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import httpx; r = httpx.get('http://127.0.0.1:8000/api/health'); r.raise_for_status()"

CMD ["uvicorn", "pricepulse.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
