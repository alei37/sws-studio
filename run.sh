#!/usr/bin/env bash
# 启动 SWS Studio（桌面 GUI）
set -euo pipefail
cd "$(dirname "$0")"
exec .venv/bin/python -m swsstudio "$@"
