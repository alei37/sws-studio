"""标注面板（标注模式）。

契约见 `docs/ANNOTATION_CONTRACT.md`：

- §1 三种标签口径（onset_fast_slow / energy_span / window_best）；
- §3 标注面板控件清单（标签类型、A/B 两点、margin、confidence、note、
  null 标记、保存/清除/撤销按钮、相对 S 拾取显示）。

本面板只维护"草稿"状态，不直接写库：

- 任何草稿改动先发 `willChange(tag)`（MainWindow 据此压撤销栈快照），
  再更新草稿并发 `draftChanged`（MainWindow 据此重画波形上的标注点）。
- 落库由 MainWindow 调 `current_annotation()` + `AnnotationStore.upsert()`。
"""
from __future__ import annotations

from typing import Any, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QGridLayout,
                               QHBoxLayout, QLabel, QLayout, QLineEdit,
                               QPushButton, QSizePolicy, QSpinBox, QVBoxLayout,
                               QWidget)

from .hint_label import HintLabel
from ...core.annotation import (CONFIDENCE_LEVELS, DECISION_LABELS, DECISION_OK,
                                DECISIONS, DEFAULT_CONFIDENCE, DEFAULT_MARGIN_S,
                                LABEL_ENERGY, LABEL_ONSET, LABEL_POINT_LABELS,
                                LABEL_TYPES, LABEL_TYPE_LABELS,
                                LABEL_WINDOW, QUALITY_LABELS, Annotation)

def _shrink(combo: QComboBox, chars: int = 12) -> None:
    """让下拉不被长文案撑宽（否则右栏最小宽度变大、分隔条往左拖会提前卡住）。"""
    combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(chars)
    combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)


# 各标签类型下 A/B 点的含义（提示文字）
_TYPE_HINTS = {
    LABEL_ONSET: "A = 快波起跳，B = 慢波起跳（派生窗 = A−margin … B+margin）",
    LABEL_ENERGY: "A = 直达 S 能量簇起，B = 簇止（派生窗 = A–B，不加 margin）",
    LABEL_WINDOW: "A = 窗起，B = 窗止（派生窗 = A–B；看不出分裂的记录用它）",
}


def _index_of(items: tuple[str, ...], value: str, default: int = 0) -> int:
    try:
        return items.index(value)
    except ValueError:
        return default


