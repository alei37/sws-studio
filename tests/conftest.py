"""pytest 共享设置：确保 GUI 测试在无显示环境下运行。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def pytest_configure(config):
    """GUI 测试依赖 PySide6；没装就跳过（纯 core 测试仍可跑）。"""
    try:
        import PySide6  # noqa: F401
    except ImportError:  # pragma: no cover
        return


try:  # 共享 win fixture（各模块自己的同名 fixture 优先）
    import pytest as _pytest

    @_pytest.fixture()
    def win(qtbot, tmp_path):
        from swsstudio.config import AppConfig, DEMO_DATA_DIR
        from swsstudio.ui.main_window import MainWindow

        cfg = AppConfig(
            db_path=str(tmp_path / "review.sqlite"),
            cache_dir=str(tmp_path / "cache"),
            data_roots=[str(DEMO_DATA_DIR)],
            mfast_root=str(tmp_path / "no_mfast"),
        )
        cfg.set_path(tmp_path / "config.json")   # 别把测试设置写进用户配置
        cfg.ensure_dirs()
        w = MainWindow(config=cfg)
        qtbot.addWidget(w)
        w.show()
        return w
except ImportError:  # pragma: no cover
    pass
