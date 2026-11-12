"""主题切换（浅色默认 / 运行时可切）的回归测试。"""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

from swsstudio.config import AppConfig
from swsstudio.ui import theme as T


def test_default_theme_is_light():
    assert AppConfig().theme == "light"
    assert T.DEFAULT_THEME == "light"
    assert T.theme_colors("light")["BG1"] == "#ffffff"
    assert T.theme_colors("dark")["BG1"] == "#171d24"


def test_apply_theme_switches_palette_and_colors(qapp):
    app = qapp
    try:
        name = T.apply_theme(app, "light")
        assert name == "light" and T.CURRENT == "light"
        assert T.BG1 == "#ffffff"          # 模块常量已更新（新建控件用）
        assert "#ffffff" in app.styleSheet()
        assert app.palette().window().color().name() == "#ffffff"

        name = T.apply_theme(app, "dark")
        assert name == "dark" and T.BG1 == "#171d24"
        assert app.palette().window().color().name() == "#171d24"
    finally:
        T.apply_theme(app, "light")        # 还原，避免影响其它测试的截图


def test_apply_theme_rejects_unknown_mode(qapp):
    app = qapp
    assert T.apply_theme(app, "no-such-theme") == "light"
    T.apply_theme(app, "light")


@pytest.fixture()
def win(qtbot, tmp_path):
    from swsstudio.config import DEMO_DATA_DIR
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


def test_window_set_theme_persists_and_restyles(win):
    from swsstudio.ui import theme as TH

    assert TH.CURRENT == "light"
    win.set_theme("dark")
    assert win.cfg.theme == "dark"
    assert TH.CURRENT == "dark"
    # 重新加载配置应看到 dark（已落盘）
    assert AppConfig.load(str(win.cfg.config_path)).theme == "dark"
    # pyqtgraph 画布重新上色
    assert win.wave_panel.glw.backgroundBrush().color().name() == TH.BG1

    win.set_theme("light")
    assert TH.CURRENT == "light" and win.cfg.theme == "light"
    assert win.wave_panel.glw.backgroundBrush().color().name() == "#ffffff"
