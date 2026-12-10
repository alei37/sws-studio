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

import json, logging
from PySide6.QtCore import (
    QObject,
    QTimer,
    Qt,
)
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractItemView,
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
    QVBoxLayout,
    QWidget,
)
from pathlib import Path
from . import theme as T
from .record_table import COLUMNS, RecordTableView
from ..config import (
    APP_NAME,
    APP_VERSION,
    AppConfig,
    BAND_PRESETS,
    DEMO_DATA_DIR,
)
from ..core.annotation import AnnotationStore
from ..core.catalog import load_nograde_tsv
from ..core.engines import discover_external
from ..core.models import (
    DECISION_CYCLE,
    DECISION_FAIL,
    DECISION_FLAG,
    DECISION_PASS,
    Record,
)
from ..core.review_store import ReviewStore
from .widgets.annotate_panel import AnnotatePanel
from .widgets.hint_label import ElideLabel
from .widgets.result_panel import ResultPanel
from .widgets.waveform_panel import WaveformPanel
from .workers import (
    MeasureThread,
    QcThread,
    ScanThread,
)

from .mixins import (CTRL_MOD, MODE_ANNOTATE, MODE_CHECK, MODE_EV,
                     MODE_MEASURE, SHIFT_MOD, _ANNO_COALESCE_TAGS)
from .mixins.lifecycle import LifecycleMixin
from .mixins.nav import NavMixin
from .mixins.render import RenderMixin
from .mixins.records import RecordsMixin
from .mixins.measure import MeasureMixin
from .mixins.annotate import AnnotateMixin
from .mixins.check import CheckMixin
from .mixins.queue import QueueMixin
from .mixins.qc import QcMixin
from .mixins.settings import SettingsMixin
from .mixins.keys import KeysMixin
from .mixins.map import MapMixin

LOG = logging.getLogger(__name__)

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


