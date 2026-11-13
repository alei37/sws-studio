"""主窗口：记录浏览 + 波形/质点运动 + 测量 + 人工判定。

界面结构
--------
┌──────────────────────────────────────────────────────────────────┐
│ 工具栏：数据集 │ 内核 │ 频带 │ tlag │ 窗(起/止) │ 测量 │ 判定/备注 │
├──────────────┬───────────────────────────────────────────────────┤
│ 记录表        │ 三分量波形（联动、可拖窗）                          │
│ 过滤 + 统计   ├───────────────────────────────────────────────────┤
│              │ 结果页签：质点运动 / 快慢波 / λ² 面 / 测量列表         │
└──────────────┴───────────────────────────────────────────────────┘

所有"慢动作"（扫描、测量）都在后台线程；UI 线程只做显示。
"""
from __future__ import annotations

import csv
import json
import logging
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..config import (
    APP_NAME,
    APP_VERSION,
    BAND_PRESETS,
    DEMO_DATA_DIR,
    AppConfig,
)
from ..core.annotation import (DECISION_CLEARED, AnnotationStore, canonical_record_id,
                              infer_lineage_dir, infer_period, write_table)
from ..core.catalog import best_grade, best_row, load_nograde_tsv
from ..core.catalog import scan_workspace
from ..core.engines import all_engines, discover_external, get_engine
from ..core.engines.base import MeasureRequest
from ..core.models import (
    DECISION_FAIL, DECISION_FLAG, DECISION_LABELS, DECISION_PASS, DECISION_PENDING,
    Record, Waveform, mfast_row_rank,
)
from ..core.preprocess import preprocess_components
from ..core.queue import (REVIEW_BAD, REVIEW_OK, REVIEW_UNSURE, export_queue,
                           lineage_rank, load_queue, resolve_to_records)
from ..core.review_store import ReviewStore
from ..core.history import build_measurements as build_history, find_rows as find_history_rows
from ..core.history import summarize as summarize_history
from ..core.sacio import guess_s_pick, load_record, read_header_fast
from . import theme as T
from .widgets.annotate_panel import AnnotatePanel
from .widgets.result_panel import ResultPanel
from .widgets.hint_label import ElideLabel
from .widgets.waveform_panel import WaveformPanel
from .workers import MeasureThread, ScanThread

LOG = logging.getLogger(__name__)

MODE_MEASURE = "measure"
MODE_ANNOTATE = "annotate"

# 修饰键位掩码（PySide6 6.9 的 Qt 枚举不是 IntEnum ⇒ 取 .value 当整数用）
SHIFT_MOD = int(Qt.KeyboardModifier.ShiftModifier.value)
CTRL_MOD = int(Qt.KeyboardModifier.ControlModifier.value)

# 连续同类改动在撤销栈里合并成一步（spin/note/conf/type/margin/null/nudge）
_ANNO_COALESCE_TAGS = frozenset({"type", "spin_a", "spin_b", "margin",
                                  "conf", "note", "null", "nudge"})


class _KeyFilter(QObject):
    """app 级事件过滤器：把**全部快捷键 + 方向键**交给 MainWindow 处理。

    为什么不用 QShortcut：装 "Left" 快捷键时，Ctrl+Left / Shift+Left **也会**
    触发它（QShortcut 分不清修饰键），没法做"标注模式微调 / 测量模式切记录"；
    而且 QShortcut 会抢走文本框的按键。app 级过滤器能拿到 `event.modifiers()`。
    """

    def __init__(self, app):
        super().__init__(app)
        self._win_ref = None

    def set_window(self, win) -> None:
        import weakref
        self._win_ref = weakref.ref(win) if win is not None else None

    def eventFilter(self, obj, event):  # noqa: N802
        ref = self._win_ref
        win = ref() if ref is not None else None
        if win is None:
            return False
        try:
            return bool(win._handle_key_event(obj, event))
        except Exception:  # noqa: BLE001
            LOG.exception("按键处理失败")
            return False


_KEY_FILTER: _KeyFilter | None = None
_KEY_FILTER_APP = None



def _compact(combo, chars: int = 10, min_w: int = 100) -> None:
    """下拉框不再按最长条目撑最小宽度（否则一行控件把窗口最小宽度顶到 1200+ px）。"""
    combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(chars)
    combo.setMinimumWidth(min_w)


