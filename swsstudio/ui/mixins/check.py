"""检查 MFAST 模式 + EV 手动模式。

- **检查 MFAST**（MODE_CHECK）：读**盘上**的生产结果（不重跑），并用 MFAST 自带的
  ``.clustxy``（逐窗 φ/δt 真值表，MFAST 每条记录扫 75 个候选窗）评估
  「换个测量窗，φ/δt 会动多少」⇒ **窗口稳定性**；同时在 MFAST 自己选的那一窗上
  算 Silver&Chan 的 λ² 目标函数面 ⇒ 看**解有多尖、是不是唯一解**。
- **EV 手动**（MODE_EV）：强制 EV 快核，拖窗即重算，用来快速看「换个窗 EV 给什么」。

数据来源（全部只读）：
- 生产测量：``<mfast_root>/<血缘>/<STA>/<event>*.res`` 或
  ``<mfast_resel_root>/<血缘>/<STA>/selroseAB.<STA>.summ``（生产口径 snrmax=2 重选）
- 逐窗真值表：``<mfast_clustxy_root>/<血缘>/<STA>/<event>.<STA>.<lo>-<hi>.fbN.clustxy``
"""
from __future__ import annotations

from PySide6.QtCore import QTimer

from . import LOG, MODE_CHECK, MODE_EV, MODE_MEASURE
from ...core.history import find_rows
from ...core.models import mfast_row_rank

#: core.stability 的模块缓存（**主线程**里 import ⇒ 不在 worker 里首次 import）
_STABILITY = None


