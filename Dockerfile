# syntax=docker/dockerfile:1
# ---------------------------------------------------------------------------
# Krikbuzz Live - single-image deployment (React build + FastAPI + WebSocket)
# Run with exactly ONE uvicorn worker: WebSocket rooms, chat locks, the
# commentary queue and the demo simulator live in this process.
# ---------------------------------------------------------------------------

# ---------- Stage 1: build the React/Vite frontend ----------
FROM node:22-alpine AS frontend-build
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---------- Stage 2: Python runtime serving API, /ws and the SPA ----------
FROM python:3.11-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    FRONTEND_DIST_DIR=/app/frontend_dist

WORKDIR /app

COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/app ./app
COPY --from=frontend-build /frontend/dist ./frontend_dist

# Run as an unprivileged user.
RUN useradd --create-home --uid 10001 krikbuzz && chown -R krikbuzz:krikbuzz /app
USER krikbuzz

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
  CMD python -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3).status == 200 else 1)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips", "*"]
