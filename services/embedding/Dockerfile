FROM python:3.11-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*
COPY services/embedding/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# bake the model into the image so replicas start fast and offline
RUN python -c "from fastembed import TextEmbedding; TextEmbedding(\"BAAI/bge-small-en-v1.5\", cache_dir=\"/models\")"
COPY common ./common
COPY services/embedding/app.py .
ENV SERVICE_NAME=embedding PYTHONUNBUFFERED=1
RUN useradd -m app && mkdir -p /data/docs /models && chown -R app /app /data /models
USER app
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=3 CMD curl -fs http://localhost:8000/health || exit 1
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
