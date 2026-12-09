"""当前事件位置图的 Qt 弹窗（只显示 GMT 生成的 PNG，不读数据）。

P1-6：先弹出占位窗（“地图渲染中…”），后台线程出图后 ``set_result`` 填充，
主线程不再被 GMT 子进程阻塞。
"""
from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog,
                               QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QVBoxLayout)

_MAP_DIALOGS: list = []

_NOTE = (
    "红星=事件　红色粗线=快波方向 φ（轴向，穿过事件）　红色虚线框=右侧局部放大范围　"
    "蓝色三角=当前台站　灰色三角=当前数据里的台站　"
    "深灰实线=活动断层（DYJF 大盈江 / TCF 腾冲 / NJF 怒江 / LRF 龙陵—瑞丽 / "
    "WDF 畹町—安定 / LCF 龙川江）　浅灰虚线=国界　淡蓝细线=河流　"
    "浅灰底纹=灰度晕渲地形　红虚线=事件—台站连线。地图由 GMT 6.7 生成。"
)


def _fmt(v, unit: str = "", nd: int = 1) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "—"
    return f"{f:.{nd}f}{unit}"


def _info_html(info: dict) -> str:
    t = info.get("time")
    time_txt = t.strftime("%Y-%m-%d %H:%M") if t is not None else "时间未知"
    phi_txt = ""
    if info.get("phi_deg") is not None:
        phi_txt = (f"　快波方向 <b>φ = {info['phi_deg']:+.1f}°</b>"
                   f"（轴向，自正北）　δt = {_fmt((info.get('dt_s') or 0) * 1000, ' ms', 0)}")
    mag_txt = (f"　M {_fmt(info.get('mag'), '', 1)}"
               if info.get("mag") is not None else "")
    return (
        f"事件时间：{time_txt}（{info.get('time_basis', '文件时基')}）{mag_txt}　"
        f"深度 {_fmt(info.get('evdp'), ' km', 1)}<br>"
        f"震中：{_fmt(info.get('evla'), '°N', 4)}，{_fmt(info.get('evlo'), '°E', 4)}<br>"
        f"台站 {info.get('station', '')}：{_fmt(info.get('stla'), '°N', 4)}，"
        f"{_fmt(info.get('stlo'), '°E', 4)}　"
        f"震中距 {_fmt(info.get('dist_km'), ' km', 1)}　"
        f"反方位角 {_fmt(info.get('baz_deg'), '°', 1)}{phi_txt}"
    )


class EventMapDialog(QDialog):
    """区域图 + 局部放大图 + 事件/台站信息；可把两张 PNG 另存。

    ``result=None`` 时是占位窗（渲染中）；拿到 :class:`MapResult` 后调用
    :meth:`set_result` 填充，渲染失败调用 :meth:`set_error`。
    """

    def __init__(self, result=None, parent=None):
        super().__init__(parent)
        self._result = None
        self.resize(1180, 820)
        self.setWindowTitle("事件位置 — 渲染中…")

        lay = QVBoxLayout(self)
        self.title_label = QLabel("<b>地图渲染中…</b>")
        self.title_label.setTextFormat(Qt.RichText)
        lay.addWidget(self.title_label)

        images = QHBoxLayout()
        self.regional_label = self._image_label(None, "区域图")
        self.local_label = self._image_label(None, "局部放大")
        images.addWidget(self.regional_label, 1)
        images.addWidget(self.local_label, 1)
        lay.addLayout(images, 1)

        self.info_label = QLabel("正在后台生成 GMT 地图…")
        self.info_label.setTextFormat(Qt.RichText)
        self.info_label.setWordWrap(True)
        lay.addWidget(self.info_label)
        note = QLabel(_NOTE)
        note.setStyleSheet("color:#888; font-size:11px;")
        note.setWordWrap(True)
        lay.addWidget(note)

        buttons = QDialogButtonBox(QDialogButtonBox.Close, parent=self)
        buttons.button(QDialogButtonBox.Close).setText("关闭")
        buttons.rejected.connect(self.reject)
        self.save_btn = QPushButton("保存两张图…", self)
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(self._save_images)
        buttons.addButton(self.save_btn, QDialogButtonBox.ActionRole)
        lay.addWidget(buttons)
        _MAP_DIALOGS.append(self)
        self.destroyed.connect(lambda *_: _MAP_DIALOGS.remove(self)
                               if self in _MAP_DIALOGS else None)
        if result is not None:
            self.set_result(result)

    # ------------------------------------------------------------------
    def set_result(self, result) -> None:
        """填充渲染完成的结果（主线程调用）。"""
        self._result = result
        info = result.info or {}
        self.setWindowTitle(f"事件位置 — {info.get('station', '')} {info.get('event', '')}")
        self.title_label.setText(
            f"<b>{info.get('station', '')}</b> {info.get('event', '')} "
            f"<span style='color:#888'>[{info.get('period', '')} · {info.get('lineage', '')}]</span>")
        self._set_pixmap(self.regional_label, result.regional, "区域图")
        self._set_pixmap(self.local_label, result.local, "局部放大")
        self.info_label.setText(_info_html(info))
        self.save_btn.setEnabled(True)

    def set_error(self, message: str) -> None:
        self.setWindowTitle("事件位置 — 生成失败")
        self.title_label.setText("<b>地图生成失败</b>")
        self.info_label.setText(f"<span style='color:#b03a2e'>{message}</span>")
        self.save_btn.setEnabled(False)

    # ------------------------------------------------------------------
    @staticmethod
    def _image_label(path: Path | None, title: str) -> QLabel:
        lab = QLabel(f"{title}（渲染中…）" if path is None else title)
        lab.setAlignment(Qt.AlignCenter)
        lab.setMinimumSize(480, 560)
        lab.setStyleSheet("background:#fafafa; border:1px solid #ddd;")
        if path is not None:
            EventMapDialog._set_pixmap(lab, path, title)
        return lab

    @staticmethod
    def _set_pixmap(lab: QLabel, path: Path, title: str) -> None:
        pix = QPixmap(str(path))
        if pix.isNull():
            lab.setText(f"（地图读取失败：{path}）")
            return
        lab.setPixmap(pix.scaled(540, 620, Qt.KeepAspectRatio,
                                 Qt.SmoothTransformation))

    def _save_images(self) -> None:
        if self._result is None:
            return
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


def show_pending_map_dialog(parent=None) -> EventMapDialog:
    """先弹占位窗，渲染完成后调用 ``set_result``。"""
    dlg = EventMapDialog(None, parent)
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()
    return dlg


__all__ = ["EventMapDialog", "show_event_map_dialog", "show_pending_map_dialog"]
