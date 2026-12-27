"""Production WSGI entry point for Gunicorn.

Run behind Caddy with:
    gunicorn --workers 1 --threads 4 --timeout 120 --graceful-timeout 30 \
        --bind 0.0.0.0:5000 wsgi:app

Note: 1 worker with multiple threads is intentional for this single-instance
Oracle Always Free deployment:
- Avoids SQLite multi-process write lock contention ('database is locked').
- Loads sentence-transformers/all-MiniLM-L6-v2 and PyTorch only once in RAM.
- Keeps the in-memory recommendation cache and rate limiter consistent.
"""

from app import create_app

app = create_app()
