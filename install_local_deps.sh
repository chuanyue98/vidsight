#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"

missing=()

# ffmpeg isn't installed by this script (needs sudo / a system package
# manager). Warn and keep going so the Python and frontend deps still land;
# yt-dlp needs it to merge separate video/audio streams.
if ! command -v ffmpeg >/dev/null 2>&1; then
  missing+=(ffmpeg)
  echo "WARNING: ffmpeg is missing (needed to merge downloaded video/audio). Install it with:"
  if command -v apt >/dev/null 2>&1; then
    echo "  sudo apt install ffmpeg"
  elif command -v brew >/dev/null 2>&1; then
    echo "  brew install ffmpeg"
  else
    echo "  your system package manager"
  fi
  echo
fi

if ! command -v uv >/dev/null 2>&1; then
  echo "uv is missing. Installing uv to the current user..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi

UV_CACHE_DIR=.uv-cache uv sync --group playwright

if ! command -v npm >/dev/null 2>&1; then
  export NVM_DIR="${NVM_DIR:-$HOME/.nvm}"
  if [ -s "$NVM_DIR/nvm.sh" ]; then
    set +u
    # shellcheck source=/dev/null
    . "$NVM_DIR/nvm.sh"
    set -u
  fi
fi

if command -v npm >/dev/null 2>&1; then
  npm ci
else
  missing+=(npm)
  echo
  echo "WARNING: npm is missing; frontend dependencies were not installed."
  echo "  Install Node.js (which ships npm), then run: npm ci"
fi

echo
echo "Installed local dependencies with uv."
echo "Run with:"
echo "  ./vidsight summarize 'https://www.bilibili.com/video/BV...'"
echo "  ./serve"

if [ ${#missing[@]} -gt 0 ]; then
  echo
  echo "Still missing: ${missing[*]} (see warnings above)."
  exit 1
fi
