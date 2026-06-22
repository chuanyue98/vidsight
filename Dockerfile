# Vidsight one-command container image.
# Matches pyproject `requires-python = ">=3.10"`; uses 3.12 slim for amd64.
FROM python:3.12-slim

# ffmpeg: audio/video extraction and ASR. libgomp1: provides libgomp.so.1,
# dynamically linked by faster-whisper's ctranslate2/onnxruntime backends
# (absent from python:*-slim) — without it any transcribe path crashes on import.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# Install uv (the project's dependency manager) into a stable location.
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/

WORKDIR /app

# Install Python dependencies first so this layer is cached across code changes.
# uv.lock + pyproject.toml give a reproducible, locked install.
ENV UV_CACHE_DIR=/app/.uv-cache \
    UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

# Copy the rest of the project, including the committed frontend build (web/static).
COPY . .

# Persisted at runtime via volumes (see docker-compose.yml).
ENV VIDSIGHT_DB_PATH=/app/data/library.db \
    VIDSIGHT_ARCHIVE_DIR=/app/data/archives \
    VIDSIGHT_LOG_LEVEL=INFO \
    VIDSIGHT_ASR_DEVICE=cpu \
    VIDSIGHT_ASR_COMPUTE_TYPE=int8

EXPOSE 8000

# Same server invocation as ./serve, but bound to 0.0.0.0 for container access.
CMD ["uv", "run", "--no-sync", "uvicorn", "web.app:app", "--host", "0.0.0.0", "--port", "8000"]