class CheckMixin:
    # 最近一次检查结果（脚本/测试用）
    _last_check_payload: dict = {}
    """MainWindow 的「检查 MFAST / EV 手动」模式。"""

    # ------------------------------------------------------------------
    # 模式判定
    # ------------------------------------------------------------------
    def _check_mode(self) -> bool:
        return getattr(self, "_mode", MODE_MEASURE) == MODE_CHECK

    def _ev_manual_mode(self) -> bool:
        return getattr(self, "_mode", MODE_MEASURE) == MODE_EV

    # ------------------------------------------------------------------
    # 模式切换钩子（由 annotate.py 的 _on_mode_changed 末尾调用）
    # ------------------------------------------------------------------
    def _on_mode_switched(self, mode: str) -> None:
        """模式切换后的统一处理。"""
        if mode == MODE_EV:
            # EV 手动：强制 EV 快核 + 打开自动预览（拖窗即重算）
            idx = self.engine_combo.findData("ev_fast")
            if idx >= 0 and self.engine_combo.currentIndex() != idx:
                self.engine_combo.setCurrentIndex(idx)
            if not self.auto_ev_check.isChecked():
                self.auto_ev_check.setChecked(True)
            self.result_panel.set_stability_visible(False)
            self.measure_hint.setText(
                "EV 手动模式：拖动半透明窗口选窗，松手即用 EV 快核重算（φ/δt 实时更新）；"
                "「目标函数」页看 EV 的 λ² 面。Ctrl+M 可切到 MFAST 生产链做对照。")
            if self.current is not None:
                # EV 手动：把该记录的历史 MFAST 测量摘掉，只看 EV
                self._history_record_id = None
                rows = [m for m in self._latest_by_record.get(self.current.id, [])
                        if getattr(m, "mode", "") != "history"]
                self._latest_by_record[self.current.id] = rows
                if rows:
                    self._show_measurements(rows)
                self._schedule_auto_measure(delay_ms=0)
            return

        if mode == MODE_CHECK:
            self.result_panel.set_stability_visible(True)
            self.measure_hint.setText(
                "检查 MFAST 模式：读盘上生产结果（**不重跑**）；「稳定性」页用 MFAST 自带 "
                ".clustxy 逐窗真值表看「换窗后 φ/δt 动多少」；「目标函数」页是该窗的 λ² 面"
                "（白十字 = EV 最优解，红圈 = MFAST 生产解）。")
            self._schedule_check()
            return

        # 其它模式：隐藏稳定性页
        self.result_panel.set_stability_visible(False)

    # ------------------------------------------------------------------
    # 稳定性模块（主线程 import）
    # ------------------------------------------------------------------
    def _stability_module(self):
        global _STABILITY
        if _STABILITY is None:
            from ...core import stability as mod
            _STABILITY = mod
        return _STABILITY

    # ------------------------------------------------------------------
    # 检查流程
    # ------------------------------------------------------------------
    def _schedule_check(self, delay_ms: int = 120) -> None:
        """切记录 / 换模式后触发一次检查（去抖）。"""
        if not self._check_mode():
            return
        if self.current is None or self.current_wf is None:
            return
        timer = getattr(self, "_check_timer", None)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._run_check)
            self._check_timer = timer
        timer.start(delay_ms)

    def _current_window(self):
        """当前测量窗（优先波形面板上的，其次记住的）。"""
        try:
            win = self.wave_panel.get_window()
        except Exception:  # noqa: BLE001
            win = None
        if win:
            return (float(win[0]), float(win[1]))
        win = getattr(self, "_current_win", None)
        return (float(win[0]), float(win[1])) if win else None

    def _run_check(self) -> None:
        """跑一次检查（后台线程）。"""
        if not self._check_mode():
            return
        rec = self.current
        wf = self.current_wf
        if rec is None or wf is None:
            return
        try:
            mod = self._stability_module()
        except Exception as exc:  # noqa: BLE001
            LOG.exception("core.stability 不可用")
            self.status_left.setText(f"检查模式不可用：{exc}")
            return

        cfg = self.cfg
        mfast_root = cfg.mfast_root
        resel_root = getattr(cfg, "mfast_resel_root", None)
        clustxy_root = getattr(cfg, "mfast_clustxy_root", None)
        band = self._current_band()
        tlag_max = float(self.tlag_spin.value())
        cur_win = self._current_window()
        lineage, station, event = rec.lineage, rec.station, rec.event
        record_id = rec.id

        def work(report):
            report(0.05, "读 MFAST 生产结果…")
            rows = find_rows(mfast_root, lineage, station, event, resel_root=resel_root)
            prod = None
            if rows:
                def rank(r):
                    d = dict(r)
                    d["dfast_deg"] = r.get("dphi")
                    return mfast_row_rank(d)
                prod = max(rows, key=rank)

            band_use = band
            win = cur_win
            if prod and prod.get("wbeg") is not None and prod.get("wend") is not None:
                win = (float(prod["wbeg"]), float(prod["wend"]))
                if prod.get("band_lo") and prod.get("band_hi"):
                    band_use = (float(prod["band_lo"]), float(prod["band_hi"]))

            report(0.25, "读 .clustxy 逐窗真值表…")
            wrows: list[dict] = []
            source = ""
            cpath = None
            if clustxy_root:
                try:
                    cpath = mod.find_clustxy(clustxy_root, lineage, station, event, band_use)
                except Exception:  # noqa: BLE001
                    cpath = None
            if cpath:
                wrows = mod.read_clustxy(cpath)
                source = f"MFAST .clustxy（自带 {len(wrows)} 窗网格）"
            if not wrows:
                report(0.4, "EV 扰动扫窗（自算）…")
                if win:
                    wrows = mod.sweep_windows(wf, win, band_use, tlag_max)
                source = "EV 扰动扫窗（自算；该记录没有 .clustxy）"

            prod_phi = float(prod["phi"]) if prod and prod.get("phi") is not None else None
            prod_dt = abs(float(prod["tlag"])) if prod and prod.get("tlag") is not None else None
            summary = mod.summarize_windows(wrows, prod_phi, prod_dt)

            report(0.6, "算目标函数面…")
            surface: dict = {}
            sharp: dict = {}
            note = ""
            if win:
                try:
                    surface = mod.ev_solution(wf, win, band_use, tlag_max)
                    sharp = mod.surface_sharpness(surface.get("surface"))
                except Exception as exc:  # noqa: BLE001
                    note = f"目标函数计算失败：{exc}"
            return {
                "source": source,
                "rows": wrows,
                "summary": summary,
                "surface": surface,
                "sharpness": sharp,
                "note": note,
                "prod": {
                    "phi": prod_phi,
                    "dt": prod_dt,
                    "window": list(win) if win else None,
                    "band": list(band_use),
                    "grade": (prod or {}).get("grade"),
                    "snr": (prod or {}).get("snr"),
                    "dfast": (prod or {}).get("dphi"),
                    "source": (prod or {}).get("source"),
                    "file": (prod or {}).get("res_file"),
                },
            }

        from ..workers import CheckThread
        self._stop_check_thread()
        th = CheckThread(record_id, work, parent=self)
        th.ok.connect(self._on_check_ok)
        th.failed.connect(self._on_check_failed)
        th.progress.connect(lambda msg, frac: self.status_left.setText(f"检查：{msg}"))
        self._check_thread = th
        th.start()

    def _stop_check_thread(self, timeout_ms: int = 3000) -> None:
        th = getattr(self, "_check_thread", None)
        if th is None:
            return
        try:
            th.requestInterruption()
            th.wait(timeout_ms)
        except RuntimeError:  # pragma: no cover - 线程已结束
            pass
        self._check_thread = None

    # ------------------------------------------------------------------
    # 结果回填
    # ------------------------------------------------------------------
    def _on_check_ok(self, record_id: str, payload: dict) -> None:
        # 留一份给脚本/测试核对（生产解、窗数、来源）
        self._last_check_payload = {"record_id": record_id, **(payload or {})}
        if self.current is None or record_id != self.current.id:
            return                      # 切记录了：丢掉这条结果
        payload = payload or {}
        summary = payload.get("summary") or {}
        source = payload.get("source") or ""
        self.result_panel.set_stability(payload.get("rows") or [], summary, source)
        self.result_panel.set_check_surface(
            payload.get("surface") or {},
            prod=payload.get("prod") or {},
            sharpness=payload.get("sharpness") or {},
        )
        n = summary.get("n", 0)
        nulls = summary.get("n_null", 0)
        phi_dev = summary.get("prod_phi_dev")
        dt_dev = summary.get("prod_dt_dev")
        bits = [f"检查完成：{source or '无数据'}"]
        bits.append(f"窗 {n} 个（null {nulls}）")
        if phi_dev is not None:
            bits.append(f"生产解偏离圆中位 {float(phi_dev):.1f}°")
        if dt_dev is not None:
            bits.append(f"δt 偏离 {float(dt_dev) * 1000:.0f} ms")
        if payload.get("note"):
            bits.append(payload["note"])
        self.status_left.setText(" · ".join(bits))

    def _on_check_failed(self, record_id: str, message: str) -> None:
        if self.current is None or record_id != self.current.id:
            return
        self.result_panel.set_stability([], {}, "")
        self.status_left.setText(f"检查失败：{message.splitlines()[0]}")
