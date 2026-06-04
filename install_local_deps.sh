#!/usr/bin/env bash
set -euo pipefail

if ! command -v ffmpeg >/dev/null 2>&1; then
  if command -v apt >/dev/null 2>&1; then
    echo "ffmpeg is missing. Install it with:"
    echo "  sudo apt install ffmpeg"
  elif command -v brew >/dev/null 2>&1; then
    echo "ffmpeg is missing. Install it with:"
    echo "  brew install ffmpeg"
  else
    echo "ffmpeg is missing. Install it with your system package manager."
  fi
  exit 1
fi

if ! command -v uv >/dev/null 2>&1; then
  echo "uv is missing. Installing uv to the current user..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi

UV_CACHE_DIR=.uv-cache uv sync

echo
echo "Installed local dependencies with uv."
echo "Run with:"
echo "  ./vidsight summarize 'https://www.bilibili.com/video/BV...'"
echo "  ./serve"
