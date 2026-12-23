#!/bin/sh
set -eu
cd "$(dirname "$0")"
if ! command -v uv >/dev/null 2>&1; then
    echo "Install uv from https://docs.astral.sh/uv/ and open Start-Arena.command again."
    exit 1
fi
exec uv run --locked tq-arena setup --guided
