# Stage 1: build the frontend. web/static/ isn't committed (see .gitignore),
# so the runtime image has to build it itself.
FROM node:22-slim AS frontend
WORKDIR /app
COPY package.json package-lock.json* ./
RUN npm ci
COPY vite.config.js index.html ./
COPY public/ ./public/
COPY scripts/ ./scripts/
COPY frontend/ ./frontend/
RUN npm run build

# Stage 2: Vidsight one-command container image.
# Matches pyproject `requires-python = ">=3.10"`; uses 3.12 slim for amd64.
FROM python:3.12-slim

# ffmpeg is required at runtime for audio/video extraction and ASR.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Install uv (the project's dependency manager) into a stable location.
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/

WORKDIR /app

# Install Python dependencies first so this layer is cached across code changes.
# uv.lock + pyproject.toml give a reproducible, locked install. The BuildKit
# cache mount keeps uv's download cache out of the image layers; bytecode is
# precompiled for faster container startup.
ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_CACHE_DIR=/root/.cache/uv
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

# Copy runtime application files and install the workspace project.
COPY cli/ ./cli/
COPY core/ ./core/
COPY platforms/ ./platforms/
COPY web/ ./web/
COPY models/manifest.json ./models/manifest.json
COPY README.md serve vidsight ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

# web/static/ isn't part of the copy above (untracked, gitignored) — pull in
# the build produced by the frontend stage.
COPY --from=frontend /app/web/static ./web/static

# Persisted at runtime via volumes (see docker-compose.yml).
ENV VIDSIGHT_DB_PATH=/app/data/library.db \
    VIDSIGHT_ARCHIVE_DIR=/app/data/archives \
    VIDSIGHT_MODELS_DIR=/app/data/models \
    VIDSIGHT_LOG_LEVEL=INFO \
    VIDSIGHT_ASR_DEVICE=auto \
    VIDSIGHT_ASR_COMPUTE_TYPE=auto

EXPOSE 8527

# Run uvicorn from the venv directly (no uv wrapper at runtime). Binding to
# 0.0.0.0 is container-internal; host exposure is controlled by the compose
# ports mapping (127.0.0.1 by default).
ENV PATH="/app/.venv/bin:$PATH"
CMD ["uvicorn", "web.app:app", "--host", "0.0.0.0", "--port", "8527"]
