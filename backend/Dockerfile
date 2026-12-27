# ==============================================================================
# AI Study Assistant — Production Backend Image (linux/arm64 compatible)
# Target: Oracle Cloud Always Free ARM64 VM (2 OCPU / 12 GB RAM)
# Runs as non-root behind Caddy reverse proxy. No secrets baked into image.
# ==============================================================================

FROM python:3.12-slim-bookworm AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DATA_DIR=/data \
    HF_HOME=/data/hf_cache \
    HOST=0.0.0.0 \
    PORT=5000 \
    FLASK_DEBUG=false \
    TRUST_PROXY_COUNT=1

# Minimal native runtime libraries required by FAISS / PyMuPDF / PyTorch on ARM64.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libgomp1 \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Create unprivileged runtime user and persistent mount directory.
RUN groupadd --system --gid 10001 appgroup \
    && useradd --system --uid 10001 --gid appgroup --home-dir /app --shell /usr/sbin/nologin appuser \
    && mkdir -p /app /data/hf_cache \
    && chown -R appuser:appgroup /app /data

WORKDIR /app

# Install pinned production dependencies first for optimal layer caching.
COPY requirements.txt requirements-prod.txt ./
RUN pip install --no-cache-dir -r requirements-prod.txt

# Copy backend source only (.dockerignore excludes .env, data/, venv/, tests/, frontend/).
COPY --chown=appuser:appgroup app.py auth_service.py chat_service.py config.py db.py \
    document_service.py gemini_client.py pdf_extractor.py recommend_service.py \
    study_modes.py wsgi.py ./
COPY --chown=appuser:appgroup retrieval ./retrieval

USER appuser

EXPOSE 5000
STOPSIGNAL SIGTERM

# Compatibility health check using Python stdlib (no extra curl/wget package).
HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
    CMD python -c "import urllib.request; r = urllib.request.urlopen('http://127.0.0.1:5000/health', timeout=4); assert r.status == 200"

# Single worker + 4 threads avoids SQLite multi-process lock contention, loads
# sentence-transformers once in RAM, and keeps in-memory cache/rate-limiter consistent.
CMD ["gunicorn", "--workers", "1", "--threads", "4", "--timeout", "120", "--graceful-timeout", "30", "--bind", "0.0.0.0:5000", "--access-logfile", "-", "--error-logfile", "-", "wsgi:app"]
