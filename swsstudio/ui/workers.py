"""后台测量线程：把（可能耗时的）内核测量放到 QThread，避免卡界面。"""
from __future__ import annotations

import threading
import time
import traceback

from PySide6.QtCore import QThread, Signal

# ⚠ import 必须放模块顶层：worker 线程里**首次** import 会撞 importlib 锁
#   （Fatal Python error: Aborted）。catalog 已经会被 main_window 顶层 import，
#   这里提前 import 只是保证「谁先起线程都行」。
from ..core.catalog import scan_workspace
from ..core.engines.base import Engine, MeasureRequest
from ..core.models import Measurement
from ..core.production import ProductionMap
from ..core.qc import QcCache, QcResult, analyze_target, cross_max, summarize_counts


class ScanCancelled(Exception):
    """扫描被取消（关窗 / 请求切换）—— 不是错误，不弹提示。"""


class MeasureThread(QThread):
    """执行一次 engine.measure(req)。

    约定：内核自身不抛异常；这里再兜一层，任何异常都转成 failed 信号。

    取消：``requestInterruption()`` 会同时置位一个 :class:`threading.Event`，
    并把它挂到 ``req.cancelled`` ⇒ 内核（EV/MFAST）能在测量中途真的停下来
    （MFAST 一次最长 900 s，只靠 QThread 的 interruption 标志是停不下来的）。
    """

    ok = Signal(str, list)          # record_id, list[Measurement]
    failed = Signal(str, str)       # record_id, message
    progress = Signal(str, float)   # message, fraction

    def __init__(self, engine: Engine, req: MeasureRequest, record_id: str, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.req = req
        self.record_id = record_id
        self._cancel_ev = threading.Event()
        if req is not None:
            # 内核通过 req.is_cancelled() 看到取消信号
            req.cancelled = self.is_cancelled

    def is_cancelled(self) -> bool:
        """已请求取消？（QThread 标志 + 事件，两者任一成立即取消）"""
        return self._cancel_ev.is_set() or self.isInterruptionRequested()

    def requestInterruption(self) -> None:  # noqa: N802
        """QThread.requestInterruption 的加强版：同时置位取消事件。"""
        self._cancel_ev.set()
        super().requestInterruption()

    def run(self) -> None:  # noqa: D401
        try:
            if self.is_cancelled():
                return              # 关窗前已取消：什么都不做
            self.req.progress = lambda frac, msg="": self.progress.emit(str(msg), float(frac))
            rows: list[Measurement] = self.engine.measure(self.req)
            if self.is_cancelled():
                return              # 窗口已关：别再往已销毁的窗口发结果
            if not rows:
                rows = [self.engine.error_measurement(
                    self.req, RuntimeError("内核没有返回任何测量"), variant="")]
            self.ok.emit(self.record_id, rows)
        except Exception as exc:  # noqa: BLE001
            if self.is_cancelled():
                return
            tb = traceback.format_exc(limit=6)
            self.failed.emit(self.record_id, f"{type(exc).__name__}: {exc}\n{tb}")


class CheckThread(QThread):
    """「检查 MFAST」模式的后台计算：窗口稳定性 + 目标函数面。

    ``work`` 是**在主线程构造好的 callable**（闭包里已经把
    ``swsstudio.core.stability`` import 好）⇒ worker 线程里不会再触发
    "首次 import 撞 importlib 锁" 那个坑。

    ``work(report) -> dict``：report(frac, msg) 用于报进度。
    """

    ok = Signal(str, dict)         # record_id, payload
    failed = Signal(str, str)      # record_id, message
    progress = Signal(str, float)  # message, fraction

    def __init__(self, record_id: str, work, parent=None):
        super().__init__(parent)
        self.record_id = record_id
        self.work = work
        self._cancel_ev = threading.Event()

    def is_cancelled(self) -> bool:
        return self._cancel_ev.is_set() or self.isInterruptionRequested()

    def requestInterruption(self) -> None:  # noqa: N802
        self._cancel_ev.set()
        super().requestInterruption()

    def run(self) -> None:  # noqa: D401
        try:
            if self.is_cancelled():
                return

            def report(frac, msg=""):
                if self.is_cancelled():
                    raise ScanCancelled("检查已取消")
                self.progress.emit(str(msg), float(frac))

            payload = self.work(report)
            if self.is_cancelled():
                return
            self.ok.emit(self.record_id, payload or {})
        except ScanCancelled:
            return
        except Exception as exc:  # noqa: BLE001
            if self.is_cancelled():
                return
            tb = traceback.format_exc(limit=6)
            self.failed.emit(self.record_id, f"{type(exc).__name__}: {exc}\n{tb}")


class ScanThread(QThread):
    """扫描数据目录（可能几千条记录），结果回到 UI 线程。

    可取消：``requestInterruption()`` 之后，progress 回调里抛 :class:`ScanCancelled`
    ⇒ ``scan_workspace`` 的 per-root try/except 会把这一根目录的**已扫部分**丢掉，
    整个扫描提前结束（不给 UI 发 ok，UI 保持旧表）。
    """

    ok = Signal(list, dict)         # list[Record], stats
    failed = Signal(str)
    progress = Signal(int, int)     # n_records, n_files

    def __init__(self, roots: list[str], mfast_root: str | None, parent=None,
                 all_grades_tsv: str | None = None, table_tsv: str | None = None):
        super().__init__(parent)
        self.roots = roots
        self.mfast_root = mfast_root
        self.all_grades_tsv = all_grades_tsv
        self.table_tsv = table_tsv

    def _on_progress(self, n: int, total: int) -> None:
        if self.isInterruptionRequested():
            raise ScanCancelled("扫描已取消")
        self.progress.emit(n, total)

    def run(self) -> None:  # noqa: D401
        try:
            records, stats = scan_workspace(
                self.roots, self.mfast_root,
                progress=self._on_progress,
                all_grades_tsv=self.all_grades_tsv,
                table_tsv=self.table_tsv,
            )
            if self.isInterruptionRequested():
                return              # 已取消：保持旧表，不覆盖
            self.ok.emit(records, stats)
        except ScanCancelled:
            return
        except Exception as exc:  # noqa: BLE001
            if self.isInterruptionRequested():
                return
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class QcThread(QThread):
    """批量体检：生产映射 → .clustxy → 指标/分级（不读波形、不跑 MFAST）。

    ``targets`` = ``[(Record, 生产表行), ...]``；``groups`` = 跨血缘分组
    （``(station, period, event) -> [生产表行, ...]``）。只读盘 + 写体检缓存。
    """

    progress = Signal(int, int, str)      # done, total, message
    finished = Signal(dict, dict)         # {record_id: QcResult dict}, summary
    failed = Signal(str)

    def __init__(self, targets: list, groups: dict, cfg, parent=None,
                 use_cache: bool = True):
        super().__init__(parent)
        self.targets = list(targets or [])
        self.groups = groups or {}
        self.cfg = cfg
        self.use_cache = use_cache

    def run(self) -> None:  # noqa: D401
        t0 = time.time()
        try:
            pm = ProductionMap(self.cfg)
            cache = QcCache(self.cfg) if self.use_cache else None
            if cache is not None:
                cache.load()
            results: dict[str, dict] = {}
            total = len(self.targets)
            hits = 0
            canceled = False
            for i, (rec, row) in enumerate(self.targets, 1):
                if self.isInterruptionRequested():
                    canceled = True
                    break
                key = (rec.station, rec.period or "", rec.event)
                xp, xd = cross_max(self.groups.get(key, []))
                entry = pm.resolve(rec, row)
                cached = (cache.get(rec.id, entry.clustxy_path)
                          if cache is not None and entry is not None else None)
                if cached is not None:
                    cached.cross_phi, cached.cross_dt = xp, xd
                    cached.cross_n = 2 if (xp is not None or xd is not None) else 1
                    res = cached
                    hits += 1
                else:
                    res = analyze_target(rec, row, entry, cross=(xp, xd))
                    if cache is not None and entry is not None:
                        cache.put(res, entry.clustxy_path)
                results[rec.id] = res.to_dict()
                if i % 25 == 0 or i == total:
                    self.progress.emit(i, total,
                                       f"体检 {i}/{total}（缓存命中 {hits}）")
            try:
                pm.save_cache()          # snr2 / 无 master_index 时下次少扫一遍 .res
            except Exception:  # noqa: BLE001
                pass
            if cache is not None:
                cache.save()
            counts = summarize_counts(QcResult.from_dict(d) for d in results.values())
            summary = {
                "total": len(results),
                "targets": total,
                "counts": counts,
                "elapsed_s": round(time.time() - t0, 2),
                "cache_hits": hits,
                "canceled": canceled,
                "caliber": getattr(self.cfg, "caliber", ""),
                "table": getattr(self.cfg, "effective_table_tsv", lambda: "")(),
                "cache": str(cache._path) if cache is not None else "",
            }
            self.finished.emit(results, summary)
        except Exception as exc:  # noqa: BLE001
            if self.isInterruptionRequested():
                return
            self.failed.emit(f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}")