class MainWindow(QMainWindow):
    def __init__(self, config: AppConfig | None = None, parent=None, dataset: str | None = None):
        super().__init__(parent)
        self.cfg = config or AppConfig.load()
        self.cfg.ensure_dirs()
        discover_external()
        self.store = ReviewStore(self.cfg.db_path)
        # 无评级成因表（snr_gate / grader_crash / pre_reject）——给「—」加 tooltip
        self._nograde = load_nograde_tsv(getattr(self.cfg, "mfast_nograde_tsv", ""))
        self.records: list[Record] = []
        self.rec_by_id: dict[str, Record] = {}
        self.reviews = self.store.get_reviews()
        self.demo_truth: dict[str, dict] = self._load_demo_truth()
        self.current: Record | None = None
        self.current_wf = None
        self.current_s_pick: float | None = None
        # ---- 标注模式 ----
        self.anno_store = AnnotationStore(self.cfg.db_path)
        self._anno_undo: dict[str, list[dict]] = {}     # record_id → 撤销栈
        self._anno_ids: set[str] = set(self.anno_store.latest_by_record())
        self._mode = MODE_MEASURE
        self._last_key_event = None                     # 同一按键事件的传播副本护栏
        self._measure_thread: MeasureThread | None = None
        self._auto_pending = False                    # 上一次测量期间还有待测请求（换记录/改窗）
        self._history_record_id: str | None = None   # 当前显示的是历史 .res 结果
        self._scan_thread: ScanThread | None = None
        self._pending_scans: list[tuple[list[str], str | None, str]] = []
        self._row_ids: list[str] = []                 # 与表格行平行
        self._row_index: dict[str, int] = {}          # record_id → 行号（O(1) 定位）
        self._latest_by_record: dict[str, list] = {}
        self.queue_items: list = []          # 核验队列（外部 TSV）
        self.queue_path: str = ""
        self._queue_ids: set[str] = set()
        self._queue_priority_ids: set[str] = set()
        self._queue_only = False

        self.setWindowTitle(f"{APP_NAME} {APP_VERSION} — 剪切波分裂人眼筛查")
        self.resize(1500, 940)
        self._build_ui()
        self._build_menus()
        self._install_shortcuts()
        self._install_key_filter()
        self._refresh_engines()
        self._auto_timer = QTimer(self)
        self._auto_timer.setSingleShot(True)
        self._auto_timer.timeout.connect(self._auto_measure)
        # 数据源：CLI --dataset / 测试传入；None = 用上次用的（配置里记着）
        if dataset is None:
            dataset = getattr(self.cfg, "last_dataset", "demo") or "demo"
        if dataset not in ("demo", "config"):
            dataset = "demo"
        idx = self.dataset_combo.findData(dataset)
        if idx >= 0 and idx != self.dataset_combo.currentIndex():
            self.dataset_combo.setCurrentIndex(idx)   # 触发 _on_dataset_changed → 扫描
        else:
            self.load_dataset(dataset)
        self._refresh_stats()

    # ==================================================================
    # 构建界面
    # ==================================================================
    def _build_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(8, 6, 8, 6)
        root.setSpacing(6)

        # ---------------- 工具栏（第一行：数据与内核）
        bar1 = QHBoxLayout()
        bar1.setSpacing(4)
        self.dataset_combo = QComboBox()
        _compact(self.dataset_combo, chars=12, min_w=150)
        self.dataset_combo.addItem("demo 合成数据（带真值）", "demo")
        self.dataset_combo.addItem("真实数据目录（config）", "config")
        self.dataset_combo.addItem("选择目录…", "browse")
        self.dataset_combo.currentIndexChanged.connect(self._on_dataset_changed)
        bar1.addWidget(QLabel("数据"))
        bar1.addWidget(self.dataset_combo)

        self.reload_btn = QPushButton("重新扫描")
        self.reload_btn.clicked.connect(self.reload_dataset)
        bar1.addWidget(self.reload_btn)

        bar1.addSpacing(10)
        bar1.addWidget(QLabel("内核"))
        self.engine_combo = QComboBox()
        _compact(self.engine_combo, chars=12, min_w=150)
        bar1.addWidget(self.engine_combo)

        bar1.addWidget(QLabel("频带"))
        self.band_combo = QComboBox()
        for label, band in BAND_PRESETS:
            self.band_combo.addItem(label, band)
        _compact(self.band_combo, chars=10, min_w=120)
        idx = next((i for i, (_, band) in enumerate(BAND_PRESETS)
                    if tuple(band) == tuple(self.cfg.default_band)), 0)
        self.band_combo.setCurrentIndex(idx)
        self.band_combo.currentIndexChanged.connect(self._on_band_changed)
        bar1.addWidget(self.band_combo)

        bar1.addWidget(QLabel("tlag max"))
        self.tlag_spin = QDoubleSpinBox()
        self.tlag_spin.setRange(0.02, 1.0)
        self.tlag_spin.setSingleStep(0.05)
        self.tlag_spin.setValue(self.cfg.tlag_max)
        self.tlag_spin.setSuffix(" s")
        bar1.addWidget(self.tlag_spin)

        bar1.addSpacing(10)
        bar1.addWidget(QLabel("模式"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("测量", MODE_MEASURE)
        self.mode_combo.addItem("标注", MODE_ANNOTATE)
        self.mode_combo.setToolTip(
            "测量：原 v0.7 行为（双击设窗、Space 测量、←/→ 切记录）\n"
            "标注：单击设标注点（A/B），Shift=强制 B，Ctrl=强制 A；\n"
            "      ←/→ 微调当前点 ±0.01 s（Shift ±0.1 s），Ctrl+←/→ 切记录，Ctrl+Z 撤销")
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        _compact(self.mode_combo, chars=6, min_w=70)
        bar1.addWidget(self.mode_combo)

        bar1.addStretch(1)
        self.auto_ev_check = QCheckBox("自动 EV 预览")
        self.auto_ev_check.setToolTip("选中记录后自动用 EV 快内核测量一次（MFAST 仍需按 Space/测量）")
        self.auto_ev_check.setChecked(True)
        self.auto_ev_check.toggled.connect(self.toggle_auto_preview)
        bar1.addWidget(self.auto_ev_check)
        root.addLayout(bar1)

        # ---------------- 工具栏（第二行：窗与操作）
        bar2 = QHBoxLayout()
        bar2.setSpacing(4)
        bar2.addWidget(QLabel("窗"))
        self.win_start = QDoubleSpinBox()
        self.win_start.setRange(0, 9999)
        self.win_start.setDecimals(2)
        self.win_start.setSingleStep(0.1)
        self.win_start.setSuffix(" s")
        self.win_start.setMinimumWidth(84)
        self.win_end = QDoubleSpinBox()
        self.win_end.setRange(0, 9999)
        self.win_end.setDecimals(2)
        self.win_end.setSingleStep(0.1)
        self.win_end.setSuffix(" s")
        self.win_end.setMinimumWidth(84)
        bar2.addWidget(self.win_start)
        bar2.addWidget(QLabel("→"))
        bar2.addWidget(self.win_end)
        self.win_start.editingFinished.connect(self._on_spin_window)
        self.win_end.editingFinished.connect(self._on_spin_window)

        self.filtered_check = QCheckBox("显示滤波后")
        self.filtered_check.setChecked(True)
        self.filtered_check.setToolTip("波形显示用当前频带滤波后的数据（测量始终使用滤波后数据）")
        self.filtered_check.toggled.connect(lambda _: self._redraw_waveforms())
        bar2.addWidget(self.filtered_check)

        self.measure_btn = QPushButton("测量")
        self.measure_btn.setObjectName("primary")
        self.measure_btn.setToolTip("Space：用当前窗 + 当前内核测量")
        self.measure_btn.clicked.connect(lambda: self.run_measure())
        bar2.addWidget(self.measure_btn)

        bar2.addSpacing(8)
        self.pass_btn = QPushButton("合格 (1)")
        self.pass_btn.setObjectName("ok")
        self.pass_btn.clicked.connect(lambda: self.set_decision(DECISION_PASS))
        self.fail_btn = QPushButton("不合格 (2)")
        self.fail_btn.setObjectName("bad")
        self.fail_btn.clicked.connect(lambda: self.set_decision(DECISION_FAIL))
        self.flag_btn = QPushButton("待复核 (3)")
        self.flag_btn.setObjectName("warn")
        self.flag_btn.clicked.connect(lambda: self.set_decision(DECISION_FLAG))
        for b in (self.pass_btn, self.fail_btn, self.flag_btn):
            bar2.addWidget(b)

        bar2.addWidget(QLabel("备注"))
        self.comment_edit = QLineEdit()
        self.comment_edit.setPlaceholderText("判定备注（随判定保存）")
        self.comment_edit.setMinimumWidth(220)
        bar2.addWidget(self.comment_edit, 1)

        self.auto_next_check = QCheckBox("判定后跳下一条")
        self.auto_next_check.setToolTip("判定（1/2/3）后自动跳到下一条还没判的记录")
        self.auto_next_check.setChecked(True)
        bar2.addWidget(self.auto_next_check)
        root.addLayout(bar2)

        # ---------------- 主体：左表 + 右图
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self._build_left_panel())
        splitter.addWidget(self._build_right_panel())
        splitter.setSizes([560, 980])
        # 拖动时优先压缩左表、右图保持可读；同时允许右栏被压到很窄
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        root.addWidget(splitter, 1)
        self.setCentralWidget(central)

        # 状态栏文字很长（尤其统计条），普通 QLabel 的 minimumSizeHint 会把窗口最小宽度顶死
        self.status_left = ElideLabel("就绪")
        self.statusBar().addWidget(self.status_left, 1)
        self.status_right = ElideLabel("")
        self.statusBar().addPermanentWidget(self.status_right)

    def _build_left_panel(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("panel")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        top = QHBoxLayout()
        title = QLabel("记录")
        title.setObjectName("title")
        top.addWidget(title)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("过滤：台站 / 事件 / 期 / 判定")
        # 去抖：8341 行下每字符全量过滤要 130–250 ms，直连会打字卡顿
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(180)
        self._filter_timer.timeout.connect(self._apply_filter)
        self.filter_edit.textChanged.connect(lambda _t: self._filter_timer.start())
        top.addWidget(self.filter_edit, 1)
        lay.addLayout(top)

        # 去重 / 优先级过滤（三个定位血缘切的是同一事件的三个样本 ⇒ 默认只留一条）
        opts = QHBoxLayout()
        opts.setSpacing(8)
        self.dedupe_check = QCheckBox("血缘去重（同事件只留一条）")
        self.dedupe_check.setChecked(True)
        self.dedupe_check.setToolTip(
            "同一个事件在 real / nlloc / velest 三条定位血缘下各有一条记录；\n"
            "勾选后每组只显示一条（优先 real > nlloc > velest），避免同一事件看三遍。")
        self.dedupe_check.toggled.connect(lambda _: self._apply_filter())
        opts.addWidget(self.dedupe_check)
        self.queue_priority_check = QCheckBox("只看 QUEUE 优先")
        self.queue_priority_check.setEnabled(False)
        self.queue_priority_check.setToolTip(
            "只显示队列里 _queue=QUEUE 的优先记录（需先载入核验队列 TSV）")
        self.queue_priority_check.toggled.connect(lambda _: self._apply_filter())
        opts.addWidget(self.queue_priority_check)

        # 评级筛选：A/B/C/D/N（MFAST 评级；C/D = 有解但质量不合格 ⇒ 值得人眼核算）
        self.grade_combo = QComboBox()
        self.grade_combo.addItem("评级：全部", "all")
        self.grade_combo.addItem("评级：仅 A+B", "ab")
        self.grade_combo.addItem("评级：仅 C+D（待人眼核算）", "cd")
        self.grade_combo.addItem("评级：仅 N（null 测量）", "null")
        self.grade_combo.addItem("评级：非 AB（C/D/N）", "nonab")
        self.grade_combo.setToolTip(
            "按历史 MFAST 的最好评级筛选：\n"
            "C/D = 有分裂解但质量不合格 ⇒ 需人眼判断是否可用；\n"
            "N = null 测量（φ 与入射偏振夹角不在 20–70°，平面上无可观测分裂）。")
        self.grade_combo.currentIndexChanged.connect(lambda _: self._apply_filter())
        opts.addWidget(self.grade_combo)
        self.nograde_combo = QComboBox()
        self.nograde_combo.addItem("无评级原因：全部", "all")
        self.nograde_combo.addItem("无评级原因：有评级", "graded")
        self.nograde_combo.addItem("无评级原因：SNR 闸（SNR<3）", "snr_gate")
        self.nograde_combo.addItem("无评级原因：测量崩溃", "grader_crash")
        self.nograde_combo.addItem("无评级原因：前置拒绝", "pre_reject")
        self.nograde_combo.setToolTip(
            "历史 MFAST 没出测量的记录，用途分类：\n"
            "· SNR 闸：所有候选滤波带 SNR<3 ⇒ no good filter found\n"
            "· 测量崩溃：zgrade_mfm 越界（真 bug）\n"
            "· 前置拒绝：.reject（多为缺 Z 分量）")
        self.nograde_combo.currentIndexChanged.connect(lambda _: self._apply_filter())
        opts.addWidget(self.nograde_combo)
        opts.addStretch(1)
        lay.addLayout(opts)

        self.table = QTableWidget(0, 10)
        self.table.setHorizontalHeaderLabels(
            ["台站", "事件", "期", "血缘", "S(s)", "MFAST", "φ(°)", "δt(ms)", "判定", "标注"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeToContents)
        hdr.setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._on_selection)
        lay.addWidget(self.table, 1)

        self.stats_label = ElideLabel("")
        self.stats_label.setObjectName("dim")
        lay.addWidget(self.stats_label)
        return panel

    def _build_right_panel(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("panel")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        header = QHBoxLayout()
        # ElideLabel：单行省略、不撑宽右栏（否则标题+真值两行文字会把右栏最小宽度顶到 ~379 px）
        self.header_label = ElideLabel("未选择记录")
        self.header_label.setObjectName("title")
        # 两者都按 Preferred 参与布局（stretch=0 的那个拿 sizeHint，另一个吃剩余宽度并省略）；
        # 不要 addStretch，否则窄宽下两个标签会被压成 0 宽而看不见
        self.header_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        header.addWidget(self.header_label, 0)
        header.addStretch(1)
        self.truth_label = ElideLabel("")
        self.truth_label.setObjectName("dim")
        self.truth_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        header.addWidget(self.truth_label, 0)
        lay.addLayout(header)

        v_split = QSplitter(Qt.Vertical)
        v_split.setChildrenCollapsible(False)
        self.wave_panel = WaveformPanel()
        self.wave_panel.windowChanged.connect(self._on_window_dragged)
        self.wave_panel.doubleClickSet.connect(self._on_double_click_set)
        self.wave_panel.clickedAt.connect(self._on_wave_clicked)
        v_split.addWidget(self.wave_panel)
        self.result_panel = ResultPanel()
        v_split.addWidget(self.result_panel)
        # 标注面板（标注模式才显示）
        self.annotate_panel = AnnotatePanel()
        self.annotate_panel.setVisible(False)
        self.annotate_panel.draftChanged.connect(self._on_anno_draft_changed)
        self.annotate_panel.willChange.connect(self._on_anno_will_change)
        self.annotate_panel.saveRequested.connect(self._save_annotation)
        self.annotate_panel.clearRequested.connect(self._clear_annotation)
        self.annotate_panel.undoRequested.connect(self._undo_annotation)
        v_split.addWidget(self.annotate_panel)
        v_split.setSizes([430, 430])
        lay.addWidget(v_split, 1)

        # HintLabel：单行省略，不参与最小宽度计算（否则长提示会把右栏顶宽、分隔条拖不动）
        self.measure_hint = ElideLabel("提示：拖动波形上的半透明窗口选择测量窗；Space 测量；1/2/3 判定。")
        self.measure_hint.setObjectName("dim")
        lay.addWidget(self.measure_hint)
        panel.setMinimumWidth(0)
        return panel

    def _build_menus(self) -> None:
        menubar = self.menuBar()
        m_file = menubar.addMenu("文件")
        act_scan = QAction("扫描目录…", self)
        act_scan.triggered.connect(self.browse_dataset)
        m_file.addAction(act_scan)
        act_export = QAction("导出审查 CSV…", self)
        act_export.triggered.connect(self.export_csv)
        m_file.addAction(act_export)
        act_export_view = QAction("导出当前视图 CSV…", self)
        act_export_view.triggered.connect(self.export_view_csv)
        m_file.addAction(act_export_view)
        m_file.addSeparator()
        act_single = QAction("打开单条 SAC…", self)
        act_single.setToolTip("只读打开单条 SAC（自动找同名的 .e/.n/.z），可直接标注")
        act_single.triggered.connect(self.open_single_sac)
        m_file.addAction(act_single)
        act_export_anno = QAction("导出标注 CSV…（全部）", self)
        act_export_anno.triggered.connect(self.export_annotation_table)
        m_file.addAction(act_export_anno)
        act_export_anno_dir = QAction("导出标注 CSV…（当前目录）", self)
        act_export_anno_dir.setToolTip("只导当前记录所在目录（同一台站×期次）的标注")
        act_export_anno_dir.triggered.connect(
            lambda: self.export_annotation_table(scoped=True))
        m_file.addAction(act_export_anno_dir)
        m_file.addSeparator()
        act_save_cfg = QAction("保存当前设置", self)
        act_save_cfg.triggered.connect(lambda: self._save_config(silent=False))
        m_file.addAction(act_save_cfg)
        m_file.addSeparator()
        act_queue = QAction("载入核验队列 TSV…", self)
        act_queue.triggered.connect(self.load_queue_tsv)
        m_file.addAction(act_queue)
        self.act_queue_only = QAction("只看队列中的记录", self)
        self.act_queue_only.setCheckable(True)
        self.act_queue_only.setEnabled(False)
        self.act_queue_only.toggled.connect(self._on_queue_only_toggled)
        m_file.addAction(self.act_queue_only)
        act_queue_export = QAction("导出核验结果 TSV…", self)
        act_queue_export.triggered.connect(self.export_queue_tsv)
        m_file.addAction(act_queue_export)
        m_file.addSeparator()
        act_quit = QAction("退出", self)
        act_quit.triggered.connect(self.close)
        m_file.addAction(act_quit)

        m_view = menubar.addMenu("视图")
        act_reset = QAction("重置波形缩放", self)
        act_reset.triggered.connect(lambda: self.wave_panel.reset_zoom())
        m_view.addAction(act_reset)
        act_focus = QAction("聚焦测量窗", self)
        act_focus.triggered.connect(lambda: self.wave_panel.focus_window())
        m_view.addAction(act_focus)

        # 主题：浅色（默认，白底）/ 深色 —— 立即生效并写进配置
        m_theme = m_view.addMenu("主题")
        self._theme_actions = {}
        for mode, label in (("light", "浅色（白底）"), ("dark", "深色")):
            act = QAction(label, self, checkable=True)
            act.setChecked(T.CURRENT == mode)
            act.triggered.connect(lambda _=False, m=mode: self.set_theme(m))
            m_theme.addAction(act)
            self._theme_actions[mode] = act

        act_setwin = QAction("把当前窗设为默认窗", self)
        act_setwin.setToolTip("之后打开新记录都用这个相对 S 拾取的窗")
        act_setwin.triggered.connect(self._remember_current_window)
        m_view.addAction(act_setwin)

        act_mfast = QAction("用 MFAST 重测当前记录（Ctrl+M）", self)
        act_mfast.setToolTip("EV 自动预览只是快核；要 MFAST 结果按这个（约 3–10 s/条）")
        act_mfast.triggered.connect(self._measure_with_mfast)
        m_view.addAction(act_mfast)

        m_help = menubar.addMenu("帮助")
        act_about = QAction("关于 / 快捷键", self)
        act_about.triggered.connect(self.show_about)
        m_help.addAction(act_about)

    def _install_shortcuts(self) -> None:
        """⚠ 快捷键**不再**用 QShortcut —— 全部挪到 app 级事件过滤器。

        原因有二：
        1) QShortcut 分不清修饰键（装 "Left" 时 Ctrl+Left / Shift+Left 也会触发它），
           没法做「标注模式微调 / 测量模式切记录」；
        2) QShortcut 会抢走文本框的按键 —— 在备注框里按 "1" 会直接判定合格并跳下一条。
        真正实现在 :meth:`_handle_key_event`（见 :meth:`_resolve_key_action`）。
        """
        return

    def _remember_current_window(self) -> None:
        """显式把当前窗存成默认窗（相对 S 拾取）。"""
        s_pick = getattr(self, "current_s_pick", None)
        if s_pick is None:
            self.status_left.setText("当前记录没有 S 拾取，无法把窗设为默认")
            return
        try:
            s0, s1 = self.wave_panel.get_window()
        except Exception:  # noqa: BLE001
            return
        # pre = 「S 之前多少秒」（正数），post = 「S 之后多少秒」——
        # 写反过一次（s0 - s_pick 恒为负 ⇒ pre 变 0），配置里的默认窗就废了
        self.cfg.default_window_pre = max(0.0, float(s_pick) - float(s0))
        self.cfg.default_window_post = max(0.1, float(s1) - float(s_pick))
        self._save_config(silent=True)
        self.status_left.setText(
            f"已把当前窗设为默认：S{s0 - s_pick:+.2f} … S{s1 - s_pick:+.2f} s")

    def _measure_with_mfast(self) -> None:
        """Ctrl+M：用 MFAST 生产链重测当前记录（EV 自动预览只是快核，口径不同）。"""
        if getattr(self, "_measure_thread", None) is not None:
            self.status_left.setText("上一次测量还在运行…（结束后自动补测当前记录）")
            self._auto_pending = True
            return
        if "mfast" not in self.engine_combo.itemData(0) and \
                "mfast" not in [self.engine_combo.itemData(i)
                                for i in range(self.engine_combo.count())]:
            self.status_left.setText("当前没有可用的 MFAST 内核")
            return
        idx = [self.engine_combo.itemData(i) for i in range(self.engine_combo.count())].index("mfast")
        self.engine_combo.setCurrentIndex(idx)
        self.run_measure("mfast")

    def _on_f_key(self) -> None:
        """``F``：标注模式 = 在快波起跳 / 慢波起跳之间切换；测量模式 = 不合格。"""
        if self._annotate_mode():
            which = self.annotate_panel.toggle_point()
            self.status_left.setText(
                f"当前待标点：{'快波起跳 A' if which == 'A' else '慢波起跳 B'}")
        else:
            self.set_decision(DECISION_FAIL)

    def _install_key_filter(self) -> None:
        """装 app 级事件过滤器（方向键 / Ctrl+Z）。整个进程只装一次。"""
        global _KEY_FILTER, _KEY_FILTER_APP
        app = QApplication.instance()
        if app is None:
            return
        if _KEY_FILTER is None or _KEY_FILTER_APP is not app:
            _KEY_FILTER = _KeyFilter(app)
            _KEY_FILTER_APP = app
        # 幂等：同一个过滤器重复安装不会叠加（关窗时摘掉过，这里补回来）
        app.installEventFilter(_KEY_FILTER)
        _KEY_FILTER.set_window(self)

    # ==================================================================
    # 数据加载
    # ==================================================================
    def _load_demo_truth(self) -> dict[str, dict]:
        path = Path(DEMO_DATA_DIR) / "manifest.json"
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text())
        except Exception:  # noqa: BLE001
            return {}
        return {r["basename"]: r for r in data.get("records", [])}

    def current_dataset_spec(self) -> tuple[list[str], str | None, str]:
        kind = self.dataset_combo.currentData()
        if kind == "demo":
            return [str(DEMO_DATA_DIR)], None, "demo"
        roots = [str(Path(p).expanduser()) for p in self.cfg.data_roots]
        return roots, str(self.cfg.mfast_root), "real"

    def _on_dataset_changed(self) -> None:
        if self.dataset_combo.currentData() == "browse":
            self.browse_dataset()
            return
        kind = self.dataset_combo.currentData()
        if kind in ("demo", "config"):
            self.cfg.last_dataset = kind
            self._schedule_config_save()
        self.load_dataset(kind)

    def browse_dataset(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择数据目录（含三分量 SAC）", str(Path.home()))
        if not path:
            self.dataset_combo.blockSignals(True)
            self.dataset_combo.setCurrentIndex(0)
            self.dataset_combo.blockSignals(False)
            return
        self._scan_roots([path], None, "目录: " + Path(path).name)

    def reload_dataset(self) -> None:
        self.load_dataset(self.dataset_combo.currentData())

    def load_dataset(self, kind: str | None = None) -> None:
        """按 ``kind`` 扫描（``None`` = 用下拉框当前项）。

        注意：不能只看下拉框 —— 调用方可能还没切下拉就直接传 "config"，
        之前就是这样导致 ``load_dataset("config")`` 静默又扫了一遍 demo。
        """
        kind = kind or self.dataset_combo.currentData()
        if kind == "demo":
            self._scan_roots([str(DEMO_DATA_DIR)], None, "demo")
            return
        roots = [str(Path(p).expanduser()) for p in self.cfg.data_roots]
        self._scan_roots(roots, str(self.cfg.mfast_root), "real")

    def _scan_roots(self, roots: list[str], mfast_root: str | None, label: str) -> None:
        if self._scan_thread is not None and self._scan_thread.isRunning():
            # 首次启动的 demo 扫描可能还没结束；此时切数据源不能静默丢弃请求，
            # 排队等当前扫描结束再跑（先进先出，别互相覆盖）。
            self._pending_scans.append((roots, mfast_root, label))
            self.status_left.setText(f"已排队扫描：{label}（等待当前扫描结束）")
            return
        self.status_left.setText(f"扫描中：{label} …")
        self.reload_btn.setEnabled(False)
        th = ScanThread(roots, mfast_root, self,
                        all_grades_tsv=getattr(self.cfg, "mfast_all_tsv", None))
        th.progress.connect(lambda n, total: self.status_left.setText(
            f"扫描中：{label} … 已收录 {n} 条 / 文件名 {total}"))
        th.ok.connect(lambda recs, stats: self._on_scanned(recs, stats, label))
        th.failed.connect(lambda msg: self.status_left.setText(f"扫描失败：{msg}"))
        th.finished.connect(self._on_scan_finished)
        th.finished.connect(th.deleteLater)
        self._scan_thread = th
        th.start()

    def _on_scan_finished(self) -> None:
        """扫描线程结束（成功 / 失败 / 被取消）：复位按钮 + 跑队列里的下一个。"""
        self._scan_thread = None
        self.reload_btn.setEnabled(True)
        self._run_pending_scan()

    def _run_pending_scan(self) -> None:
        """跑队列里的下一个扫描请求（先进先出）。"""
        if not self._pending_scans:
            return
        pend = self._pending_scans.pop(0)
        QTimer.singleShot(0, lambda: self._scan_roots(*pend))

    def _on_scanned(self, records: list[Record], stats: dict, label: str) -> None:
        self.reload_btn.setEnabled(True)
        self.records = sorted(records, key=lambda r: (r.station, r.event, r.period or ""))
        self.rec_by_id = {r.id: r for r in self.records}
        try:
            self.store.upsert_records(self.records)
        except Exception:  # noqa: BLE001
            LOG.exception("写入 records 表失败")
        self.reviews = self.store.get_reviews()
        self._rebuild_facets()
        self._populate_table()
        if not self.records:
            # 空目录：必须清掉 current —— 否则判定/测量会作用在上一个数据集的旧记录上
            self._clear_current(
                "该目录没有可用的三分量记录（需要同名 .e/.n/.z）。")
        # 自动选中第一条，界面一打开就有波形/预览（测量在后台跑）
        elif self.current is None:
            self.table.selectRow(0)
        self.status_left.setText(
            f"{label}：{stats.get('n_records', len(records))} 条记录 / "
            f"{stats.get('n_stations', 0)} 台 / 历史 MFAST 关联 {stats.get('n_with_mfast', 0)} 条")
        self._refresh_stats()

    def _rebuild_facets(self) -> None:
        """预计算评级/无评级原因/去重组数（8341 条时每次过滤都全表扫会很卡）。"""
        grades: dict[str, int] = {}
        reasons: dict[str, int] = {}
        groups: set[tuple] = set()
        for rec in self.records:
            g = best_grade(rec)
            if g:
                grades[g] = grades.get(g, 0) + 1
            r = self._nograde_reason(rec)
            if r:
                reasons[r] = reasons.get(r, 0) + 1
            groups.add(self._group_key(rec))
        self._facet_grades = grades
        self._facet_reasons = reasons
        self._facet_group_count = len(groups)

    @staticmethod
    def _event_label(rec) -> str:
        """事件列的显示名：去掉尾部的站码（存储/关联用完整 basename）。"""
        suffix = f".{rec.station}"
        if rec.event and rec.event.endswith(suffix):
            return rec.event[: -len(suffix)]
        return rec.event

    def _populate_table(self) -> None:
        self.table.blockSignals(True)
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(0)
        self._row_ids: list[str] = []
        self._row_index: dict[str, int] = {}      # record_id → 行号（O(1) 定位）
        for rec in self.records:
            self._append_row(rec)
        self.table.setUpdatesEnabled(True)
        self.table.blockSignals(False)
        self._apply_filter()

    def _append_row(self, rec: Record, row: int | None = None) -> None:
        if row is None:
            row = self.table.rowCount()
            self.table.insertRow(row)
        best = self.best_mfast(rec)
        review = self.reviews.get(rec.id)
        decision = review.decision if review else DECISION_PENDING
        vals = [
            rec.station, self._event_label(rec), rec.period or "—", rec.lineage or "—",
            "" if rec.s_pick is None else f"{rec.s_pick:.2f}",
            (best.get("grade") or "—") if best else "—",
            "" if not best else f"{float(best.get('phi_deg', 0)):.1f}",
            "" if not best else f"{float(best.get('dt_s', 0)) * 1000:.0f}",
            DECISION_LABELS.get(decision, decision),
            # ⚠ 标注库里存的是**规范长 id**（canonical_record_id），不是 catalog 的短 id
            "✓" if self._anno_key(rec) in getattr(self, "_anno_ids", ()) else "—",
        ]
        for col, v in enumerate(vals):
            item = QTableWidgetItem(str(v))
            if col == 8:
                item.setForeground(QColor(self._decision_color(decision)))
                item.setTextAlignment(Qt.AlignCenter)
            if col == 9:
                item.setTextAlignment(Qt.AlignCenter)
                item.setForeground(QColor(T.OK if v == "✓" else T.FG_DIM))
            if col == 5 and not best:
                # 历史 MFAST 没出测量 ⇒ 列内给短码 + tooltip 说清原因
                info = self._nograde.get((rec.lineage or "", rec.station, rec.basename))
                if info:
                    snr = info.get("max_snr")
                    extra = f"（最大 SNR {snr}）" if snr else ""
                    item.setText(info.get("code", "—"))
                    item.setToolTip("无评级原因：" + info["text"] + extra)
                    item.setForeground(QColor(T.WARN))
                else:
                    item.setToolTip("历史 MFAST 无测量（未在成因表里，可能未被送测）")
            self.table.setItem(row, col, item)
        # _row_ids 与表格行平行；_row_index 供 O(1) 查行号
        while len(self._row_ids) <= row:
            self._row_ids.append("")
        self._row_ids[row] = rec.id
        self._row_index[rec.id] = row

    @staticmethod
    def best_mfast(rec: Record) -> dict | None:
        """表格 φ/δt/评级 显示的那条历史测量 —— 必须与生产表一致。

        口径统一到 `catalog.best_row()`：有生产表行就用它（下游统计用的就是它），
        否则按重选规则取最优。旧的「按评级字母排序」会在 143 条上取错行。
        """
        return best_row(rec)

    @staticmethod
    def _decision_color(decision: str) -> str:
        return {DECISION_PASS: T.OK, DECISION_FAIL: T.BAD,
                DECISION_FLAG: T.WARN}.get(decision, T.FG_DIM)

    # ------------------------------------------------------------------
    # 队列分组（血缘去重）
    # ------------------------------------------------------------------
    @staticmethod
    def _group_key(rec) -> tuple[str, str, str]:
        """(台站, 期, 事件) —— 三条定位血缘的同一事件属同一组；跨期不合并。"""
        if rec is None:
            return ("", "", "")
        return (rec.station, rec.period or "", rec.basename)

    def _lineage_rank(self, rec) -> tuple[int, str, str]:
        if rec is None:
            return (99, "", "")
        rank, name = lineage_rank(rec.lineage or "")
        return (rank, name, rec.id)

    def _dedupe_rows(self, rows: list[tuple[int, str]]) -> list[tuple[int, str]]:
        """同组只留一条（血缘优先级 real > nlloc > velest）。"""
        groups: dict[tuple[str, str, str], list[tuple[int, str]]] = {}
        for row, rid in rows:
            groups.setdefault(self._group_key(self.rec_by_id.get(rid)), []).append((row, rid))
        kept: list[tuple[int, str]] = []
        for members in groups.values():
            best = min(members, key=lambda item: self._lineage_rank(self.rec_by_id.get(item[1])))
            kept.append(best)
        kept.sort(key=lambda item: item[0])
        return kept

    def _nograde_reason(self, rec) -> str:
        """返回该记录「无评级」的原因码（'' = 有评级或未知）。"""
        if rec is None:
            return ""
        if best_grade(rec):
            return ""
        info = self._nograde.get((rec.lineage or "", rec.station, rec.basename))
        return info.get("reason", "") if info else ""

    def _nograde_ok(self, rec) -> bool:
        mode = self.nograde_combo.currentData() if hasattr(self, "nograde_combo") else "all"
        if mode in (None, "all"):
            return True
        reason = self._nograde_reason(rec)
        if mode == "graded":
            return bool(best_grade(rec))
        return reason == mode

    def _grade_ok(self, rec) -> bool:
        """按「评级」下拉框过滤记录（评级取历史 MFAST 的最好一档 A/B/C/D/N）。"""
        mode = self.grade_combo.currentData() if hasattr(self, "grade_combo") else "all"
        if mode == "all" or rec is None:
            return True
        g = best_grade(rec)
        if mode == "ab":
            return g in ("A", "B")
        if mode == "cd":
            return g in ("C", "D")
        if mode == "null":
            return g == "N"
        if mode == "nonab":
            return g in ("C", "D", "N")
        return True

    def _apply_filter(self) -> None:
        text = self.filter_edit.text().strip().lower()
        rows: list[tuple[int, str]] = []
        for row, rid in enumerate(self._row_ids):
            if self._queue_only and rid not in self._queue_ids:
                continue
            if self.queue_priority_check.isChecked() and rid not in self._queue_priority_ids:
                continue
            if not self._grade_ok(self.rec_by_id.get(rid)):
                continue
            if not self._nograde_ok(self.rec_by_id.get(rid)):
                continue
            rows.append((row, rid))
        if self.dedupe_check.isChecked():
            rows = self._dedupe_rows(rows)
        allowed = {rid for _, rid in rows}
        for row, rid in enumerate(self._row_ids):
            if rid not in allowed:
                self.table.setRowHidden(row, True)
                continue
            if not text:
                self.table.setRowHidden(row, False)
                continue
            rec = self.rec_by_id.get(rid)
            if rec is None:
                continue
            review = self.reviews.get(rid)
            hay = " ".join([rec.station, self._event_label(rec), rec.period or "", rec.lineage or "",
                            DECISION_LABELS.get(review.decision if review else DECISION_PENDING, "")]).lower()
            self.table.setRowHidden(row, text not in hay)
        self._ensure_current_visible()
        shown = sum(1 for r in range(self.table.rowCount()) if not self.table.isRowHidden(r))
        self._refresh_stats(shown=shown)      # 显示条数会随过滤/去重变化

    def _clear_current(self, hint: str = "") -> None:
        """清掉当前记录（右栏、标注、测量结果都复位）。"""
        self.current = None
        self.current_wf = None
        self.current_s_pick = None
        self.wave_panel.clear()
        self.result_panel.clear()
        self.annotate_panel.set_context(None, None)
        self.annotate_panel.load_annotation(None)
        self.header_label.setText("（没有记录）")
        self.truth_label.setText("")
        if hint:
            self.measure_hint.setText(hint)
        self.table.clearSelection()

    def _ensure_current_visible(self) -> None:
        """过滤/去重后，若当前记录已被隐藏 ⇒ 自动切到第一条可见记录。

        否则右侧面板还停在一条看不见的记录上（标题里的「历史 MFAST」会与
        表格里同事件的行对不上 —— 血缘去重后只剩 real，而 current 仍指向
        被隐藏的 nlloc/velest 行）。
        """
        sm = self.table.selectionModel()
        rows = sm.selectedRows() if sm else []
        cur_row = rows[0].row() if rows else -1
        if cur_row >= 0 and not self.table.isRowHidden(cur_row):
            return
        visible = [r for r in range(self.table.rowCount()) if not self.table.isRowHidden(r)]
        if not visible:
            # 一条可见行都没有 ⇒ 当前记录必然是隐藏的 ⇒ 清掉，
            # 否则右栏还停在一条看不见的记录上（判定/测量会作用在看不见的行）。
            self._clear_current()
            return
        row = visible[0]
        if row >= len(self._row_ids):
            return
        rid = self._row_ids[row]
        rec = self.rec_by_id.get(rid)
        if rec is None or rec is self.current:
            return
        self.table.selectRow(row)          # → itemSelectionChanged → _on_selection → select_record
        if rec is not self.current:        # 信号没触发时的兜底
            self.select_record(rec)

    # ==================================================================
    # 选择 / 波形 / 窗
    # ==================================================================
    def _selected_record(self) -> Record | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows:
            return None
        rid = self._row_ids[rows[0].row()] if rows[0].row() < len(self._row_ids) else None
        return self.rec_by_id.get(rid) if rid else None

    def _on_selection(self) -> None:
        rec = self._selected_record()
        if rec is None or rec is self.current:
            return
        self.select_record(rec)

    def _redraw_waveforms(self, wf=None, s_pick=None, win=None) -> None:
        """按「显示滤波后」复选框决定显示原始还是当前频带滤波后的波形。

        测量始终用滤波后数据（引擎内部处理）；这里只改*显示*，不改变测量输入。
        """
        wf = wf if wf is not None else self.current_wf
        if wf is None:
            return
        s_pick = s_pick if s_pick is not None else getattr(self, "current_s_pick", None)
        if win is None:
            try:
                win = self.wave_panel.get_window()
            except Exception:  # noqa: BLE001
                win = getattr(self, "_current_win", None)
        if win is None:
            dur = float(wf.t[-1])
            win = (max(0.0, (s_pick or 0.0) - self.cfg.default_window_pre),
                   min(dur, (s_pick or 0.0) + self.cfg.default_window_post))
        display = wf
        if self.filtered_check.isChecked():
            try:
                e, n, z = preprocess_components(wf.e, wf.n, wf.z, wf.fs, self._current_band())
                display = Waveform(fs=wf.fs, e=e, n=n, z=z, t0=wf.t0, sac_meta=wf.sac_meta)
            except Exception:  # noqa: BLE001
                LOG.exception("显示滤波失败，退回原始波形")
                display = wf
        self.wave_panel.set_waveform(display, s_pick, win)
        self._sync_window_spins(win)

    def select_record(self, rec: Record) -> None:
        self.current = rec
        try:
            wf = load_record(rec)
        except Exception as exc:  # noqa: BLE001
            self.current_wf = None
            self.wave_panel.clear()
            self.result_panel.clear()
            self.annotate_panel.set_context(None, None)
            self.annotate_panel.load_annotation(None)
            self.header_label.setText(f"{rec.station} {rec.event} — 读取失败")
            self.measure_hint.setText(f"读取波形失败：{exc}")
            return
        self.current_wf = wf
        s_pick = rec.s_pick if rec.s_pick is not None else self._fallback_s_pick(wf)
        self.current_s_pick = s_pick
        dur = float(wf.t[-1])
        if s_pick is not None:
            default_win = (max(0.0, s_pick - self.cfg.default_window_pre),
                           min(dur, s_pick + self.cfg.default_window_post))
        else:
            default_win = (max(0.0, dur * 0.2), min(dur, dur * 0.2 + 2.5))
        self._current_win = default_win
        self._redraw_waveforms(wf, s_pick, default_win)
        if s_pick is None:
            # 无 S 拾取：不允许硬凑窗，提示标注「无有效 S（排除）」
            self.measure_hint.setText(
                "⚠ 该记录没有 S 拾取（t0/t5/t6 全空）⇒ 标注模式下请选「判定 → 无有效 S（排除）」，"
                "不要硬凑窗；测量收益不可信。")
        elif not self._annotate_mode():
            self.measure_hint.setText(
                "拖动波形上的半透明窗口选窗；Space 测量；1/2/3 = 合格/不合格/待复核；←/→ 切换记录。")
        # 标注：切记录时自动载入该记录已有标注
        self._load_annotation_for_current()
        # 切记录先清掉上一条的 MFAST 自选窗
        self.wave_panel.clear_mfast_windows()
        # 历史 MFAST（盘上 .res）——审核用：瞬时、不重跑
        self._show_history_mfast(rec, wf)

        meta = rec.meta or {}
        ms = f"{rec.station}  {self._event_label(rec)}"
        if rec.period:
            ms += f"  [{rec.period}]"
        self.header_label.setText(ms)
        info = [f"fs {wf.fs:g} Hz", f"时长 {dur:.1f} s"]
        if meta.get("dist"):
            info.append(f"dist {float(meta['dist']):.1f} km")
        if meta.get("baz"):
            info.append(f"baz {float(meta['baz']):.1f}°")
        self.header_label.setToolTip(" · ".join(info))

        truth = self.demo_truth.get(rec.basename)
        if truth:
            snr = truth.get("snr")
            snr_txt = "∞" if snr is None else f"{snr:g}"
            self.truth_label.setText(
                f"真值 φ={truth['phi_true']:.1f}°  δt={truth['dt_true'] * 1000:.0f} ms  SNR={snr_txt}")
        else:
            best = self.best_mfast(rec)
            if best:
                phi = float(best.get("phi_deg") or 0)
                dt = float(best.get("dt_s") or 0) * 1000
                self.truth_label.setText(
                    f"历史 MFAST: {best.get('grade', '')} φ={phi:.1f}° δt={dt:.0f} ms "
                    f"(n={len(rec.mfast or [])})")
            else:
                self.truth_label.setText("历史 MFAST: 无")

        # 备注回填
        review = self.reviews.get(rec.id)
        self.comment_edit.setText(review.comment if review else "")
        # 已有测量优先显示
        saved = self._latest_by_record.get(rec.id)
        if saved:
            self._show_measurements(saved)
        else:
            self.result_panel.clear()
            self._schedule_auto_measure(delay_ms=0)   # 走去抖通道：测量中也不会丢请求

    def _fallback_s_pick(self, wf) -> float | None:
        meta = wf.sac_meta or {}
        for key in ("t5", "t0", "t6"):
            v = meta.get(key)
            if v is not None and 0.02 < float(v) < float(wf.t[-1]):
                return float(v)
        return None

    def _sync_window_spins(self, win: tuple[float, float]) -> None:
        for spin, val in ((self.win_start, win[0]), (self.win_end, win[1])):
            spin.blockSignals(True)
            spin.setValue(float(val))
            spin.blockSignals(False)

    def _on_window_dragged(self, start: float, end: float) -> None:
        self._sync_window_spins((start, end))
        self._schedule_auto_measure()

    def _on_double_click_set(self, t: float, which: str) -> None:
        """双击波形设窗：左键双击挪动离点击处最近的那条边；
        Shift+双击强制设窗终点，Ctrl+双击强制设窗起点。"""
        if self.current_wf is None:
            return
        dur = float(self.current_wf.t[-1])
        t = max(0.0, min(float(t), dur))
        start, end = self.wave_panel.get_window()
        if which == "start":
            start = t
            if end <= start:
                end = min(dur, start + 0.1)
        else:
            end = t
            if end <= start:
                start = max(0.0, end - 0.1)
        self.wave_panel.set_window(start, end)
        self._sync_window_spins((start, end))
        if self._annotate_mode():
            # 标注模式：双击只改测量窗，**不**触发自动测量（标注时别让内核抢 CPU）
            self.status_left.setText(
                f"窗起点 {start:.2f} s / 终点 {end:.2f} s（双击设置，Shift=终点 Ctrl=起点）"
                "｜标注模式不自动测量")
            return
        self.status_left.setText(
            f"窗起点 {start:.2f} s / 终点 {end:.2f} s（双击设置，Shift=终点 Ctrl=起点）")
        self._schedule_auto_measure()

    def _on_spin_window(self) -> None:
        start, end = self.win_start.value(), self.win_end.value()
        self._schedule_auto_measure()
        if end <= start:
            end = start + 0.1
        self.wave_panel.set_window(start, end)

    # ==================================================================
    # 标注模式（契约 docs/ANNOTATION_CONTRACT.md §3）
    # ==================================================================
    def _annotate_mode(self) -> bool:
        return self._mode == MODE_ANNOTATE

    def _space_measure(self) -> None:
        """Space：只有测量模式才触发测量（标注模式不测量）。"""
        if self._annotate_mode():
            self.status_left.setText("标注模式：Space 不触发测量")
            return
        self.run_measure()

    @staticmethod
    def _focus_is_text_editor(widget: QWidget | None = None) -> bool:
        """当前焦点是不是「会吃字符」的控件（文本框 / 数字框 / 可编辑下拉）。

        快捷键统一在 app 级事件过滤器里处理 ⇒ 打字时绝不能被判合格/不合格。
        （原来的 QShortcut 会在备注框里按下 "1" 就直接判定 + 跳下一条。）
        """
        fw = QApplication.focusWidget()
        if fw is None:
            fw = widget            # 离屏测试里可能没有焦点控件，用事件接收者兜底
        if fw is None:
            return False
        if isinstance(fw, (QLineEdit, QAbstractSpinBox)):
            return True
        if isinstance(fw, QComboBox):
            return bool(fw.isEditable())
        cls = fw.metaObject().className()
        return cls in ("QTextEdit", "QPlainTextEdit")

    def _resolve_key_action(self, key: int, ctrl: bool, shift: bool):
        """把一次按键映射成动作（返回可调用对象；None = 不处理这个键）。"""
        # ---- 方向键：测量模式切记录；标注模式微调当前点（Ctrl 仍切记录）----
        if key == Qt.Key.Key_Left:
            if self._annotate_mode() and not ctrl:
                delta = -(0.1 if shift else 0.01)
                return lambda: self._nudge_current_point(delta)
            return lambda: self.move_record(-1)
        if key == Qt.Key.Key_Right:
            if self._annotate_mode() and not ctrl:
                delta = 0.1 if shift else 0.01
                return lambda: self._nudge_current_point(delta)
            return lambda: self.move_record(1)
        # ---- 带 Ctrl 的组合键 ----
        if ctrl:
            if key == Qt.Key.Key_Z and self._annotate_mode():
                return self._undo_annotation
            if key == Qt.Key.Key_M:
                return self._measure_with_mfast
            return None
        # ---- 普通键 ----
        if key == Qt.Key.Key_Space:
            fw = QApplication.focusWidget()
            if isinstance(fw, QComboBox):
                return None          # 让下拉框自己弹出
            return self._space_measure
        if key in (Qt.Key.Key_1, Qt.Key.Key_P):
            return lambda: self.set_decision(DECISION_PASS)
        if key == Qt.Key.Key_2:
            return lambda: self.set_decision(DECISION_FAIL)
        if key in (Qt.Key.Key_3, Qt.Key.Key_U):
            return lambda: self.set_decision(DECISION_FLAG)
        if key == Qt.Key.Key_F:
            return self._on_f_key
        if key == Qt.Key.Key_W:
            return lambda: self.wave_panel.focus_window()
        if key == Qt.Key.Key_R:
            return lambda: self.wave_panel.reset_zoom()
        return None

    def _handle_key_event(self, obj, event) -> bool:
        """app 级事件过滤器：**全部快捷键 + 方向键**（不再用 QShortcut）。

        为什么不用 QShortcut：它分不清修饰键（装 "Left" 时 Ctrl+Left / Shift+Left
        也会触发它），而且会抢走文本框的按键（在备注框里按 "1" 就直接判定合格）。

        测量模式：←/→ 切记录（与 v0.7 完全一致 —— 原来的 QShortcut 对任何修饰键都触发）。
        标注模式：←/→ 微调当前点 ±0.01 s（Shift ±0.1 s）；Ctrl+←/→ 仍切记录；
                  Ctrl+Z 撤销（焦点在文本框时交给文本框自己的撤销）。
        """
        if event is None or event.type() != QEvent.Type.KeyPress:
            return False
        if not (isinstance(obj, QWidget) and obj.window() is self):
            return False
        if event is self._last_key_event:
            return True        # 同一按键事件向父控件传播的副本 —— 忽略
        # 焦点在文本框 / 数字框 ⇒ 放行给控件（打字不能触发判定！）
        if self._focus_is_text_editor():
            return False
        key = event.key()
        mods = event.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        action = self._resolve_key_action(key, ctrl, shift)
        if action is None:
            return False
        # 真正消费（return True）之前才记 event —— 免得没吃掉的按键被当成"处理过"
        self._last_key_event = event
        try:
            action()
        finally:
            self._last_key_event = None
        return True

    # ---- 模式切换 ----
    def _on_mode_changed(self, idx: int) -> None:
        mode = self.mode_combo.itemData(idx) or MODE_MEASURE
        self._mode = mode
        anno = mode == MODE_ANNOTATE
        self.annotate_panel.setVisible(anno)
        self.result_panel.setVisible(not anno)
        if anno:
            self._load_annotation_for_current()
            self.measure_hint.setText(
                "标注模式：单击波形设当前点（A/B）；Shift+单击强制 B，Ctrl+单击强制 A；"
                "←/→ 微调 ±0.01 s（Shift ±0.1 s）；Ctrl+←/→ 切记录；Ctrl+Z 撤销。")
        else:
            self.wave_panel.clear_annotation()
            self.measure_hint.setText(
                "拖动波形上的半透明窗口选窗；Space 测量；1/2/3 = 合格/不合格/待复核；←/→ 切换记录。")

    # ---- 标注点 ----
    def _on_wave_clicked(self, t: float) -> None:
        """标注模式：左键单击把当前点设到点击处；Shift=强制 B，Ctrl=强制 A。"""
        if not self._annotate_mode():
            return
        if self.current_wf is None:
            return
        dur = float(self.current_wf.t[-1])
        t = max(0.0, min(float(t), dur))
        mods = self.wave_panel.last_click_modifiers
        if mods & SHIFT_MOD:
            which = "B"
        elif mods & CTRL_MOD:
            which = "A"
        else:
            which = self.annotate_panel.current_point()
        self.annotate_panel.set_point(which, t)
        self.status_left.setText(f"标注点 {which} = {t:.2f} s（相对记录起点）")

    def _nudge_current_point(self, delta: float) -> None:
        """微调当前标注点 ±delta 秒。"""
        if not self._annotate_mode() or self.current is None:
            return
        which = self.annotate_panel.current_point()
        self.annotate_panel.nudge(which, delta)
        val = self.annotate_panel.point(which)
        self.status_left.setText(
            f"标注点 {which} → {val:.2f} s（相对记录起点）" if val is not None else "标注点未设置")

    def _on_anno_draft_changed(self) -> None:
        self._update_annotation_graphics()

    def _update_annotation_graphics(self) -> None:
        if not self._annotate_mode():
            self.wave_panel.clear_annotation()
            return
        panel = self.annotate_panel
        self.wave_panel.set_annotation(panel.point("A"), panel.point("B"),
                                       panel.derived_window())

    def _load_annotation_for_current(self) -> None:
        """切记录时自动载入该记录已有标注。"""
        rec = self.current
        ann = (self.anno_store.latest_for(self._anno_key(rec))
               if rec is not None else None)
        dur = None
        if self.current_wf is not None:
            try:
                dur = float(self.current_wf.t[-1])
            except Exception:  # noqa: BLE001
                dur = None
        self.annotate_panel.set_context(dur, self.current_s_pick)
        self.annotate_panel.load_annotation(ann)

    # ---- 撤销栈 ----
    def _on_anno_will_change(self, tag: str) -> None:
        self._push_undo(tag)

    def _push_undo(self, tag: str) -> None:
        rec = self.current
        if rec is None:
            return
        # ⚠ 撤销栈的键与标注库一致（长血缘 record_id），别用 catalog 的短 id
        key = self._anno_key(rec)
        stack = self._anno_undo.setdefault(key, [])
        if stack and stack[-1]["tag"] == tag and tag in _ANNO_COALESCE_TAGS:
            return           # 同类连续改动合并成一步（保留最早的快照）
        stack.append({
            "tag": tag,
            "draft": self.annotate_panel.snapshot(),
            "stored": self.anno_store.latest_for(key),
        })
        if len(stack) > 200:
            stack.pop(0)

    @staticmethod
    def _same_annotation(a, b) -> bool:
        """两条标注是否**完全**一样（排除时间戳/id）。

        ⚠ 必须全字段比：只比一部分的话，改了「记录级质量 / 拆分置信度 / 派生窗」
        之后按 Ctrl+Z，库不会回滚 ⇒ 面板草稿和库里对不上。
        """
        if a is None or b is None:
            return a is None and b is None

        def _f(v):
            return None if v is None else round(float(v), 6)

        return (a.label_type == b.label_type
                and _f(a.t_fast) == _f(b.t_fast)
                and _f(a.t_slow) == _f(b.t_slow)
                and _f(a.win_start) == _f(b.win_start)
                and _f(a.win_end) == _f(b.win_end)
                and a.decision == b.decision
                and _f(a.confidence) == _f(b.confidence)
                and (a.quality_label or "") == (b.quality_label or "")
                and _f(a.split_confidence) == _f(b.split_confidence)
                and (a.note or "") == (b.note or "")
                and bool(a.null_flag) == bool(b.null_flag))

    # ---- 保存 / 清除 / 撤销 ----
    def _save_annotation(self) -> None:
        rec = self.current
        if rec is None:
            self.status_left.setText("先选一条记录再保存标注")
            return
        self._push_undo("save")
        ann = self.annotate_panel.current_annotation(rec.id, annotator=self.cfg.reviewer)
        self._fill_annotation_record(ann, rec)
        try:
            self.anno_store.add(ann)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "保存标注失败", str(exc))
            return
        key = self._anno_key(rec)
        self._anno_ids.add(key)
        self.annotate_panel.mark_saved(True)
        self._update_row_annotation(rec)
        win = ("" if ann.win_start is None
               else f" · 派生窗 {ann.win_start:.2f}–{ann.win_end:.2f} s")
        quality = f" · 质量 {ann.quality_label}" if ann.quality_label else ""
        self.status_left.setText(
            f"已保存标注 {ann.record_id} · {ann.label_type}{win}{quality} · "
            f"标注人 {ann.annotator}")

    def _anno_key(self, rec) -> str:
        """标注行与查询用的 ``record_id``（长血缘目录名，如 ``real_std_m95|p1+2|BAS|…``）。"""
        sac = ""
        paths = getattr(rec, "paths", None) or {}
        for comp in ("e", "n", "z"):
            raw = paths.get(comp) or paths.get(comp.upper())
            if raw:
                sac = str(raw)
                break
        base = getattr(rec, "basename", "") or getattr(rec, "event", "") or ""
        lineage = (infer_lineage_dir(sac) if sac
                   else (getattr(rec, "lineage", "") or "single"))
        period = ((infer_period(sac) if sac else "")
                  or getattr(rec, "period", "") or "")
        return canonical_record_id(lineage, period,
                                   getattr(rec, "station", "") or "", base)

    def _fill_annotation_record(self, ann, rec) -> None:
        """把记录侧字段（血缘/期次/台站/事件/SAC 路径/S 拾取）补进标注行。

        时间一律相对文件起点；lineage 用**长目录名**（``real_std_m95``），
        扫子目录时也能填，不再出现 ``na|na|...``。
        """
        sac = ""
        paths = getattr(rec, "paths", None) or {}
        for comp in ("e", "n", "z"):
            raw = paths.get(comp) or paths.get(comp.upper())
            if raw:
                sac = str(raw)
                break
        base = getattr(rec, "basename", "") or getattr(rec, "event", "") or ""
        station = getattr(rec, "station", "") or ""
        lineage = infer_lineage_dir(sac) if sac else "single"
        period = infer_period(sac) if sac else ""
        if not period:
            period = getattr(rec, "period", "") or ""
        ann.sac_path = sac
        ann.lineage = lineage
        ann.period = period or "na"
        ann.station = station
        ann.basename = base
        ann.event = getattr(rec, "event", "") or base
        ann.s_pick = (None if getattr(rec, "s_pick", None) is None
                      else float(rec.s_pick))
        ann.record_id = canonical_record_id(lineage, period, station, base)

    def _clear_annotation(self) -> None:
        rec = self.current
        if rec is None:
            return
        self._push_undo("clear")
        try:
            self.anno_store.clear(self._anno_key(rec), annotator=self.cfg.reviewer)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "清除标注失败", str(exc))
            return
        self._anno_ids.discard(self._anno_key(rec))
        self.annotate_panel.load_annotation(None)
        self._update_row_annotation(rec)
        self.status_left.setText(f"已清除标注 {rec.id}")

    def _undo_annotation(self) -> None:
        rec = self.current
        if rec is None:
            return
        stack = self._anno_undo.get(self._anno_key(rec)) or []
        if not stack:
            self.status_left.setText("没有可撤销的标注操作")
            return
        snap = stack.pop()
        stored = snap.get("stored")
        key = self._anno_key(rec)
        cur = self.anno_store.latest_for(key)
        if not self._same_annotation(stored, cur):
            try:
                if stored is None:
                    self.anno_store.clear(key, annotator=self.cfg.reviewer)
                else:
                    stored.id = None
                    stored.updated_at = ""
                    self.anno_store.add(stored)
            except Exception:  # noqa: BLE001
                LOG.exception("撤销标注（回滚库）失败")
        if stored is None:
            self._anno_ids.discard(key)
        else:
            self._anno_ids.add(key)
        self.annotate_panel.restore(snap.get("draft") or {})
        self.annotate_panel.mark_saved(stored is not None)
        self._update_row_annotation(rec)
        self.status_left.setText("已撤销一步标注操作")

    def _update_row_annotation(self, rec) -> None:
        """刷新该记录行「标注」列的 ✓/—（键用长血缘 record_id，行用短 id 定位）。"""
        record_id = rec.id
        row = getattr(self, "_row_index", {}).get(record_id)
        if row is None:
            # 兜底：行索引还没建（单条 SAC 直接插入时）⇒ 线性找一次
            for i, rid in enumerate(getattr(self, "_row_ids", []) or []):
                if rid == record_id:
                    row = i
                    break
        if row is None:
            return
        item = self.table.item(row, 9)
        if item is None:
            item = QTableWidgetItem("")
            self.table.setItem(row, 9, item)
        item.setText("✓" if self._anno_key(rec) in self._anno_ids else "—")
        item.setTextAlignment(Qt.AlignCenter)

    # ---- 打开单条 SAC（只读） ----
    def open_single_sac(self) -> None:
        """菜单：打开单条 SAC（只读）。"""
        roots = list(getattr(self.cfg, "data_roots", []) or [])
        start = str(roots[0]) if roots else "/mnt/wdblue3t/cut_m95"
        path, _ = QFileDialog.getOpenFileName(
            self, "打开单条 SAC", start, "SAC (*.e *.n *.z);;All files (*)")
        if not path:
            return
        rec = self.load_single_sac(path)
        if rec is not None:
            self.status_left.setText(f"已打开单条 SAC：{rec.id}")

    def load_single_sac(self, path: str | Path) -> Record | None:
        """把单条 SAC 变成一条 Record 塞进 rec_by_id / 表格（只读）。

        record_id = single|<na>|<STA>|<basename>
        同级同名 .e/.n/.z 一起挂上；S 拾取取头段 t5 → t0 → t6。
        """
        p = Path(path)
        if not p.exists():
            self.status_left.setText(f"文件不存在：{p}")
            return None
        base = p.with_suffix("") if p.suffix.lower() in (".e", ".n", ".z") else p
        paths: dict[str, Path] = {}
        for c in ("e", "n", "z"):
            cand = base.with_suffix("." + c)
            if cand.exists():
                paths[c] = cand
        if not paths:
            paths = {p.suffix.lower().lstrip(".") or "e": p}
        hdr: dict = {}
        try:
            hdr = read_header_fast(next(iter(paths.values())))
        except Exception as exc:  # noqa: BLE001
            LOG.warning("读 SAC 头段失败 %s: %s", p, exc)
        parts = base.name.split(".")
        if len(parts) >= 2:
            station = parts[-1]
            event = ".".join(parts[:-1])
        else:
            station = (str(hdr.get("kstnm") or "na")).strip() or "na"
            event = base.name
        s_pick = None
        try:
            s_pick = guess_s_pick(hdr)
        except Exception:  # noqa: BLE001
            s_pick = None
        meta = {k: hdr.get(k) for k in ("delta", "npts", "b", "e", "t0", "t5", "t6",
                                        "stla", "stlo", "stel", "knetwk", "kstnm")
                if hdr.get(k) is not None}
        rec = Record(
            id=f"single|na|{station}|{base.name}",
            station=station,
            basename=base.name,
            paths=paths,
            event=event,
            lineage="single",
            period="na",
            s_pick=s_pick,
            meta=meta,
            source=str(p),
        )
        if rec.id not in self.rec_by_id:
            self.rec_by_id[rec.id] = rec
            self.records.append(rec)
            self._append_row(rec)
            self._apply_filter()
        self._select_record_by_id(rec.id)
        return rec

    def _select_record_by_id(self, record_id: str) -> None:
        try:
            row = self._row_ids.index(record_id)
        except ValueError:
            return
        self.table.selectRow(row)
        rec = self.rec_by_id.get(record_id)
        if rec is not None and rec is not self.current:
            self.select_record(rec)

    # ---- 导出标注表 ----
    def export_annotation_table(self, scoped: bool = False) -> None:
        """菜单：导出标注表（CSV / TSV）；``scoped=True`` 只导当前记录所在目录。"""
        name = "annotations_dir.csv" if scoped else "annotations.csv"
        default = str(Path(self.cfg.db_path).with_name(name))
        path, filt = QFileDialog.getSaveFileName(
            self, "导出标注表", default, "CSV (*.csv);;TSV (*.tsv)")
        if not path:
            return
        low = (filt or "").lower()
        fmt = "tsv" if (".tsv" in low or path.lower().endswith(".tsv")) else "csv"
        try:
            if scoped:
                n = self.export_annotation_dir(path, fmt=fmt)
            else:
                n = self.export_annotation_rows(path, fmt=fmt)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "导出失败", str(exc))
            return
        QMessageBox.information(self, "导出完成", f"已导出 {n} 条标注 → {path}")

    def export_annotation_dir(self, path: str | Path, fmt: str = "csv") -> int:
        """只导「当前记录所在目录」下的标注（同台站 × 同血缘 × 同期次）。"""
        rec = self.current
        if rec is None:
            return 0
        sac = ""
        for comp, raw in (getattr(rec, "paths", None) or {}).items():
            if comp.lower() == "e" and raw:
                sac = str(raw)
                break
        if not sac:
            return 0
        prefix = str(Path(sac).parent)
        # ⚠ 别用 startswith：/…/BAS 会把 /…/BAS-2 也算进来 ⇒ 改成「父目录相等」
        rows = [r for r in self.anno_store.export_rows()
                if str(Path(str(r.get("sac_path") or "")).parent) == prefix]
        return write_table(rows, path, fmt=fmt)

    def export_annotation_rows(self, path: str | Path, fmt: str = "csv",
                               record_id: str | None = None) -> int:
        """导出标注表（无弹窗核心实现）；返回写出的行数。

        表头 = ``annotations`` 表列（v2 契约 §2），只导未清除的最新标注。
        """
        return self.anno_store.export_csv(path, record_id=record_id, fmt=fmt)

    # ==================================================================
    # 频带 / 内核
    # ==================================================================
    def _current_band(self) -> tuple[float, float]:
        data = self.band_combo.currentData()
        return tuple(data) if data else (1.0, 8.0)

    def _on_band_changed(self) -> None:
        self._schedule_config_save()
        if self.current is not None:
            self._redraw_waveforms()
            self._schedule_auto_measure()

    def _refresh_engines(self) -> None:
        self.engine_combo.clear()
        infos = all_engines()
        for info in infos:
            label = f"{info['name']}"
            if not info["available"]:
                label += "（不可用）"
            self.engine_combo.addItem(label, info["id"])
            if not info["available"]:
                idx = self.engine_combo.count() - 1
                self.engine_combo.model().item(idx).setEnabled(False)
        # 默认：MFAST 可用则 MFAST，否则 EV
        default = "mfast" if any(i["id"] == "mfast" and i["available"] for i in infos) else "ev_fast"
        idx = self.engine_combo.findData(default)
        if idx >= 0:
            self.engine_combo.setCurrentIndex(idx)
        self._update_engine_status()

    def _current_engine_id(self) -> str:
        return self.engine_combo.currentData() or "ev_fast"

    def _update_engine_status(self) -> None:
        parts = []
        for info in all_engines():
            mark = "✓" if info["available"] else "✗"
            parts.append(f"{mark} {info['id']}")
        self.status_right.setText("内核: " + "  ".join(parts))

    # ==================================================================
    # 测量
    # ==================================================================
    def _schedule_auto_measure(self, delay_ms: int = 350) -> None:
        """窗/频带变化后去抖触发自动 EV 预览；测量进行中则记下待补测。"""
        if not self.auto_ev_check.isChecked() or self.current is None:
            return
        if self._measure_thread is not None and self._measure_thread.isRunning():
            self._auto_pending = True      # 结束后按新记录/新窗补测
            return
        if getattr(self, "_auto_timer", None) is not None:
            self._auto_timer.start(max(0, int(delay_ms)))

    def toggle_auto_preview(self) -> None:
        if not self.auto_ev_check.isChecked() and getattr(self, "_auto_timer", None):
            self._auto_timer.stop()

    def _show_history_mfast(self, rec: Record, wf) -> int:
        """把盘上 ``.res`` 里的历史 MFAST 结果直接摆到界面上（不重跑）。

        返回摆出来的条数（0 = 没有历史结果，退回自动 EV 预览）。
        """
        self._history_record_id = None
        root = getattr(self.cfg, "mfast_root", None)
        if not root:
            return 0
        resel_root = getattr(self.cfg, "mfast_resel_root", None)
        try:
            rows = find_history_rows(root, rec.lineage, rec.station, rec.event,
                                     resel_root=resel_root)
            if not rows:
                return 0
            hist = build_history(wf, rows)
        except Exception:  # noqa: BLE001 — 历史结果读失败不该挡住看图
            LOG.exception("读取历史 MFAST 结果失败：%s", rec.event)
            return 0
        if not hist:
            return 0
        base = [m for m in self._latest_by_record.get(rec.id, []) if m.mode != "history"]
        self._latest_by_record[rec.id] = hist + base
        self._history_record_id = rec.id
        self._show_measurements(self._latest_by_record[rec.id])
        self.status_left.setText(summarize_history(rows))
        self.measure_hint.setText(
            "已显示历史 MFAST 结果（生产口径 snrmax=2，读自盘上结果、未重跑）："
            "橙色虚线带 = MFAST 自选窗；Ctrl+M 可用当前窗重算一次作对照。")
        return len(hist)

    def _auto_measure(self, force: bool = False) -> None:
        """选中记录/换频带后自动跑一次**快速 EV**，让用户立刻看到波形与质点运动。

        注意：这里与工具栏选中的内核无关——MFAST 可能几秒/条，不适合每次选中都跑；
        MFAST 只在用户按「测量」时执行。
        """
        if self.current is None or self.current_wf is None:
            return
        if not self.auto_ev_check.isChecked():
            return
        # 已经有历史 MFAST 结果时不自动跑 EV —— 否则「快速预览」会把 MFAST 结果顶掉，
        # 审核时反而看不到真结果（要 EV 预览就手动按「测量」并选 EV）
        if self._history_record_id == self.current.id:
            return
        self.run_measure(engine_id="ev_fast")

    def run_measure(self, engine_id: str | None = None) -> None:
        if self._measure_thread is not None and self._measure_thread.isRunning():
            self.status_left.setText("上一次测量还在运行…（结束后自动补测当前记录）")
            self._auto_pending = True      # 别把这次请求丢掉 —— 结束后补测
            return
        rec = self.current
        wf = self.current_wf
        if rec is None or wf is None:
            self.status_left.setText("先选择一条记录")
            return
        engine_id = engine_id or self._current_engine_id()
        try:
            engine = get_engine(engine_id, config=self.cfg)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "内核不可用", f"{engine_id}: {exc}")
            return
        if engine is None:
            QMessageBox.warning(self, "内核不可用", f"未知内核: {engine_id}")
            return
        ok, why = engine.available()
        if not ok:
            QMessageBox.warning(self, "内核不可用", f"{engine.name}: {why}")
            return
        start, end = self.wave_panel.get_window()
        req = MeasureRequest(
            waveform=wf, window=(start, end), band=self._current_band(),
            tlag_max=float(self.tlag_spin.value()),
            options={"s_pick": getattr(self, "current_s_pick", None),
                     "station": rec.station, "event": rec.event},
        )
        self.measure_btn.setEnabled(False)
        self.measure_btn.setText("测量中…")
        self.status_left.setText(f"{engine.name} 测量中（窗 {start:.2f}–{end:.2f} s）…")
        th = MeasureThread(engine, req, rec.id, self)
        th.progress.connect(lambda msg, frac: self.status_left.setText(
            f"{engine.name}: {msg} ({frac * 100:.0f}%)"))
        th.ok.connect(self._on_measure_ok)
        th.failed.connect(self._on_measure_failed)
        th.finished.connect(self._on_measure_finished)
        th.finished.connect(th.deleteLater)
        self._measure_thread = th
        th.start()

    def _on_measure_finished(self) -> None:
        self._measure_thread = None
        self.measure_btn.setEnabled(True)
        self.measure_btn.setText("测量")
        self._maybe_auto_measure()

    def _maybe_auto_measure(self) -> None:
        """测量线程结束后补测。

        两种被丢掉的请求在这里补回来：
        1) 测量进行中换了记录 → 新记录一条测量都没有（右侧页签全空）；
        2) 测量进行中改了窗 → 显示的是旧窗的快/慢波。
        """
        pending = self._auto_pending
        self._auto_pending = False
        if self.current is None or self.current_wf is None:
            return
        if not self.auto_ev_check.isChecked():
            return
        if not pending and self.current.id in self._latest_by_record:
            return
        QTimer.singleShot(0, self._auto_measure)

    def _on_measure_failed(self, record_id: str, msg: str) -> None:
        self.status_left.setText(f"测量失败：{msg.splitlines()[0]}")
        self.measure_hint.setText(f"测量失败：{msg.splitlines()[0]}")

    def _on_measure_ok(self, record_id: str, rows: list) -> None:
        rec = self.rec_by_id.get(record_id)
        try:
            self.store.add_measurements(record_id, rows)
        except Exception:  # noqa: BLE001
            LOG.exception("测量入库失败")
        merged = self._merge_rows(record_id, rows)
        if rec is None or self.current is None or rec.id != self.current.id:
            self.status_left.setText(
                f"（{rec.station if rec else record_id} 的测量已完成，正在补测当前记录）")
            return
        self._show_measurements(merged)
        ok_rows = [m for m in merged if m.is_ok and m.phi_deg is not None]
        if ok_rows:
            # 与面板/表格同口径：报生产重选规则挑出来的那一条（见 _pick_active）
            m = self._pick_active(merged) or ok_rows[-1]
            self.status_left.setText(
                f"完成：{m.engine} {m.variant or m.mode}  φ={m.phi_deg:.1f}°  "
                f"δt={m.dt_s * 1000:.0f} ms  ({m.runtime_s:.2f} s)")
        else:
            self.status_left.setText(f"完成：{rows[0].status} — {rows[0].note[:120]}")

    def _merge_rows(self, record_id: str, rows: list) -> list:
        """同一记录的多内核测量合并保留。

        规则（v0.11.7 修）：**按「测量批次」整批替换**，而不是按单行 key 替换。
        MFAST 一条记录会出多行（多滤波带），其中可能两条同评级（如两条 ACl）——
        旧实现用 (engine, variant, mode, grade) 做 key，后一行会把前一行吃掉，
        实测丢了 ACl φ=−7.0°（生产表那条），只剩 −8.0°。
        ⇒ 新批次若含成功行，清掉旧批次里同 (engine, variant, mode) 的所有行；
          新批次全失败时保留旧行（MFAST 失败不至于把之前成功的 EV 结果冲掉）。
        """
        old = list(self._latest_by_record.get(record_id, []))
        batch = {(m.engine, m.variant or "", m.mode or "") for m in rows}
        if any(m.is_ok for m in rows):
            kept = [m for m in old
                    if (m.engine, m.variant or "", m.mode or "") not in batch]
        else:
            kept = old
        out = sorted(kept + list(rows), key=lambda m: (m.created_at or ""))
        self._latest_by_record[record_id] = out
        return out

    _GRADE_ORDER_UI = {"A": 0, "B": 1, "C": 2, "D": 3, "N": 9}

    def _pick_active(self, rows: list):
        """挑一条来画图／报数：按**生产重选规则**挑（A/B 优先 → SNR 最大 → |Dfast| 最小），
        再按时间取最新。

        为什么不能「取最新」：MFAST 一条记录会出多个滤波带（如 1–5 Hz 得 ACl φ=−7.0°、
        0.8–6 Hz 得 ACl φ=−8.0°），生产表里的那一行是**重选后**的（优先 AB、同级取 SNR 最大）。
        若按时间取最新，面板会显示 −8.0° 而表格显示 −7.0° —— 审核人一眼就以为对不上表。
        """
        if not rows:
            return None

        def rank(m):
            q = m.quality or {}
            # ⚠ 历史 .res 行的 quality 里可能没有 dfast_deg ⇒ 回退用 dphi（老口径）
            raw_d = q.get("dfast_deg")
            if raw_d is None:
                raw_d = q.get("dphi")
            try:
                dfast = float(raw_d) if raw_d is not None else None
            except (TypeError, ValueError):
                dfast = None
            # 用 core 的共享排序键（生产重选规则：A/B 同级 → SNR 最大 → |Dfast| 最小）
            # ⚠ 缺 |Dfast| 时当成"最差"（999°），core 的默认值 0 会被当成"最好"
            is_ab, snr, neg_dfast = mfast_row_rank({
                "grade": m.grade or "",
                "snr": q.get("snr"),
                "dfast_deg": 999.0 if dfast is None else abs(dfast),
            })
            has_fs = 1 if (m.artifacts or {}).get("fast") is not None else 0
            return (is_ab, snr, neg_dfast, has_fs, m.created_at or "")

        return max(rows, key=rank)

    def _show_measurements(self, rows: list) -> None:
        self.result_panel.set_measurements(rows)
        active = self._pick_active(rows)
        self.result_panel.set_active(active)
        self._show_mfast_windows(active)

    def _show_mfast_windows(self, meas) -> None:
        """把 MFAST 自选窗画到波形上（历史 tsv 没有窗信息 ⇒ 清空）。"""
        wins = []
        if meas is not None and getattr(meas, "artifacts", None):
            wins = meas.artifacts.get("mfast_windows") or []
        # 画的是**当前选中那条**测量的 MFAST 自选窗（不是"第一条带窗的"）
        if not wins and meas is None:
            self.wave_panel.clear_mfast_windows()
            return
        self.wave_panel.set_mfast_windows(wins)
        if wins:
            # 同一个「窗」提示要和面板显示的那条测量一致：按窗位置挑最接近的那条
            win = getattr(meas, "window", None) or (None, None)
            w = wins[0]
            if win[0] is not None:
                w = min(wins, key=lambda x: abs(float(x["wbeg"]) - float(win[0]))
                        + abs(float(x["wend"]) - float(win[1])))
            band = f"{w.get('band_lo'):g}–{w.get('band_hi'):g} Hz" if w.get("band_lo") else "?"
            self.measure_hint.setText(
                f"MFAST 自选窗（{band}）：{w['wbeg']:.2f}–{w['wend']:.2f} s"
                f"（φ={w.get('phi', float('nan')):.1f}° δt={w.get('dt_s', 0) * 1000:.0f} ms）"
                f"；共 {len(wins)} 个滤波带（生产重选取 ACl/SNR 最大那条）")

    # ==================================================================
    # 判定
    # ==================================================================
    def set_decision(self, decision: str) -> None:
        rec = self.current
        if rec is None:
            self.status_left.setText("先选择一条记录")
            return
        try:
            review = self.store.set_review(rec.id, decision,
                                           comment=self.comment_edit.text().strip(),
                                           reviewer=self.cfg.reviewer)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        self.reviews[rec.id] = review
        self._update_row_decision(rec.id)
        self._refresh_stats()
        self.status_left.setText(f"{rec.station} {rec.event} → {DECISION_LABELS.get(decision, decision)}")
        if self.auto_next_check.isChecked() and decision in (DECISION_PASS, DECISION_FAIL):
            self.move_record(1, next_pending=True)

    def _update_row_decision(self, record_id: str) -> None:
        try:
            row = self._row_ids.index(record_id)
        except ValueError:
            return
        review = self.reviews.get(record_id)
        decision = review.decision if review else DECISION_PENDING
        item = self.table.item(row, 8)
        if item is not None:
            item.setText(DECISION_LABELS.get(decision, decision))
            item.setForeground(QColor(self._decision_color(decision)))

    def move_record(self, step: int, next_pending: bool = False) -> None:
        if not self._row_ids:
            return
        row = self.table.currentRow()
        if row < 0:
            row = 0
        n = len(self._row_ids)
        for _ in range(n):
            row = (row + step) % n
            # ⚠ 跳过被过滤/去重隐藏的行：不然 ←/→ 会切到表格里看不见的记录
            if self.table.isRowHidden(row):
                continue
            if not next_pending:
                break
            rec = self.rec_by_id.get(self._row_ids[row])
            if rec is not None and rec.id not in self.reviews:
                break
        else:
            return          # 一条可见行都没有 ⇒ 不动
        self.table.selectRow(row)

    # ==================================================================
    # 统计 / 导出 / 关闭
    # ==================================================================
    def _refresh_stats(self, shown: int | None = None) -> None:
        total = len(self.records)
        if shown is None:
            shown = sum(1 for r in range(self.table.rowCount()) if not self.table.isRowHidden(r))
        counts = {d: 0 for d in (DECISION_PASS, DECISION_FAIL, DECISION_FLAG, DECISION_PENDING)}
        for rec in self.records:
            review = self.reviews.get(rec.id)
            counts[review.decision if review else DECISION_PENDING] += 1
        # 紧凑格式（完整版进 tooltip）：这一行原来有 160+ 字符，会把窗口最小宽度顶死
        text = f"共 {total} · 显示 {shown}"
        if self.dedupe_check.isChecked():
            text += f"（去重 {getattr(self, '_facet_group_count', 0)} 事件）"
        text += (f" · 合格 {counts[DECISION_PASS]} · 不合格 {counts[DECISION_FAIL]} · "
                 f"待复核 {counts[DECISION_FLAG]} · 未判 {counts[DECISION_PENDING]}")
        gc = getattr(self, "_facet_grades", {})
        if gc:
            text += " | " + " ".join(f"{g}{n}" for g, n in sorted(gc.items()))
        if self.queue_items:
            groups = len({it.group_key for it in self.queue_items})
            text += f" | 队列 {len(self.queue_items)}/{groups}"
        done = counts[DECISION_PASS] + counts[DECISION_FAIL] + counts[DECISION_FLAG]
        text += f" | 已判 {done}/{total}"
        rc = getattr(self, "_facet_reasons", {})
        if rc:
            _short = {"snr_gate": "SNR", "grader_crash": "崩", "pre_reject": "拒"}
            text += " | 无评级 " + " ".join(
                f"{_short.get(k, k)}{v}" for k, v in sorted(rc.items()))
        self.stats_label.setText(text)
        self.stats_label.setToolTip(text)

    # ==================================================================
    # 设置持久化（配置自动保存）
    # ==================================================================
    def _collect_settings(self) -> None:
        """把界面上**要记住**的设置收集进 cfg（不碰路径类设置）。"""
        band = self.band_combo.currentData()
        if band:
            self.cfg.default_band = (float(band[0]), float(band[1]))
        self.cfg.tlag_max = float(self.tlag_spin.value())
        kind = self.dataset_combo.currentData()
        if kind in ("demo", "config"):
            self.cfg.last_dataset = kind
        # 注意：**不要**在这里把「当前窗」写进 default_window_pre/post。
        # 那会让默认窗随每次拖动/标注漂移（用户配置被改脏过一次：
        # default_window_pre 变成 0.0、post 变成 1.24）。要改默认窗请用
        # 菜单「视图 → 把当前窗设为默认窗」（显式动作）。

    def _save_config(self, silent: bool = True) -> Path | None:
        """写 ~/.config/swsstudio/config.json（坏文件不会阻塞启动）。"""
        try:
            self._collect_settings()
            path = self.cfg.save()
        except Exception as exc:  # noqa: BLE001
            LOG.exception("保存配置失败")
            if not silent:
                QMessageBox.warning(self, "保存失败", str(exc))
            return None
        if not silent:
            self.status_left.setText(f"已保存配置 → {path}")
        return path

    def _schedule_config_save(self, delay_ms: int = 1500) -> None:
        """改设置后延迟保存（连续拖动不会写很多次）。"""
        QTimer.singleShot(delay_ms, lambda: self._save_config(silent=True))

    # ==================================================================
    # 主题
    # ==================================================================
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

    # ==================================================================
    # 导出当前视图
    # ==================================================================
    def export_view_csv(self) -> None:
        """导出**当前视图**（过滤 + 去重后可见的行）为 CSV。

        与「导出审查 CSV」的区别：那个导的是数据库里**全部**记录+判定，
        这个只导**当前看到**的那些（人眼这一轮真正要过的那批）。
        """
        default = str(Path(self.cfg.db_path).with_name("view_export.csv"))
        path, _ = QFileDialog.getSaveFileName(self, "导出当前视图 CSV", default, "CSV (*.csv)")
        if not path:
            return
        cols = ["record_id", "station", "event", "period", "lineage", "s_pick",
                "mfast_grade", "mfast_phi_deg", "mfast_dt_s", "nograde_reason",
                "decision", "comment", "measure_engine", "measure_status",
                "measure_phi_deg", "measure_dt_s", "measure_window_s",
                "measure_band_hz", "measure_runtime_s"]
        n = 0
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=cols)
                writer.writeheader()
                for row in range(self.table.rowCount()):
                    if self.table.isRowHidden(row):
                        continue
                    rid = self._row_ids[row]
                    rec = self.rec_by_id.get(rid)
                    if rec is None:
                        continue
                    review = self.reviews.get(rid)
                    best = self.best_mfast(rec)
                    meas = self._pick_active(self._latest_by_record.get(rid, []))
                    writer.writerow({
                        "record_id": rid,
                        "station": rec.station,
                        "event": rec.event,
                        "period": rec.period or "",
                        "lineage": rec.lineage or "",
                        "s_pick": "" if rec.s_pick is None else f"{rec.s_pick:.3f}",
                        "mfast_grade": (best.get("grade") or "") if best else "",
                        "mfast_phi_deg": (f"{float(best.get('phi_deg', 0)):.2f}"
                                          if best and best.get("phi_deg") is not None else ""),
                        "mfast_dt_s": (f"{float(best.get('dt_s', 0)):.4f}"
                                       if best and best.get("dt_s") is not None else ""),
                        "nograde_reason": self._nograde_reason(rec),
                        "decision": (review.decision if review else DECISION_PENDING),
                        "comment": (review.comment if review else ""),
                        "measure_engine": (meas.engine if meas else ""),
                        "measure_status": (meas.status if meas else ""),
                        "measure_phi_deg": (f"{meas.phi_deg:.2f}"
                                            if meas and meas.phi_deg is not None else ""),
                        "measure_dt_s": (f"{meas.dt_s:.4f}"
                                         if meas and meas.dt_s is not None else ""),
                        "measure_window_s": (f"{meas.window[0]:.2f},{meas.window[1]:.2f}"
                                             if meas else ""),
                        "measure_band_hz": (f"{meas.band[0]:g},{meas.band[1]:g}"
                                            if meas else ""),
                        "measure_runtime_s": (f"{meas.runtime_s:.2f}" if meas else ""),
                    })
                    n += 1
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "导出失败", str(exc))
            return
        self.status_left.setText(f"已导出当前视图 {n} 条 → {path}")

    def export_csv(self) -> None:
        default = str(Path(self.cfg.db_path).with_name("review_export.csv"))
        path, _ = QFileDialog.getSaveFileName(self, "导出审查 CSV", default, "CSV (*.csv)")
        if not path:
            return
        try:
            n = self.store.export_csv(path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "导出失败", str(exc))
            return
        self.status_left.setText(f"已导出 {n} 条记录 → {path}")

    # ==================================================================
    # 核验队列（外部 TSV）
    # ==================================================================
    def load_queue_tsv(self) -> None:
        """载入人眼核验优先队列 TSV，并按 record_id 对到当前扫描结果上。"""
        start = Path("/home/ljl/dsh/dsh_workflow/results/mfast_review")
        path, _ = QFileDialog.getOpenFileName(
            self, "载入核验队列 TSV", str(start), "TSV (*.tsv);;All files (*)")
        if not path:
            return
        self.apply_queue(path)

    def _resolve_queue_items(self, items: list) -> list:
        """把队列行对到**扫描到的记录 id**（核心实现见 ``core.queue.resolve_to_records``）。"""
        return resolve_to_records(items, self.records)

    def apply_queue(self, path: str) -> int:
        """载入队列 TSV 并对到当前扫描结果；返回对上的条数。"""
        try:
            items = load_queue(path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "载入失败", str(exc))
            return 0
        items = self._resolve_queue_items(items)
        self.queue_items = items
        self.queue_path = path
        self.cfg.last_queue_path = path
        self._schedule_config_save()
        self._queue_ids = {it.record_id for it in items}
        self._queue_priority_ids = {it.record_id for it in items if it.is_priority}
        # 队列文件没有 _queue 列时，这个勾选框会把全部行筛掉（显示 0 条）——直接禁用并说清楚
        if self._queue_priority_ids:
            self.queue_priority_check.setEnabled(True)
            self.queue_priority_check.setToolTip(
                f"只显示 _queue=QUEUE 的 {len(self._queue_priority_ids)} 条（优先队列）")
        else:
            if self.queue_priority_check.isChecked():
                self.queue_priority_check.setChecked(False)
            self.queue_priority_check.setEnabled(False)
            self.queue_priority_check.setToolTip(
                "这个队列文件没有 _queue 列（无优先标记），不能按优先队列筛选")
        self.act_queue_only.setEnabled(True)
        # 对上的条数
        hit = sum(1 for it in items if it.record_id in self.rec_by_id)
        # 同组（同一事件的其它血缘）信息 → tooltip 便于人眼判断「三份是否一致」
        by_id = {it.record_id: it for it in items}
        by_group: dict[tuple[str, str, str], list] = {}
        for it in items:
            by_group.setdefault(it.group_key, []).append(it)
        # 8341 行逐个 setToolTip ⇒ 关掉刷新，最后统一开（否则一行一次重绘）
        self.table.setUpdatesEnabled(False)
        try:
            for row, rid in enumerate(self._row_ids):
                item = self.table.item(row, 0)
                if item is None:
                    continue
                q = by_id.get(rid)
                if q is None:
                    item.setToolTip("")
                    continue
                bits = []
                for key in ("phi_cluster", "dt_cluster", "mfast_phi", "mfast_dt",
                            "_flags", "_priority"):
                    if q.row.get(key):
                        bits.append(f"{key}={q.row[key]}")
                if not bits:
                    # 审核表（如 review_index.tsv）列名不同 ⇒ 退到通用字段
                    for key, label in (("grade", "评级"), ("phi_deg", "φ"), ("dt_s", "δt"),
                                       ("phi_err_deg", "φ误差"), ("dt_err_s", "δt误差"),
                                       ("snr", "SNR"), ("anginc_deg", "入射角"),
                                       ("panel_match", "拼版"), ("page", "页"),
                                       ("status", "状态"), ("seg", "段")):
                        if q.row.get(key):
                            bits.append(f"{label}={q.row[key]}")
                siblings = by_group.get(q.group_key, [])
                if len(siblings) > 1:
                    phis = [f"{s.lineage}:φ{s.row.get('phi_cluster', '') or s.row.get('phi_deg', '')}"
                            f"/dt{s.row.get('dt_cluster', '') or s.row.get('dt_s', '')}"
                            for s in siblings]
                    bits.append(f"同事件 {len(siblings)} 条血缘: " + ",".join(phis))
                item.setToolTip("队列：" + "  ".join(bits))
        finally:
            self.table.setUpdatesEnabled(True)
        self._apply_filter()
        self._refresh_stats()
        self.status_left.setText(
            f"已载入核验队列 {len(items)} 条（去重后 {len(by_group)} 个事件，"
            f"对到当前数据 {hit} 条）→ {Path(path).name}")
        if hit:
            self.act_queue_only.setChecked(True)
        return hit

    def _on_queue_only_toggled(self, checked: bool) -> None:
        self._queue_only = bool(checked)
        self._apply_filter()
        self._refresh_stats()

    def export_queue_tsv(self) -> None:
        """把 GUI 判定回写为**新** TSV（填 review 列），不覆盖原件。"""
        if not self.queue_items:
            QMessageBox.information(self, "没有队列", "请先「载入核验队列 TSV…」")
            return
        default = str(Path(self.queue_path).with_name(
            Path(self.queue_path).stem + ".reviewed.tsv"))
        path, _ = QFileDialog.getSaveFileName(self, "导出核验结果 TSV", default, "TSV (*.tsv)")
        if not path:
            return
        # GUI 判定 → 队列 review 词表（与主项目一致：ok / bad / unsure）
        mapping = {DECISION_PASS: REVIEW_OK, DECISION_FAIL: REVIEW_BAD,
                   DECISION_FLAG: REVIEW_UNSURE}
        decisions: dict[str, str] = {}
        for rid, review in self.reviews.items():
            val = mapping.get(review.decision)
            if val:
                decisions[rid] = val
        try:
            filled = export_queue(self.queue_items, path, decisions)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "导出失败", str(exc))
            return
        self.status_left.setText(
            f"已导出核验结果：{len(self.queue_items)} 条（填入 review {filled} 条）→ {path}")
        self._show_apply_hint(path, filled)

    # 主项目根（dsh_workflow）—— 回填脚本在那里
    PROJECT_ROOT = "/home/ljl/dsh/dsh_workflow"

    def _show_apply_hint(self, path: str, filled: int) -> None:
        """导出后给出「回填主项目 + 重算」的命令（可一键复制）。"""
        cmd = (f"cd {self.PROJECT_ROOT} && python3 scripts/mfast_review_apply.py "
               f"--from {path} --recompute")
        box = QMessageBox(self)
        box.setWindowTitle("已导出核验结果")
        box.setIcon(QMessageBox.Information)
        box.setText(f"已导出 {filled} 条判定 →\n{path}")
        box.setInformativeText(
            "下一步：把判定回填到主项目的 review 列并重算统计。\n"
            "（回填只填空位、绝不覆盖已有判定，写前自动备份 .bak）")
        box.setDetailedText(cmd)
        copy_btn = box.addButton("复制命令", QMessageBox.ActionRole)
        box.addButton("知道了", QMessageBox.AcceptRole)
        box.exec()
        if box.clickedButton() is copy_btn:
            QApplication.clipboard().setText(cmd)
            self.status_left.setText("已复制回填命令到剪贴板")

    def show_about(self) -> None:
        QMessageBox.information(
            self, "关于 / 快捷键",
            f"{APP_NAME} {APP_VERSION}\n\n"
            "快捷键（测量模式）：\n"
            "  Space   测量\n"
            "  1 / P   合格\n"
            "  2       不合格\n"
            "  3 / U   待复核\n"
            "  ← →     上一条 / 下一条\n"
            "  W       聚焦测量窗\n"
            "  R       重置缩放\n"
            "  Ctrl+M  用 MFAST 重测当前记录\n\n"
            "快捷键（标注模式）：\n"
            "  ← →     微调当前标注点 ±0.01 s（Shift ±0.1 s）\n"
            "  Ctrl+←→ 仍然切记录\n"
            "  F       切换待标点（A 快波起跳 / B 慢波起跳）\n"
            "  Space   不触发测量\n"
            "  Ctrl+Z  撤销上一步标注操作\n"
            "  （鼠标：左键单击设点，Shift+单击强制 B，Ctrl+单击强制 A）\n\n"
            "内核：MFAST 2.2（生产链）+ 快速 EV（Silver & Chan）；"
            "可通过 ~/.config/swsstudio/engines/ 放置外部内核（ENGINES=[...]）。")
        QTimer.singleShot(0, lambda: None)

    def _stop_threads(self, timeout_ms: int = 3000) -> None:
        """关窗前把后台线程停干净。

        QThread 还活着而窗口被析构 ⇒ `QThread: Destroyed while thread is still running`
        ⇒ 进程直接 abort（退出码 134）。所以必须先 requestInterruption + wait。
        """
        for name in ("_scan_thread", "_measure_thread"):
            th = getattr(self, name, None)
            if th is None:
                continue
            try:
                th.requestInterruption()
            except Exception:  # noqa: BLE001
                pass
            try:
                if th.isRunning():
                    th.wait(timeout_ms)
            except Exception:  # noqa: BLE001
                pass
            setattr(self, name, None)

    def closeEvent(self, event) -> None:  # noqa: N802
        # ⚠ 先停线程：线程还活着而窗口被析构 ⇒ 直接 abort（退出码 134）
        self._stop_threads()
        try:
            self._save_config(silent=True)
        except Exception:  # noqa: BLE001
            pass
        try:
            self.store.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.anno_store.close()
        except Exception:  # noqa: BLE001
            pass
        # 摘掉 app 级键盘过滤器（否则会一直持有已关闭窗口）
        try:
            if _KEY_FILTER is not None:
                _KEY_FILTER.set_window(None)
                app = QApplication.instance()
                if app is not None and _KEY_FILTER_APP is app:
                    app.removeEventFilter(_KEY_FILTER)
        except Exception:  # noqa: BLE001
            pass
        super().closeEvent(event)
