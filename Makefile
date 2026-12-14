# SWS Studio —— 常用入口（Web 版）
.PHONY: help web web-lan build dev test test-fast scan install lint demo venv

help:
	@echo "make web       启动 Web 服务（仅本机 127.0.0.1:8765，自动开浏览器）"
	@echo "make web-lan   启动 Web 服务并允许局域网访问（自动生成 token，看日志）"
	@echo "make build     构建前端 → swsstudio/web/static/"
	@echo "make dev       前端热更新（vite dev，代理到 :8765）"
	@echo "make test      全量测试（含真实数据对拍）"
	@echo "make test-fast 跳过慢测试"
	@echo "make scan      只扫描工作区并打印统计"
	@echo "make demo      生成合成 demo 数据（无需真实数据）"

web:
	.venv/bin/python -m swsstudio web --dataset config

web-lan:
	.venv/bin/python -m swsstudio web --lan --port 8765 --dataset config

build:
	bash scripts/build_web.sh

dev:
	cd frontend && pnpm run dev

test:
	.venv/bin/python -m pytest -q

test-fast:
	.venv/bin/python -m pytest -q -m "not slow"

scan:
	.venv/bin/python -m swsstudio scan

venv:
	python3 -m venv .venv
	.venv/bin/pip install -U pip

install: venv
	.venv/bin/pip install -e ".[dev]"
	bash scripts/build_web.sh

# 生成 18 条已知真值的合成 demo（不需要任何真实数据）
demo:
	.venv/bin/python -m swsstudio.tools.make_demo

lint:
	cd frontend && pnpm exec vue-tsc -b --noEmit
	.venv/bin/python -m ruff check swsstudio tests scripts 2>/dev/null || true
