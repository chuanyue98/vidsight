#!/bin/bash
# run_tests.sh - Test runner for Vidsight

# Exit on error
set -e

echo "🚀 Running Vidsight Test Suite..."

# Ensure environment is synced
uv sync --quiet

# Run pytest with current directory in PYTHONPATH
PYTHONPATH=. uv run pytest "$@"

echo "✅ All tests passed!"
