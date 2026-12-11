# One container: FastAPI serves the API and the built React app on $PORT.
#   docker build -t sf-planner .
#   docker run -p 8000:8000 --env-file .env sf-planner        # open http://localhost:8000

# 1. Build the React app.
FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# 2. The Python backend, the agents and the knowledge base.
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH"

# Dependencies first so code changes don't reinstall them. pytest is included: the Evals tab runs the
# regression tests.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project

COPY . .
COPY --from=web /web/dist frontend/dist

# kb.sqlite is not in git: build it from the committed records (no network, no model calls).
RUN python kb/scripts/build_kb.py

ENV PORT=8000
EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn api.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
