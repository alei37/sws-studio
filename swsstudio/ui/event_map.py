"""当前事件位置图的 Qt 弹窗（只显示 GMT 生成的 PNG，不读数据）。"""
from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog,
                               QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QVBoxLayout, QWidget)

_MAP_DIALOGS: list = []


def _fmt(v, unit: str = "", nd: int = 1) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "—"
    return f"{f:.{nd}f}{unit}"


class EventMapDialog(QDialog):
    """区域图 + 局部放大图 + 事件/台站信息；可把两张 PNG 另存。"""

    def __init__(self, result, parent=None):
        super().__init__(parent)
        self._result = result
        info = result.info or {}
        t = info.get("time")
        time_txt = t.strftime("%Y-%m-%d %H:%M") if t is not None else "时间未知"
        self.setWindowTitle(f"事件位置 — {info.get('station', '')} {info.get('event', '')}")
        self.resize(1180, 820)

        lay = QVBoxLayout(self)
        title = QLabel(f"<b>{info.get('station', '')}</b> {info.get('event', '')} "
                       f"<span style='color:#888'>[{info.get('period', '')} · {info.get('lineage', '')}]</span>")
        title.setTextFormat(Qt.RichText)
        lay.addWidget(title)

        images = QHBoxLayout()
        self.regional_label = self._image_label(result.regional, "区域图")
        self.local_label = self._image_label(result.local, "局部放大")
        images.addWidget(self.regional_label, 1)
        images.addWidget(self.local_label, 1)
        lay.addLayout(images, 1)

        phi_txt = ""
        if info.get("phi_deg") is not None:
            phi_txt = (f"　快波方向 <b>φ = {info['phi_deg']:+.1f}°</b>"
                       f"（轴向，自正北）　δt = {_fmt((info.get('dt_s') or 0) * 1000, ' ms', 0)}")
        mag_txt = (f"　M {_fmt(info.get('mag'), '', 1)}"
                   if info.get("mag") is not None else "")
        info_txt = (
            f"事件时间：{time_txt}（{info.get('time_basis', '文件时基')}）{mag_txt}　"
            f"深度 {_fmt(info.get('evdp'), ' km', 1)}<br>"
            f"震中：{_fmt(info.get('evla'), '°N', 4)}，{_fmt(info.get('evlo'), '°E', 4)}<br>"
            f"台站 {info.get('station', '')}：{_fmt(info.get('stla'), '°N', 4)}，"
            f"{_fmt(info.get('stlo'), '°E', 4)}　"
            f"震中距 {_fmt(info.get('dist_km'), ' km', 1)}　"
            f"反方位角 {_fmt(info.get('baz_deg'), '°', 1)}{phi_txt}"
        )
        label = QLabel(info_txt)
        label.setTextFormat(Qt.RichText)
        label.setWordWrap(True)
        lay.addWidget(label)
        note = QLabel(
            "红星=事件　红色粗线=快波方向 φ（轴向，穿过事件）　红色虚线框=右侧局部放大范围　"
            "蓝色三角=当前台站　灰色三角=当前数据里的台站　"
            "深灰实线=活动断层（DYJF 大盈江 / TCF 腾冲 / NJF 怒江 / LRF 龙陵—瑞丽 / "
            "WDF 畹町—安定 / LCF 龙川江）　浅灰虚线=国界　淡蓝细线=河流　"
            "浅灰底纹=灰度晕渲地形　红虚线=事件—台站连线。地图由 GMT 6.7 生成。")
        note.setStyleSheet("color:#888; font-size:11px;")
        note.setWordWrap(True)
        lay.addWidget(note)

        buttons = QDialogButtonBox(QDialogButtonBox.Close, parent=self)
        buttons.button(QDialogButtonBox.Close).setText("关闭")
        buttons.rejected.connect(self.reject)
        save = QPushButton("保存两张图…", self)
        save.clicked.connect(self._save_images)
        buttons.addButton(save, QDialogButtonBox.ActionRole)
        lay.addWidget(buttons)
        _MAP_DIALOGS.append(self)
        self.destroyed.connect(lambda *_: _MAP_DIALOGS.remove(self)
                               if self in _MAP_DIALOGS else None)

    @staticmethod
    def _image_label(path: Path, title: str) -> QLabel:
        lab = QLabel(title)
        lab.setAlignment(Qt.AlignCenter)
        lab.setMinimumSize(480, 560)
        lab.setStyleSheet("background:#fafafa; border:1px solid #ddd;")
        pix = QPixmap(str(path))
        if not pix.isNull():
            lab.setPixmap(pix.scaled(540, 620, Qt.KeepAspectRatio,
                                     Qt.SmoothTransformation))
        else:
            lab.setText(f"（地图读取失败：{path}）")
        return lab

    def _save_images(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择保存地图的目录")
        if not folder:
            return
        out = Path(folder)
        info = self._result.info or {}
        base = f"{info.get('station', 'sta')}_{info.get('event', 'event')}"
        try:
            a = out / f"{base}_regional.png"
            b = out / f"{base}_local.png"
            shutil.copy2(self._result.regional, a)
            shutil.copy2(self._result.local, b)
            QMessageBox.information(self, "已保存", f"已保存：\n{a}\n{b}")
        except OSError as exc:
            QMessageBox.warning(self, "保存失败", str(exc))


def show_event_map_dialog(result, parent=None) -> EventMapDialog:
    dlg = EventMapDialog(result, parent)
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()
    return dlg


__all__ = ["EventMapDialog", "show_event_map_dialog"]
