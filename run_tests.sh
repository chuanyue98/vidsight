#!/bin/bash
# run_tests.sh - Test runner for Vidsight

# Exit on error
set -e

echo "🚀 Running Vidsight Test Suite..."

# Ensure environment is synced with dev group
uv sync --group dev --quiet

# Run pytest (configuration is in pyproject.toml)
uv run pytest "$@"

echo "✅ All tests passed!"
