FROM python:3.11-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends curl tesseract-ocr poppler-utils && rm -rf /var/lib/apt/lists/*
COPY services/ingestion/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY common ./common
COPY services/ingestion/app.py .
ENV SERVICE_NAME=ingestion PYTHONUNBUFFERED=1
RUN useradd -m app && mkdir -p /data/docs && chown -R app /app /data
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=3 CMD curl -fs http://localhost:8000/health || exit 1
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
