#!/bin/bash
# 构建 Web 前端 → swsstudio/web/static/（后端直接托管）
# 用法：bash scripts/build_web.sh [--check]
#   --check  只做类型检查（vue-tsc），不产出新的静态文件
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT/frontend"

if ! command -v pnpm >/dev/null 2>&1; then
  echo "❌ 需要 pnpm（npm i -g pnpm 或 corepack enable）" >&2
  exit 1
fi
if [ ! -d node_modules ]; then
  echo "→ 安装前端依赖…"
  pnpm install --frozen-lockfile 2>/dev/null || pnpm install
fi

if [ "${1:-}" = "--check" ]; then
  pnpm exec vue-tsc -b --noEmit
  echo "✅ 类型检查通过"
  exit 0
fi

rm -rf "$ROOT/swsstudio/web/static"
pnpm run build
echo
echo "✅ 已构建到 swsstudio/web/static/"
du -sh "$ROOT/swsstudio/web/static" 2>/dev/null || true
