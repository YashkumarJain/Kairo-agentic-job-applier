# Jarvis v2 - multi-stage build, Python 3.13-slim, non-root, binds to Cloud Run's $PORT.
FROM python:3.13-slim AS build
WORKDIR /app
COPY requirements.txt .
RUN pip install --user --no-cache-dir -r requirements.txt
# Bake the local embedding model into the image so a cold start never downloads it.
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/app/models')"

FROM python:3.13-slim
WORKDIR /app
RUN useradd -m appuser
COPY --from=build /root/.local /home/appuser/.local
COPY --from=build /app/models /app/models
ENV PATH=/home/appuser/.local/bin:$PATH PYTHONUNBUFFERED=1 EMBED_CACHE_DIR=/app/models \
    CHROMA_PERSIST_DIR=/app/chroma_index ANONYMIZED_TELEMETRY=False HF_HUB_OFFLINE=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
# Headless Chromium for careers sites that render only in a browser (jarvis/discovery/page_reader.py)
RUN PYTHONUSERBASE=/home/appuser/.local python -m playwright install --with-deps chromium && chmod -R a+rx /ms-playwright
COPY . .
RUN chown -R appuser:appuser /app /home/appuser/.local
USER appuser
EXPOSE 8080
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080} --timeout-keep-alive 75 --proxy-headers --forwarded-allow-ips=*"]
