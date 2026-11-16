# SWS Studio — 常用任务入口
#
#   make run          启动 GUI（demo 数据）
#   make run-real     启动 GUI（真实数据目录，读 AppConfig）
#   make test         全部测试（core/engines/GUI/queue/标注/历史回放/交互/表格模型/检查模式，245 项）
#   make selfcheck    离屏自检 + 截图到 docs/screenshots/
#   make realcheck    真实数据 GUI 内 MFAST 验收（与历史 tsv 对比）
#   make scan         真实目录扫描性能基准
#   make queue-check  核验队列对接自检（主项目两张核验表能否全部对到）
#   make clean        清理缓存

PY   := .venv/bin/python
PIP  := .venv/bin/pip

.PHONY: all venv install run run-real test selfcheck realcheck scan queue-check screenshots clean distclean

all: help

help:
	@sed -n '2,13p' Makefile

venv:
	@if [ ! -x "$(PY)" ]; then \
		echo ">> 创建 venv（继承系统站点包）"; \
		/home/ljl/miniforge3/envs/swsbench/bin/python -m venv --system-site-packages .venv; \
	fi

install: venv
	$(PIP) install -r requirements.txt

run: venv
	./run.sh

run-real: venv
	./run.sh --dataset config

test: venv
	$(PY) -m pytest -q

selfcheck: venv
	$(PY) scripts/selfcheck.py

realcheck: venv
	$(PY) scripts/realcheck.py

scan: venv
	$(PY) scripts/scan_bench.py

queue-check: venv
	$(PY) scripts/queue_check.py

screenshots: selfcheck

clean:
	find . -name '__pycache__' -type d -prune -exec rm -rf {} +
	rm -rf .pytest_cache build dist *.egg-info
	rm -f docs/screenshots/.tmp/*.png 2>/dev/null || true

distclean: clean
	rm -rf .venv
