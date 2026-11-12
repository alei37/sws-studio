"""后台测量线程：把（可能耗时的）内核测量放到 QThread，避免卡界面。"""
from __future__ import annotations

import traceback

from PySide6.QtCore import QThread, Signal

from ..core.engines.base import Engine, MeasureRequest
from ..core.models import Measurement


class MeasureThread(QThread):
    """执行一次 engine.measure(req)。

    约定：内核自身不抛异常；这里再兜一层，任何异常都转成 failed 信号。
    """

    ok = Signal(str, list)          # record_id, list[Measurement]
    failed = Signal(str, str)       # record_id, message
    progress = Signal(str, float)   # message, fraction

    def __init__(self, engine: Engine, req: MeasureRequest, record_id: str, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.req = req
        self.record_id = record_id

    def run(self) -> None:  # noqa: D401
        try:
            self.req.progress = lambda frac, msg="": self.progress.emit(str(msg), float(frac))
            rows: list[Measurement] = self.engine.measure(self.req)
            if not rows:
                rows = [self.engine.error_measurement(
                    self.req, RuntimeError("内核没有返回任何测量"), variant="")]
            self.ok.emit(self.record_id, rows)
        except Exception as exc:  # noqa: BLE001
            tb = traceback.format_exc(limit=6)
            self.failed.emit(self.record_id, f"{type(exc).__name__}: {exc}\n{tb}")


class ScanThread(QThread):
    """扫描数据目录（可能几千条记录），结果回到 UI 线程。"""

    ok = Signal(list, dict)         # list[Record], stats
    failed = Signal(str)
    progress = Signal(int, int)     # n_records, n_files

    def __init__(self, roots: list[str], mfast_root: str | None, parent=None,
                 all_grades_tsv: str | None = None):
        super().__init__(parent)
        self.roots = roots
        self.mfast_root = mfast_root
        self.all_grades_tsv = all_grades_tsv

    def run(self) -> None:  # noqa: D401
        try:
            from ..core.catalog import scan_workspace
            records, stats = scan_workspace(
                self.roots, self.mfast_root,
                progress=lambda n, total: self.progress.emit(n, total),
                all_grades_tsv=self.all_grades_tsv,
            )
            self.ok.emit(records, stats)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"{type(exc).__name__}: {exc}")