class MainWindow(LifecycleMixin, NavMixin, RenderMixin, RecordsMixin, MeasureMixin, AnnotateMixin, CheckMixin,
               QueueMixin, SettingsMixin, KeysMixin, QcMixin, MapMixin, QMainWindow):
    def __init__(self, config: AppConfig | None = None, parent=None, dataset: str | None = None):
        super().__init__(parent)
        if config is None:
            self.cfg = AppConfig.load()
            # v0.16：snr2 已移除，旧配置里仍指向 snr2 的字段重置为 snr3；
            # 显式传入的 config（测试/realcheck）不迁移、不写用户配置。
            if self.cfg.migrate_legacy():
                try:
                    self.cfg.save()
                except OSError:
                    pass
        else:
            self.cfg = config
        self._migration_note = getattr(self.cfg, "_migration_note", "")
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
        self._pending_scans: list[tuple[list[str], str | None, str, str | None]] = []
        self._row_ids: list[str] = []                 # 与表格行平行（**只含可见行**）
        self._row_index: dict[str, int] = {}          # record_id → 行号（O(1) 定位）
        self._latest_by_record: dict[str, list] = {}
        self.queue_items: list = []          # 核验队列（外部 TSV）
        self.queue_path: str = ""
        self._queue_ids: set[str] = set()
        self._queue_priority_ids: set[str] = set()
        self._queue_only = False
        # v0.15 批量体检：结果、摘要、对话框单例（跨扫描保留到下次扫描）
        self._qc_results: dict[str, dict] = {}
        self._qc_summary: dict = {}
        self._qc_dialog = None
        self._qc_thread: QcThread | None = None
        self._decision_undo_stack: list[str] = []
        self._init_nav()

        self.setWindowTitle(f"{APP_NAME} {APP_VERSION} — 剪切波分裂人眼筛查")
        self.resize(1500, 940)
        self._build_ui()
        self._build_menus()
        self._install_shortcuts()
        self._install_key_filter()
        self._refresh_engines()
        self.result_panel.tabs.currentChanged.connect(self._on_result_tab_changed)
        self._auto_timer = QTimer(self)
        self._auto_timer.setSingleShot(True)
        self._auto_timer.timeout.connect(self._auto_measure)
        # 数据源：CLI --dataset / 测试传入；None = 用上次用的（配置里记着）
        if dataset is None:
            dataset = getattr(self.cfg, "last_dataset", "demo") or "demo"
        if dataset not in ("demo", "config"):
            dataset = "demo"
        self._apply_start_mode()
        idx = self.dataset_combo.findData(dataset)
        if idx >= 0 and idx != self.dataset_combo.currentIndex():
            self.dataset_combo.setCurrentIndex(idx)   # 触发 _on_dataset_changed → 扫描
        else:
            self.load_dataset(dataset)
        self._refresh_stats()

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
        self.mode_combo.addItem("检查 MFAST", MODE_CHECK)
        self.mode_combo.addItem("EV 手动", MODE_EV)
        self.mode_combo.setToolTip(
            "测量：原 v0.7 行为（双击设窗、Space 测量、←/→ 切记录）\n"
            "标注：单击设标注点（A/B），Shift=强制 B，Ctrl=强制 A；\n"
            "      ←/→ 微调当前点 ±0.01 s（Shift ±0.1 s），Ctrl+←/→ 切记录，Ctrl+Z 撤销\n"
            "检查 MFAST：读盘上生产结果（不重跑）+ .clustxy 逐窗真值表 ⇒ 窗口稳定性与目标函数\n"
            "EV 手动：强制 EV 快核，拖窗即重算")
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

        self.mfast_win_btn = QPushButton("MFAST窗")
        self.mfast_win_btn.setToolTip("把测量窗一键对到生产表那条 MFAST 的自选窗，便于在同一窗上对比 EV")
        self.mfast_win_btn.clicked.connect(self.use_mfast_window)
        bar2.addWidget(self.mfast_win_btn)
        self.s_win_btn = QPushButton("S窗")
        self.s_win_btn.setToolTip("回到默认窗：S 拾取前/后（可在设置里改）")
        self.s_win_btn.clicked.connect(self.use_s_window)
        bar2.addWidget(self.s_win_btn)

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
        self.pass_btn = QPushButton("1 合格")
        self.pass_btn.setObjectName("ok")
        self.pass_btn.clicked.connect(lambda: self.set_decision(DECISION_PASS))
        self.fail_btn = QPushButton("2 不合格")
        self.fail_btn.setObjectName("bad")
        self.fail_btn.clicked.connect(lambda: self.set_decision(DECISION_FAIL))
        self.flag_btn = QPushButton("3 待复核")
        self.flag_btn.setObjectName("warn")
        self.flag_btn.clicked.connect(lambda: self.set_decision(DECISION_FLAG))
        self.cycle_btn = QPushButton("4 半周期")
        self.cycle_btn.setObjectName("bad")
        self.cycle_btn.setToolTip("波峰与波谷对齐 = 半个周期跳跃（快捷 4；不是合格）")
        self.cycle_btn.clicked.connect(lambda: self.set_decision(DECISION_CYCLE))
        for b in (self.pass_btn, self.fail_btn, self.flag_btn, self.cycle_btn):
            b.setStyleSheet("padding: 5px 5px;")   # 判定按钮压缩内边距，避免工具栏顶宽
            bar2.addWidget(b)

        bar2.addWidget(QLabel("备注"))
        self.comment_edit = QLineEdit()
        self.comment_edit.setPlaceholderText("判定备注（随判定保存）")
        self.comment_edit.setMinimumWidth(130)
        bar2.addWidget(self.comment_edit, 1)

        self.auto_next_check = QCheckBox("判定后跳下一条")
        self.auto_next_check.setToolTip(
            "判定合格/不合格（1/2）后自动跳到下一条还没判的记录；"
            "3=待复核不跳（留给人眼复核）")
        self.auto_next_check.setChecked(True)
        bar2.addWidget(self.auto_next_check)
        root.addLayout(bar2)

        # ---------------- 主体：左表 + 右图
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self._build_left_panel())
        splitter.addWidget(self._build_right_panel())
        splitter.setSizes([560, 980])
        self.main_splitter = splitter
        sizes = list(getattr(self.cfg, "splitter_sizes", None) or [])
        if len(sizes) == 2 and all(int(x) > 0 for x in sizes):
            splitter.setSizes([int(x) for x in sizes])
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
        self.filter_reset_btn = QPushButton("重置")
        self.filter_reset_btn.setFixedWidth(46)
        self.filter_reset_btn.setToolTip("清空文本/评级/无评级/体检/判定/队列筛选")
        self.filter_reset_btn.clicked.connect(lambda: self._reset_filters())
        top.addWidget(self.filter_reset_btn)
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

        # 第二行：体检（扫描后自动跑，主表「体检」列 + 一键筛可疑）
        opts2 = QHBoxLayout()
        opts2.setSpacing(8)
        self.health_combo = QComboBox()
        self.health_combo.addItem("体检：全部", "all")
        self.health_combo.addItem("体检：仅可疑", "susp")
        self.health_combo.addItem("体检：不可信", "bad")
        self.health_combo.addItem("体检：可疑", "warn")
        self.health_combo.addItem("体检：无网格", "no_data")
        self.health_combo.addItem("体检：稳", "ok")
        self.health_combo.setToolTip(
            "按后台体检结果筛选。扫描完成后自动体检（3638 条约 2 s 缓存 / 77 s 冷扫）；"
            "「仅可疑」= 不可信 + 可疑 + 无网格。")
        self.health_combo.currentIndexChanged.connect(lambda _: self._apply_filter())
        self.health_combo.setEnabled(False)
        opts2.addWidget(self.health_combo)
        self.health_label = QLabel("体检：—")
        self.health_label.setObjectName("dim")
        opts2.addWidget(self.health_label)
        self.susp_btn = QPushButton("只看可疑")
        self.susp_btn.setToolTip("把体检筛选切到「仅可疑」，并跳到第一条")
        self.susp_btn.clicked.connect(self._focus_suspicious)
        self.susp_btn.setEnabled(False)
        opts2.addWidget(self.susp_btn)
        self.next_susp_btn = QPushButton("下一可疑")
        self.next_susp_btn.setToolTip("在当前可见记录里跳到下一条不可信/可疑/无网格")
        self.next_susp_btn.clicked.connect(self.next_suspicious)
        self.next_susp_btn.setEnabled(False)
        opts2.addWidget(self.next_susp_btn)

        self.decision_combo = QComboBox()
        self.decision_combo.addItem("判定：全部", "all")
        self.decision_combo.addItem("判定：未判定", "pending")
        self.decision_combo.addItem("判定：合格", "pass")
        self.decision_combo.addItem("判定：不合格", "fail")
        self.decision_combo.addItem("判定：待复核", "flag")
        self.decision_combo.addItem("判定：半周期跳跃", "cycle")
        self.decision_combo.setToolTip("按人工判定筛选；「未判定」用于一条条走完")
        self.decision_combo.currentIndexChanged.connect(lambda _: self._apply_filter())
        opts2.addWidget(self.decision_combo)
        self.hide_snr2_check = QCheckBox("隐藏 SNR<2")
        self.hide_snr2_check.setToolTip(
            "隐藏 MFAST 最大 SNR<2 的记录（这些是 snrmax 闸门拒绝、没有测量的记录）；"
            "只过滤显示，不删除任何 SAC 文件")
        self.hide_snr2_check.setChecked(bool(getattr(
            self.cfg, "hide_snr_below2", True)))
        self.hide_snr2_check.toggled.connect(lambda _: self._apply_filter())
        opts2.addWidget(self.hide_snr2_check)
        self.next_unjudged_btn = QPushButton("下一条未判")
        self.next_unjudged_btn.setToolTip("跳到当前可见记录里下一条还没判定的（快捷键 N）")
        self.next_unjudged_btn.clicked.connect(self.next_unjudged)
        opts2.addWidget(self.next_unjudged_btn)
        opts2.addStretch(1)
        lay.addLayout(opts2)

        # v0.13：QTableWidget → QTableView + QAbstractTableModel（模型只装**可见行**）
        self.table = RecordTableView()
        self.table.rowSelected.connect(self._on_selection)
        self.table.orderChanged.connect(self._on_rows_reordered)
        col = int(getattr(self.cfg, "sort_column", 0) or 0)
        asc = bool(getattr(self.cfg, "sort_ascending", True))
        if not 0 <= col < len(COLUMNS):
            col, asc = 0, True
        self.table.sortByColumn(
            col, Qt.SortOrder.AscendingOrder if asc else Qt.SortOrder.DescendingOrder)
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
        self.map_btn = QPushButton("地图")
        self.map_btn.setToolTip("当前事件在哪里（区域图 + 局部放大，快捷键 G）")
        self.map_btn.clicked.connect(self.show_event_map)
        header.addWidget(self.map_btn, 0)
        lay.addLayout(header)

        v_split = QSplitter(Qt.Vertical)
        v_split.setChildrenCollapsible(False)
        self.wave_panel = WaveformPanel()
        self.wave_panel.windowChanged.connect(self._on_window_dragged)
        self.wave_panel.windowChangeFinished.connect(self._on_window_drag_finished)
        self.wave_panel.doubleClickSet.connect(self._on_double_click_set)
        self.wave_panel.clickedAt.connect(self._on_wave_clicked)
        v_split.addWidget(self.wave_panel)
        self.result_panel = ResultPanel()
        self.result_panel.measurementActivated.connect(self._on_measurement_activated)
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
        self._right_split = v_split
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
        act_qc = QAction("MFAST 体检（批量）…", self)
        act_qc.setToolTip("一次扫全部生产测量：窗口稳定性 / 生产偏离 / 跨血缘，"
                          "按可疑度排序；双击结果跳到记录")
        act_qc.triggered.connect(self.open_qc_dialog)
        m_file.addAction(act_qc)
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
        act_map = QAction("当前事件地图 (G)", self)
        act_map.setToolTip("显示当前记录的事件位置、台站位置与震中距")
        act_map.triggered.connect(self.show_event_map)
        m_view.addAction(act_map)
        self.act_hide_nograde = QAction("隐藏无评级记录（SNR 闸门等）", self)
        self.act_hide_nograde.setCheckable(True)
        self.act_hide_nograde.setChecked(bool(getattr(self.cfg, "hide_nograde", True)))
        self.act_hide_nograde.setToolTip(
            "隐藏 MFAST 没有产出测量的记录：SNR 闸门（如 max SNR 2–3）、grader 崩溃、前置拒收。"
            "只影响显示，不删任何 SAC 文件；取消勾选立即恢复。")
        self.act_hide_nograde.toggled.connect(lambda _: self._apply_filter())
        m_view.addAction(self.act_hide_nograde)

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
        act_help = QAction("快捷键与工作流… (?)", self)
        act_help.setShortcut("F1")
        act_help.triggered.connect(self.show_help_dialog)
        m_help.addAction(act_help)
        m_help.addSeparator()
        act_about = QAction("关于", self)
        act_about.triggered.connect(self.show_about)
        m_help.addAction(act_about)

    # ------------------------------------------------------------------
    # 批量体检 / 口径
    # ------------------------------------------------------------------
    def open_qc_dialog(self) -> None:
        if not self.records:
            self.status_left.setText("先载入有记录的目录，再批量体检")
            return
        from .qc_dialog import QcDialog
        if self._qc_dialog is None:
            self._qc_dialog = QcDialog(self)
            self._qc_dialog.recordActivated.connect(self.goto_record)
            self._qc_dialog.resultsReady.connect(self.set_qc_results)
        try:
            self._qc_dialog._refresh_scope_label()
        except Exception:  # noqa: BLE001
            pass
        self._qc_dialog.show()
        self._qc_dialog.raise_()
        self._qc_dialog.activateWindow()

    def set_qc_results(self, results: dict, summary: dict) -> None:
        """接收批量体检结果：更新主表体检列/筛选，当前记录在结果里就刷新检查页。

        ⚠ 分范围体检只更新传入的那部分，不能把主表已有全量体检清空（v0.18 修）。
        """
        merged = dict(self._qc_results or {})
        merged.update(results or {})
        self._qc_results = merged
        self._qc_summary = dict(summary or {})
        # 以合并后的逐条 level 重新计数，避免局部 summary 把总数写小
        levels = [str((v or {}).get("level", "")) for v in merged.values()]
        suspicious = sum(1 for x in levels if x in ("bad", "warn", "no_data"))
        if merged:
            self.health_label.setText(f"体检：可疑 {suspicious}/{len(merged)}")
        else:
            self.health_label.setText("体检：无结果")
        if hasattr(self, "health_combo"):
            self.health_combo.setEnabled(bool(self._qc_results))
        if hasattr(self, "susp_btn"):
            self.susp_btn.setEnabled(bool(self._qc_results))
        if hasattr(self, "next_susp_btn"):
            self.next_susp_btn.setEnabled(bool(self._qc_results))
        if hasattr(self, "_rows_by_id") and self._rows_by_id:
            self._refresh_health_cells()
            # 未开体检筛选：整表重绘一次即可；开了筛选才需要重建可见行
            combo = getattr(self, "health_combo", None)
            mode = combo.currentData() if combo is not None else "all"
            if mode in (None, "all"):
                self.table.refresh()
            else:
                self._apply_filter()
        if (self.current is not None and self.current.id in self._qc_results
                and self._check_mode()):
            self._schedule_check(80)

    # ------------------------------------------------------------------
    # 启动模式 / 自动体检
    # ------------------------------------------------------------------
    def _apply_start_mode(self) -> None:
        """回到上次用的模式；首次启动默认测量（分析为主，检查仍可一键切）。"""
        mode = str(getattr(self.cfg, "last_mode", "") or "")
        if mode not in (MODE_MEASURE, MODE_ANNOTATE, MODE_CHECK, MODE_EV):
            mode = MODE_MEASURE
        idx = self.mode_combo.findData(mode)
        if idx >= 0 and idx != self.mode_combo.currentIndex():
            self.mode_combo.setCurrentIndex(idx)

    def _schedule_auto_health(self) -> None:
        if not getattr(self.cfg, "auto_health_check", True):
            return
        QTimer.singleShot(80, self.start_auto_health)

    def start_auto_health(self) -> None:
        """扫描完成后在后台体检全部生产测量（不阻塞界面）。"""
        if not getattr(self.cfg, "auto_health_check", True):
            self.health_label.setText("体检：已关闭")
            return
        if not getattr(self, "records", None):
            return
        targets = self.qc_targets("all")
        if not targets:
            self.health_label.setText("体检：无生产测量")
            return
        from .threads import running_orphans
        if running_orphans(self, QcThread):
            # 旧体检线程还在跑：两个线程会写同一份 QcCache ⇒ 稍后重试
            QTimer.singleShot(300, self.start_auto_health)
            return
        self._stop_qc_thread()
        th = QcThread(targets, self._mfast_group_rows(), self.cfg, parent=self)
        th.progress.connect(self._on_health_progress)
        th.finished.connect(self._on_health_finished)
        th.failed.connect(self._on_health_failed)
        th.finished.connect(th.deleteLater)
        self._qc_thread = th
        self.health_label.setText(f"体检：0/{len(targets)}（后台）")
        th.start()

    def _on_health_progress(self, done: int, total: int, msg: str) -> None:
        if self.sender() is not self._qc_thread:
            return
        self.health_label.setText(f"体检：{done}/{total}（后台）")

    def _on_health_finished(self, results: dict, summary: dict) -> None:
        if self.sender() is not self._qc_thread:
            return                       # 旧扫描的线程晚到：别清掉当前线程
        self._qc_thread = None
        self.set_qc_results(results, summary)
        c = (summary or {}).get("counts") or {}
        if c:
            self.status_left.setText(
                f"后台体检完成：{c.get('total', len(results))} 条 · 不可信 {c.get('bad', 0)} · "
                f"可疑 {c.get('warn', 0)} · 无网格 {c.get('no_data', 0)} · 稳 {c.get('ok', 0)}"
                f"（可疑合计 {c.get('suspicious', 0)}）")
        # ⚠ 不自动切筛选/抢当前记录（v0.18 修）：后台体检完成时用户可能正在
        # 手动筛选/输备注；只更新「体检」列和状态文字，跳转交给「只看可疑」。

    def _on_health_failed(self, message: str) -> None:
        if self.sender() is not self._qc_thread:
            return
        self._qc_thread = None
        self.health_label.setText("体检：失败")
        self.status_left.setText(f"后台体检失败：{message.splitlines()[0]}")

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

    def browse_dataset(self) -> None:
        prev = self.dataset_combo.currentIndex()
        path = QFileDialog.getExistingDirectory(self, "选择数据目录（含三分量 SAC）", str(Path.home()))
        if not path:
            # 取消 ⇒ 回到原来的数据源，别把下拉框停在 demo（reload 会扫 demo）
            self.dataset_combo.blockSignals(True)
            self.dataset_combo.setCurrentIndex(prev if prev >= 0 else 0)
            self.dataset_combo.blockSignals(False)
            return
        # 成功：扫描该目录，并把下拉框停在「选择目录…」但不重复触发
        self.dataset_combo.blockSignals(True)
        idx = self.dataset_combo.findData("browse")
        if idx >= 0:
            self.dataset_combo.setCurrentIndex(idx)
        self.dataset_combo.blockSignals(False)
        self._scan_roots([path], None, "目录: " + Path(path).name)

    @property
    def PROJECT_ROOT(self) -> str:
        """兼容旧引用：主项目根目录改为配置项（v0.21.2）。"""
        return self.cfg.project_root

    def reload_dataset(self) -> None:
        """重新扫描**上一次实际扫的那份**（不是下拉框当前项）。"""
        spec = getattr(self, "_active_scan", None)
        if spec:
            roots, mfast_root, label, table_tsv = spec[:4]
            self._scan_roots(roots, mfast_root, label, table_tsv, force=True)
            return
        self.load_dataset(self.dataset_combo.currentData())

    def show_help_dialog(self) -> None:
        from .help_dialog import show_help_dialog
        show_help_dialog(self)

    def show_about(self) -> None:
        from .help_dialog import show_about_dialog
        show_about_dialog(self)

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

    def _msgbox(self) -> QMessageBox:
        """新建一个 QMessageBox（统一出口；测试可 monkeypatch 本方法）。"""
        return QMessageBox(self)

    def _info_box(self, title: str, text: str) -> None:
        """信息提示框（统一出口；测试可 monkeypatch 本方法）。"""
        QMessageBox.information(self, title, text)

    def _warn_box(self, title: str, text: str) -> None:
        """警告提示框（统一出口；测试可 monkeypatch 本方法）。"""
        QMessageBox.warning(self, title, text)
