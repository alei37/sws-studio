"""pytest 共享设置：确保 GUI 测试在无显示环境下运行。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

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


@pytest.fixture(autouse=True)
def _no_modal_dialogs(monkeypatch):
    """**所有** QMessageBox 静态方法在测试里变成 no-op。

    否则代码里任何一个 ``QMessageBox.warning(...)``（异常路径的兜底）都会弹出
    **模态**对话框 ⇒ offscreen 下测试永远卡住（踩过：一次导出异常让整套
    pytest 挂了 14 小时）。测试自己 monkeypatch 的目标优先级更高（后 applied）。
    """
    try:
        from PySide6.QtWidgets import QMessageBox
    except ImportError:  # pragma: no cover
        yield
        return
    for name, default in (("warning", QMessageBox.Ok), ("information", QMessageBox.Ok),
                           ("critical", QMessageBox.Ok), ("question", QMessageBox.Yes)):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *a, _d=default, **k: _d))
    yield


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
