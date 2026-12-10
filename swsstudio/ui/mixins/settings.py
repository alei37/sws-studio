"""设置与主题：配置读写、主题切换与界面重绘。"""
from __future__ import annotations

from . import (LOG)
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QMessageBox,
)
from pathlib import Path
from .. import theme as T


class SettingsMixin:
    """MainWindow 的配置与主题相关行为。"""

    def _collect_settings(self) -> None:
        """把界面上**要记住**的设置收集进 cfg（不碰路径类设置）。"""
        band = self.band_combo.currentData()
        if band:
            self.cfg.default_band = (float(band[0]), float(band[1]))
        self.cfg.tlag_max = float(self.tlag_spin.value())
        chk = getattr(self, "hide_snr2_check", None)
        if chk is not None:
            self.cfg.hide_snr_below2 = bool(chk.isChecked())
        act = getattr(self, "act_hide_nograde", None)
        if act is not None:
            self.cfg.hide_nograde = bool(act.isChecked())
        kind = self.dataset_combo.currentData()
        if kind in ("demo", "config"):
            self.cfg.last_dataset = kind
        # 工作现场：分栏宽度 + 当前记录（下次启动恢复）
        sp = getattr(self, "main_splitter", None)
        if sp is not None:
            sizes = [int(x) for x in sp.sizes()]
            if len(sizes) == 2 and all(x > 0 for x in sizes):
                self.cfg.splitter_sizes = sizes
        if getattr(self, "current", None) is not None:
            self.cfg.last_record_id = self.current.id
        table = getattr(self, "table", None)
        if table is not None:
            hdr = table.horizontalHeader()
            self.cfg.sort_column = int(hdr.sortIndicatorSection())
            self.cfg.sort_ascending = (
                hdr.sortIndicatorOrder() == Qt.SortOrder.AscendingOrder)

    def _save_config(self, silent: bool = True) -> Path | None:
        """写 ~/.config/swsstudio/config.json（坏文件不会阻塞启动）。"""
        try:
            self._collect_settings()
            path = self.cfg.save()
        except RuntimeError:
            # 窗口/控件已析构（延迟保存的 timer 晚到）⇒ 静默放弃，别打错误日志
            return None
        except Exception as exc:  # noqa: BLE001
            LOG.exception("保存配置失败")
            if not silent:
                QMessageBox.warning(self, "保存失败", str(exc))
            return None
        if not silent:
            self.status_left.setText(f"已保存配置 → {path}")
        return path

    def _schedule_config_save(self, delay_ms: int = 1500) -> None:
        """改设置后延迟保存（连续拖动不会写很多次，重复调用只保留最后一次）。"""
        timer = getattr(self, "_cfg_save_timer", None)
        if timer is None:
            from PySide6.QtCore import Qt, QTimer
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda: self._save_config(silent=True))
            self._cfg_save_timer = timer
        timer.start(max(0, int(delay_ms)))

    def set_theme(self, mode: str) -> None:
        """切换主题：写配置 + 立即应用到所有控件与 pyqtgraph 画布。"""
        mode = T.apply_theme(QApplication.instance(), mode)
        self.cfg.theme = mode
        self._save_config(silent=True)
        for m, act in getattr(self, "_theme_actions", {}).items():
            act.setChecked(m == mode)
        self.restyle_theme()
        self.status_left.setText(f"主题已切换：{'浅色' if mode == 'light' else '深色'}")

    def restyle_theme(self) -> None:
        """QSS 管不到的 pyqtgraph 部分重新上色（切主题后调用）。"""
        for panel in (getattr(self, "wave_panel", None), getattr(self, "result_panel", None)):
            fn = getattr(panel, "restyle", None)
            if fn is not None:
                fn()
