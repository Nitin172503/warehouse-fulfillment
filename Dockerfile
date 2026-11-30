# --- 1. build the React front end ---------------------------------------------
FROM node:20-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# --- 2. Python app serving the API and the built front end -----------------------
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.12.8 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
COPY alembic.ini ./
COPY migrations ./migrations
RUN uv sync --frozen --no-dev
COPY --from=web /web/dist ./frontend/dist

RUN useradd --create-home --uid 10001 app && chown -R app /app
USER app
ENV PORT=8000 WMS_COOKIE_SECURE=1
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/api/health')"
# Migrations run on start-up (idempotent); then the web app + background worker.
CMD ["sh", "-c", "exec /app/.venv/bin/wms serve --host 0.0.0.0 --port ${PORT}"]