class AnnotatePanel(QWidget):
    """标注面板：两点标注 + 派生窗参数 + 元数据 + 保存/清除/撤销。"""

    #: 草稿变化（需要重画图形 / 刷新相对 S 显示）
    draftChanged = Signal()
    #: 改动之前发出，参数是来源 tag（MainWindow 存撤销快照）
    willChange = Signal(str)
    #: 点「保存标注」
    saveRequested = Signal()
    #: 点「清除标注」
    clearRequested = Signal()
    #: 点「撤销」
    undoRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._loading = False          # 载入/恢复时抑制改动信号
        self._saved = False            # 草稿是否已落库
        self._duration: float | None = None
        self._s_pick: float | None = None

        # 草稿
        self._label_type: str = LABEL_ONSET
        self._point_a: float | None = None
        self._point_b: float | None = None
        self._margin: float = DEFAULT_MARGIN_S
        self._margin_from_store = False    # 当前 margin 是从已存标注反推出来的？
        self._confidence: float = DEFAULT_CONFIDENCE   # 0–1 实数（训练侧直接可用）
        self._note: str = ""
        self._decision: str = DECISION_OK
        self._quality: str = ""
        self._split_conf: Optional[int] = None              # ok / null / unsure
        self._current: str = "A"       # 当前点：A（快波起跳）或 B（慢波起跳）

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(6)
        self.setMinimumWidth(0)
        lay.setSizeConstraint(QLayout.SetNoConstraint)

        # ---- 标签类型 + 当前点 ----
        row1 = QHBoxLayout()
        row1.addWidget(QLabel("标签类型"))
        self.type_combo = QComboBox()
        for t in LABEL_TYPES:
            self.type_combo.addItem(LABEL_TYPE_LABELS.get(t, t), t)
        self.type_combo.setCurrentIndex(_index_of(LABEL_TYPES, LABEL_ONSET))
        _shrink(self.type_combo)
        row1.addWidget(self.type_combo, 1)
        row1.addWidget(QLabel("当前点"))
        self.point_combo = QComboBox()
        self.point_combo.addItem("A", "A")
        self.point_combo.addItem("B", "B")
        _shrink(self.point_combo, 6)
        row1.addWidget(self.point_combo)
        lay.addLayout(row1)

        self.type_hint = HintLabel(_TYPE_HINTS.get(LABEL_ONSET, ""))
        self.type_hint.setObjectName("dim")
        lay.addWidget(self.type_hint)

        # ---- A / B 数值（各占一行：放在同一行时两套标签+spin 会把面板最小宽度顶到 ~390 px，
        #      导致右侧分隔条往左拖时卡住）----
        row2 = QGridLayout()
        self.label_a = QLabel("快波起跳 A (s)")
        self.spin_a = QDoubleSpinBox()
        self.spin_a.setDecimals(2)
        self.spin_a.setSingleStep(0.01)
        self.spin_a.setRange(0.0, 86400.0)
        self.spin_a.setValue(0.0)
        row2.addWidget(self.label_a, 0, 0)
        row2.addWidget(self.spin_a, 0, 1)
        self.label_b = QLabel("慢波起跳 B (s)")
        self.spin_b = QDoubleSpinBox()
        self.spin_b.setDecimals(2)
        self.spin_b.setSingleStep(0.01)
        self.spin_b.setRange(0.0, 86400.0)
        self.spin_b.setValue(0.0)
        row2.addWidget(self.label_b, 1, 0)
        row2.addWidget(self.spin_b, 1, 1)
        row2.setColumnStretch(1, 1)
        lay.addLayout(row2)

        self.rel_label = HintLabel("A = 未设置")
        self.rel_label.setObjectName("dim")
        lay.addWidget(self.rel_label)

        # ---- margin / confidence ----
        row3 = QHBoxLayout()
        row3.addWidget(QLabel("margin (s)"))
        self.margin_spin = QDoubleSpinBox()
        self.margin_spin.setDecimals(2)
        self.margin_spin.setSingleStep(0.01)
        self.margin_spin.setRange(0.0, 1.0)
        self.margin_spin.setValue(DEFAULT_MARGIN_S)
        row3.addWidget(self.margin_spin)
        row3.addWidget(QLabel("confidence"))
        self.conf_combo = QComboBox()
        for label, value in CONFIDENCE_LEVELS:
            self.conf_combo.addItem(f"{label}（{value:.1f}）", float(value))
        # 默认档位跟着 core 的 DEFAULT_CONFIDENCE 走（别硬编码索引 1）
        idx = self.conf_combo.findData(DEFAULT_CONFIDENCE)
        self.conf_combo.setCurrentIndex(idx if idx >= 0 else self._conf_index(DEFAULT_CONFIDENCE))
        row3.addWidget(self.conf_combo)
        lay.addLayout(row3)

        self.margin_hint = HintLabel("margin 仅 onset_fast_slow 参与派生窗计算")
        self.margin_hint.setObjectName("dim")
        lay.addWidget(self.margin_hint)

        # ---- note / null ----
        row4 = QGridLayout()
        row4.addWidget(QLabel("备注"), 0, 0)
        self.note_edit = QLineEdit()
        self.note_edit.setPlaceholderText("note（导出到 comment 列）")
        row4.addWidget(self.note_edit, 0, 1)
        lay.addLayout(row4)

        # ---- 记录级质量（第 4 条需求：能不能测出分裂）----
        rowq = QGridLayout()
        rowq.addWidget(QLabel("记录级质量"), 0, 0)
        self.quality_combo = QComboBox()
        self.quality_combo.addItem("未判", "")
        for value, desc in QUALITY_LABELS:
            short = desc.split("：")[0].split(" ", 1)[-1] if "：" in desc else desc
            self.quality_combo.addItem(f"{value}（{short}）", value)
            self.quality_combo.setItemData(
                self.quality_combo.count() - 1, desc, Qt.ToolTipRole)
        _shrink(self.quality_combo)
        rowq.addWidget(self.quality_combo, 0, 1)
        rowq.addWidget(QLabel("分裂置信度"), 1, 0)
        self.split_conf_spin = QSpinBox()
        self.split_conf_spin.setRange(0, 5)
        self.split_conf_spin.setSpecialValueText("未填")
        self.split_conf_spin.setToolTip("1–5 整数档，0 = 未填（可空）")
        rowq.addWidget(self.split_conf_spin, 1, 1)
        rowq.setColumnStretch(1, 1)
        lay.addLayout(rowq)

        self.quality_hint = HintLabel(
            "good=两道能看清快/慢波分离；weak=勉强/慢波在噪声里；"
            "null=只有一组到时（看波形，不是 MFAST 的 N）；unusable=削顶/缺分量/S 不在窗内/事件错")
        self.quality_hint.setObjectName("dim")
        lay.addWidget(self.quality_hint)

        row4b = QHBoxLayout()
        row4b.addWidget(QLabel("判定"))
        self.decision_combo = QComboBox()
        for value, label in DECISIONS:
            self.decision_combo.addItem(label, value)
        _shrink(self.decision_combo)
        row4b.addWidget(self.decision_combo, 1)
        lay.addLayout(row4b)

        # ---- 按钮 ----
        row5 = QHBoxLayout()
        self.save_btn = QPushButton("保存标注")
        self.save_btn.setObjectName("primary")
        self.clear_btn = QPushButton("清除标注")
        self.undo_btn = QPushButton("撤销")
        row5.addWidget(self.save_btn)
        row5.addWidget(self.clear_btn)
        row5.addWidget(self.undo_btn)
        lay.addLayout(row5)

        self.status_label = HintLabel("未标注")
        self.status_label.setObjectName("dim")
        lay.addWidget(self.status_label)

        lay.addStretch(1)

        # ---- 信号 ----
        self.type_combo.currentIndexChanged.connect(self._on_type_changed)
        self.point_combo.currentIndexChanged.connect(self._on_current_point_changed)
        self.spin_a.valueChanged.connect(self._on_spin_a)
        self.spin_b.valueChanged.connect(self._on_spin_b)
        self.margin_spin.valueChanged.connect(self._on_margin)
        self.conf_combo.currentIndexChanged.connect(self._on_conf)
        # textChanged（不是 textEdited）：程序化 setText 也要同步到草稿；
        # 撤销栈靠 willChange("note") 的同类合并（同 tag 保留最早快照）避免逐字刷屏
        self.note_edit.textChanged.connect(self._on_note)
        self.decision_combo.currentIndexChanged.connect(self._on_decision)
        self.quality_combo.currentIndexChanged.connect(self._on_quality)
        self.split_conf_spin.valueChanged.connect(self._on_split_conf)
        self.save_btn.clicked.connect(self.saveRequested.emit)
        self.clear_btn.clicked.connect(self.clearRequested.emit)
        self.undo_btn.clicked.connect(self.undoRequested.emit)

        self._update_type_hint()
        self._update_rel_label()
        self._update_status()

    def minimumSizeHint(self):  # noqa: N802 - Qt 命名
        # 允许面板被压窄（分隔条往左拖不被卡住）；太窄时控件会挤，但可再拖宽
        from PySide6.QtCore import QSize
        return QSize(220, super().minimumSizeHint().height())

    # ------------------------------------------------------------------
    # 外部接口
    # ------------------------------------------------------------------
    def set_context(self, duration: float | None = None,
                    s_pick: float | None = None) -> None:
        """设置当前记录的上下文（时长用于限制 spin 范围，S 拾取用于相对显示）。"""
        self._duration = None if duration is None else float(duration)
        self._s_pick = None if s_pick is None else float(s_pick)
        hi = self._duration if (self._duration and self._duration > 0) else 86400.0
        for spin in (self.spin_a, self.spin_b):
            spin.setRange(0.0, float(hi))
        self._update_rel_label()
        self._update_status()

    def load_annotation(self, ann: Annotation | None) -> None:
        """载入已有标注（None = 清空草稿）。不产生撤销记录。"""
        self._loading = True
        try:
            if ann is None:
                self._label_type = LABEL_ONSET
                self._point_a = None
                self._point_b = None
                self._confidence = DEFAULT_CONFIDENCE
                self._note = ""
                self._decision = DECISION_OK
                self._quality = ""
                self._split_conf = None
                self._margin = DEFAULT_MARGIN_S
                self._margin_from_store = False
            else:
                self._label_type = ann.label_type or LABEL_ONSET
                self._point_a = ann.t_fast
                self._point_b = ann.t_slow
                self._confidence = (DEFAULT_CONFIDENCE if ann.confidence is None
                                    else float(ann.confidence))
                self._note = ann.note or ""
                self._decision = ann.decision or DECISION_OK
                self._quality = ann.quality_label or ""
                self._split_conf = ann.split_confidence
                # core 库里没有 margin 字段 ⇒ 从已存窗反推（onset: win_start = t_fast − margin）
                self._margin, self._margin_from_store = self._margin_from_annotation(ann)
            self._sync_widgets()
        finally:
            self._loading = False
        self._saved = ann is not None
        self._update_type_hint()
        self._update_rel_label()
        self._update_status()
        self.draftChanged.emit()

    def _margin_from_annotation(self, ann: Annotation | None) -> tuple[float, bool]:
        """从已存标注反推 margin（core schema 不带 margin 字段）。

        onset 类型：``win_start = t_fast − margin`` ⇒ ``margin = t_fast − win_start``；
        其它类型 margin 不参与派生窗 ⇒ 用默认值。返回 (margin, 是否反推得来)。
        """
        default = float(DEFAULT_MARGIN_S)
        if ann is None:
            return default, False
        if ann.label_type != LABEL_ONSET:
            return default, False
        if ann.win_start is None or ann.t_fast is None:
            return default, False
        try:
            margin = float(ann.t_fast) - float(ann.win_start)
        except (TypeError, ValueError):
            return default, False
        if margin < 0:
            return default, False
        hi = float(self.margin_spin.maximum())
        return min(round(margin, 2), hi), True

    def current_annotation(self, record_id: str, annotator: str = "ljl") -> Annotation:
        """把草稿打包成 core 层的 Annotation（不落库）。"""
        ann = Annotation(
            record_id=record_id,
            label_type=self._label_type,
            t_fast=self._point_a,
            t_slow=self._point_b,
            decision=self._decision,
            confidence=float(self._confidence),
            quality_label=self._quality,
            split_confidence=self._split_conf,
            note=self._note,
            annotator=annotator,
        )
        return ann.fill_window(self._margin)

    def snapshot(self) -> dict[str, Any]:
        """草稿快照（撤销栈用）。"""
        return {
            "label_type": self._label_type,
            "point_a": self._point_a,
            "point_b": self._point_b,
            "margin": self._margin,
            "margin_from_store": self._margin_from_store,
            "confidence": self._confidence,
            "note": self._note,
            "decision": self._decision,
            "quality": self._quality,
            "split_conf": self._split_conf,
            "current": self._current,
        }

    def restore(self, snap: dict[str, Any]) -> None:
        """从快照恢复草稿（撤销用）。"""
        self._loading = True
        try:
            self._label_type = snap.get("label_type", LABEL_ONSET)
            self._point_a = snap.get("point_a")
            self._point_b = snap.get("point_b")
            self._margin = float(snap.get("margin", DEFAULT_MARGIN_S))
            self._margin_from_store = bool(snap.get("margin_from_store", False))
            self._confidence = float(snap.get("confidence", DEFAULT_CONFIDENCE))
            self._note = snap.get("note", "")
            self._decision = snap.get("decision", DECISION_OK)
            self._quality = snap.get("quality", "")
            self._split_conf = snap.get("split_conf")
            self._current = snap.get("current", "A")
            self._sync_widgets()
        finally:
            self._loading = False
        self._update_type_hint()
        self._update_rel_label()
        self._update_status()
        self.draftChanged.emit()

    # ------------------------------------------------------------------
    def label_type(self) -> str:
        return self._label_type

    def current_point(self) -> str:
        return self._current

    def set_current_point(self, which: str) -> None:
        which = "A" if str(which).upper().startswith("A") else "B"
        if which == self._current:
            return
        self._current = which
        self._loading = True
        try:
            self.point_combo.setCurrentIndex(0 if which == "A" else 1)
        finally:
            self._loading = False

    def point(self, which: str) -> float | None:
        which = "A" if str(which).upper().startswith("A") else "B"
        return self._point_a if which == "A" else self._point_b

    def set_point(self, which: str, value: float) -> None:
        """把 A/B 点设到 value（秒，相对记录起点）。"""
        which = "A" if str(which).upper().startswith("A") else "B"
        self.willChange.emit("click")
        self._loading = True
        try:
            if which == "A":
                self.spin_a.setValue(float(value))
                self._point_a = float(self.spin_a.value())
            else:
                self.spin_b.setValue(float(value))
                self._point_b = float(self.spin_b.value())
        finally:
            self._loading = False
        self._current = which
        self._saved = False
        self._update_rel_label()
        self._update_status()
        self.draftChanged.emit()

    def nudge(self, which: str, delta: float) -> None:
        """微调当前点 ±delta 秒。"""
        which = "A" if str(which).upper().startswith("A") else "B"
        base = self.point(which)
        if base is None:
            base = float(self.spin_a.value() if which == "A" else self.spin_b.value())
        self.willChange.emit("nudge")
        self._loading = True
        try:
            if which == "A":
                self.spin_a.setValue(float(base) + float(delta))
                self._point_a = float(self.spin_a.value())
            else:
                self.spin_b.setValue(float(base) + float(delta))
                self._point_b = float(self.spin_b.value())
        finally:
            self._loading = False
        self._current = which
        self._saved = False
        self._update_rel_label()
        self._update_status()
        self.draftChanged.emit()

    def margin_s(self) -> float:
        return float(self._margin)

    def derived_window(self) -> tuple[float | None, float | None]:
        """按标签类型算派生窗（与 core 层 Annotation.derived_window 同口径）。"""
        ann = self.current_annotation("")
        try:
            return ann.derived_window(self._margin)
        except Exception:  # noqa: BLE001
            return (None, None)

    def mark_saved(self, saved: bool = True) -> None:
        self._saved = bool(saved)
        self._update_status()

    def is_saved(self) -> bool:
        return self._saved

    def toggle_point(self) -> str:
        """在 A（快波起跳）与 B（慢波起跳）之间切换当前待标点；返回切换后的点。"""
        self.set_current_point("B" if self._current == "A" else "A")
        return self._current

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    @staticmethod
    def _conf_index(value: float) -> int:
        try:
            v = float(value)
        except (TypeError, ValueError):
            return 1
        best, best_d = 1, 9.9
        for i, (_label, candidate) in enumerate(CONFIDENCE_LEVELS):
            d = abs(candidate - v)
            if d < best_d:
                best, best_d = i, d
        return best

    @staticmethod
    def _decision_index(value: str) -> int:
        for i, (key, _label) in enumerate(DECISIONS):
            if key == value:
                return i
        return 0

    def _sync_widgets(self) -> None:
        self.type_combo.setCurrentIndex(_index_of(LABEL_TYPES, self._label_type))
        la, lb = LABEL_POINT_LABELS.get(self._label_type, ("A (s)", "B (s)"))
        self.label_a.setText(f"{la} (s)")
        self.label_b.setText(f"{lb} (s)")
        self.point_combo.setCurrentIndex(0 if self._current == "A" else 1)
        self.spin_a.setValue(float(self._point_a) if self._point_a is not None else 0.0)
        self.spin_b.setValue(float(self._point_b) if self._point_b is not None else 0.0)
        self.margin_spin.setValue(float(self._margin))
        self.conf_combo.setCurrentIndex(self._conf_index(self._confidence))
        self.note_edit.setText(self._note)
        self.decision_combo.setCurrentIndex(self._decision_index(self._decision))
        qi = self.quality_combo.findData(self._quality or "")
        self.quality_combo.setCurrentIndex(qi if qi >= 0 else 0)
        self.split_conf_spin.setValue(int(self._split_conf or 0))

    def _on_type_changed(self, idx: int) -> None:
        if self._loading:
            return
        self.willChange.emit("type")
        self._label_type = self.type_combo.itemData(idx) or LABEL_ONSET
        la, lb = LABEL_POINT_LABELS.get(self._label_type, ("A", "B"))
        self.label_a.setText(f"{la} (s)")
        self.label_b.setText(f"{lb} (s)")
        # margin 只对 onset_fast_slow 有意义
        self.margin_spin.setEnabled(self._label_type == LABEL_ONSET)
        self._update_type_hint()
        self._update_status()
        self.draftChanged.emit()

    def _on_current_point_changed(self, idx: int) -> None:
        if self._loading:
            return
        self._current = self.point_combo.itemData(idx) or "A"

    def _on_spin_a(self, value: float) -> None:
        if self._loading:
            return
        self.willChange.emit("spin_a")
        self._point_a = float(value)
        self._saved = False
        self._update_rel_label()
        self._update_status()
        self.draftChanged.emit()

    def _on_spin_b(self, value: float) -> None:
        if self._loading:
            return
        self.willChange.emit("spin_b")
        self._point_b = float(value)
        self._saved = False
        self._update_rel_label()
        self._update_status()
        self.draftChanged.emit()

    def _on_margin(self, value: float) -> None:
        if self._loading:
            return
        self.willChange.emit("margin")
        self._margin = float(value)
        self._margin_from_store = False   # 用户改了 ⇒ 不再是「反推值」
        self._update_margin_hint()
        self._update_status()
        self.draftChanged.emit()

    def _on_conf(self, idx: int) -> None:
        if self._loading:
            return
        self.willChange.emit("conf")
        self._confidence = float(self.conf_combo.itemData(idx) or DEFAULT_CONFIDENCE)
        self._saved = False
        self._update_status()
        self.draftChanged.emit()

    def _on_note(self, text: str) -> None:
        if self._loading:
            return
        self.willChange.emit("note")
        self._note = text
        self._saved = False
        self._update_status()
        self.draftChanged.emit()

    def _on_decision(self, idx: int) -> None:
        if self._loading:
            return
        self.willChange.emit("decision")
        self._decision = self.decision_combo.itemData(idx) or DECISION_OK
        self._saved = False
        self._update_status()
        self.draftChanged.emit()

    def _on_quality(self, idx: int) -> None:
        if self._loading:
            return
        self.willChange.emit("quality")
        self._quality = self.quality_combo.itemData(idx) or ""
        self._saved = False
        self._update_status()
        self.draftChanged.emit()

    def _on_split_conf(self, value: int) -> None:
        if self._loading:
            return
        self.willChange.emit("split_conf")
        self._split_conf = int(value) if value > 0 else None
        self._saved = False
        self._update_status()
        self.draftChanged.emit()

    def _update_type_hint(self) -> None:
        self.type_hint.setText(_TYPE_HINTS.get(self._label_type, ""))
        la, lb = LABEL_POINT_LABELS.get(self._label_type, ("A (s)", "B (s)"))
        self.label_a.setText(f"{la} (s)")
        self.label_b.setText(f"{lb} (s)")
        # margin 只在 onset_fast_slow 参与派生窗计算
        self.margin_spin.setEnabled(self._label_type == LABEL_ONSET)
        self._update_margin_hint()

    def _update_margin_hint(self) -> None:
        """margin 说明；如果是从已存标注反推出来的，标出来。"""
        text = "margin 仅 onset_fast_slow 参与派生窗计算"
        if self._margin_from_store:
            text += f"；本条标注的 margin = {self._margin:.2f} s（由已存窗反推）"
        self.margin_hint.setText(text)

    def _update_rel_label(self) -> None:
        parts = []
        for tag, val in (("A", self._point_a), ("B", self._point_b)):
            if val is None:
                parts.append(f"{tag} = 未设置")
            elif self._s_pick is None:
                parts.append(f"{tag} = {val:.2f} s（相对记录起点）")
            else:
                d = val - self._s_pick
                sign = "+" if d >= 0 else "-"
                parts.append(f"{tag} = t_pick {sign} {abs(d):.2f} s")
        self.rel_label.setText("　".join(parts))

    def _update_status(self) -> None:
        if self._point_a is None and self._point_b is None:
            self.status_label.setText("未标注")
            return
        d0, d1 = self.derived_window()
        flag = "已保存" if self._saved else "未保存"
        if self._decision != DECISION_OK:
            flag += f" · {DECISION_LABELS.get(self._decision, self._decision)}"
        if d0 is None or d1 is None:
            self.status_label.setText(f"已设点（派生窗不完整）· {flag}")
        else:
            self.status_label.setText(
                f"派生窗 {d0:.2f}–{d1:.2f} s（长 {d1 - d0:.2f} s）· {flag}")
