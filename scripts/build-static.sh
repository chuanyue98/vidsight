#!/bin/sh
# Build generated frontend assets in web/static (gitignored).
set -eu
cd "$(dirname "$0")/.."
npm run build
