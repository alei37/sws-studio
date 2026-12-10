"""检查 MFAST 模式 + EV 手动模式。

- **检查 MFAST**（MODE_CHECK）：生产解直接取现行生产表（snr3，3638 行），用 MFAST
  自带的 ``.clustxy``（逐窗 φ/δt 表，每条 71–80 个候选窗）评估「换个测量窗，φ/δt 会动
  多少」⇒ **窗口稳定性** + 体检分级；同时在 MFAST 自己选的那一窗上算 Silver&Chan 的
  λ² 目标函数面 ⇒ 看**解有多尖、是不是唯一解**。
- **EV 手动**（MODE_EV）：强制 EV 快核，拖窗即重算，用来快速看「换个窗 EV 给什么」。

数据来源（全部只读）：
- 生产测量：``<mfast_root>/mfast_ab_measurements.tsv`` 那一行 + ``production_index_tsv``
  （master_index）或同目录 ``.res`` 反查
- 逐窗真值表：``<mfast_clustxy_root>/<血缘>/<STA>/<record>.clustxy``
"""
from __future__ import annotations

from PySide6.QtCore import QTimer

from . import LOG, MODE_CHECK, MODE_EV, MODE_MEASURE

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
        # 右侧上下分栏：检查模式给稳定性页多留高度（两幅图 + 摘要需要 ~500 px）
        split = getattr(self, "_right_split", None)
        if split is not None:
            try:
                split.setSizes([320, 540] if mode == MODE_CHECK else [430, 430])
            except Exception:  # noqa: BLE001
                pass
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
                # EV 手动：只在显示层过滤历史 MFAST，**不改** _latest_by_record
                #（v0.18 修：旧实现切回测量后历史行永久没了）
                self._history_record_id = None
                rows = [m for m in self._latest_by_record.get(self.current.id, [])
                        if getattr(m, "mode", "") != "history"]
                if rows:
                    self._show_measurements(rows)
                self._schedule_auto_measure(delay_ms=0)
            return

        if mode == MODE_CHECK:
            self.result_panel.set_stability_visible(True)
            idx = getattr(self.result_panel, "_stability_tab_index", -1)
            if idx >= 0:
                self.result_panel.tabs.setCurrentIndex(idx)
            self.measure_hint.setText(
                "检查 MFAST 模式：生产解直接取生产表；「稳定性」页用 .clustxy 看换窗影响；"
                "批量结果已自动并入主表「体检」列。")
            self._schedule_check()
            return

        # 其它模式：隐藏稳定性页 + 清检查面（否则测量模式目标函数页永远空白）
        self.result_panel.set_stability_visible(False)
        self.result_panel.clear_check_surface()
        if mode == MODE_MEASURE and self.current is not None:
            rows = self._latest_by_record.get(self.current.id)
            if rows:
                self._show_measurements(rows)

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

    # ------------------------------------------------------------------
    # 生产表 / 跨血缘（体检与检查页共用）
    # ------------------------------------------------------------------
    def _health_service(self, fresh: bool = False):
        if fresh:
            from ...core.health import HealthService
            return HealthService(self.cfg)
        service = getattr(self, "_health", None)
        if service is None:
            from ...core.health import HealthService
            service = HealthService(self.cfg)
            self._health = service
        return service

    def _mfast_group_rows(self) -> dict:
        groups = getattr(self, "_mfast_groups", None)
        if groups is None:
            groups = {}
            for r in getattr(self, "records", []) or []:
                row = self.best_mfast(r)
                if row and row.get("source") == "prod_ab":
                    groups.setdefault((r.station, r.period or "", r.event), []).append(row)
            self._mfast_groups = groups
        return groups

    def _cross_for(self, rec) -> tuple[float | None, float | None]:
        from ...core.qc import cross_max
        key = (rec.station, rec.period or "", rec.event)
        return cross_max(self._mfast_group_rows().get(key, []))

    def _invalidate_check_context(self) -> None:
        """扫描/口径切换后，映射、缓存和跨血缘分组全部作废。"""
        self._health = None
        self._mfast_groups = None

    def _surface_tab_active(self) -> bool:
        """当前是否停在「目标函数」页（只有这时才算 EV 面，减少检查等待）。"""
        try:
            return (self.result_panel.tabs.currentIndex()
                    == getattr(self.result_panel, "_surface_tab_index", -2))
        except Exception:  # noqa: BLE001
            return False

    def _on_result_tab_changed(self, idx: int) -> None:
        """切到目标函数页时补算该页（稳定性页/自动检查不算面）。"""
        if self._check_mode() and idx == getattr(self.result_panel, "_surface_tab_index", -2):
            self._schedule_check(0)

    def _run_check(self) -> None:
        """跑一次检查（后台线程）：生产表 → 映射 → .clustxy → 体检。"""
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

        prod = self.best_mfast(rec)
        if not prod or prod.get("source") != "prod_ab":
            self._apply_check_state(
                "no_prod",
                "该记录不在生产表（无 A/B 生产测量）—— 不显示稳定性/目标函数",
                prod=prod or {},
            )
            return

        from ..workers import CheckThread
        from ..threads import running_orphans
        # 先停旧线程（运行中的会进孤儿表），再判断是否需要独立 service
        self._stop_check_thread()
        if running_orphans(self, CheckThread):
            service = self._health_service(fresh=True)
        else:
            service = self._health_service()
        cross = self._cross_for(rec)
        tlag_max = float(self.tlag_spin.value())
        want_surface = self._surface_tab_active()
        record_id = rec.id

        def work(report):
            report(0.05, "定位生产记录/频带…")
            entry = service.resolve(rec, prod, with_window=True)
            prod_info = {
                "phi": float(prod.get("phi_deg")) if prod.get("phi_deg") not in (None, "") else None,
                "dt": (abs(float(prod.get("dt_s")))
                       if prod.get("dt_s") not in (None, "") else None),
                "grade": prod.get("grade"),
                "snr": prod.get("snr"),
                "dfast": prod.get("phi_err_deg"),
                "ddt": prod.get("dt_err_s"),
                "lambdamax": prod.get("lambdamax"),
                "source": prod.get("source"),
                "file": prod.get("res_file"),
                "record": getattr(entry, "record", None),
                "window": [entry.wbeg, entry.wend] if entry and entry.wbeg is not None
                and entry.wend is not None else None,
                "band": list(entry.band) if entry and entry.band else None,
            }
            if entry is None:
                return {"state": "no_entry", "prod": prod_info, "summary": {},
                        "source": "生产表有行，但找不到对应 .res/.clustxy"}
            if not entry.has_grid:
                return {"state": "no_data", "prod": prod_info, "summary": {},
                        "source": f"缺少 .clustxy（{entry.clustxy_path or '无路径'}）"}

            report(0.3, "读 .clustxy 逐窗表…")
            rows = mod.read_clustxy(entry.clustxy_path)
            if not rows:
                return {"state": "no_data", "prod": prod_info, "summary": {},
                        "source": ".clustxy 为空/格式坏"}
            prod_phi = prod_info["phi"]
            prod_dt = prod_info["dt"]
            summary = mod.summarize_windows(
                rows, prod_phi, prod_dt,
                prod_window=((entry.wbeg, entry.wend)
                             if entry.wbeg is not None and entry.wend is not None else None),
                prod_band=entry.band)

            report(0.55, "算体检分级…")
            qcres = service.analyze(rec, prod, entry=entry, grid_rows=rows,
                                    cross=cross)
            qcd = qcres.to_dict()

            # ⚠ 没有生产窗/频带就**不**用当前波形窗/工具栏带兜底：
            # 那会把“别的窗”的目标函数面冒充生产窗对比（v0.18 修）。
            win = ((entry.wbeg, entry.wend)
                   if entry.wbeg is not None and entry.wend is not None else None)
            band_use = entry.band
            surface: dict = {}
            sharp: dict = {}
            note = ""
            if not want_surface:
                note = "目标函数面未算（切到「目标函数」页会自动算）"
            elif win is None or band_use is None:
                note = "缺生产窗/频带，目标函数面不算（避免拿当前窗冒充）"
            elif win:
                report(0.75, "算目标函数面…")
                dts = [float(r["dt"]) for r in rows if r.get("dt") is not None]
                tlag_use = max(tlag_max, (prod_dt or 0.0) * 1.1,
                               (max(dts) * 1.05) if dts else 0.0, 0.05)
                tlag_use = min(tlag_use, 1.0)
                try:
                    surface = mod.ev_solution(wf, win, band_use, tlag_use)
                    sharp = mod.surface_sharpness(surface.get("surface"))
                except Exception as exc:  # noqa: BLE001
                    note = f"目标函数计算失败：{exc}"

            summary = dict(summary)
            summary.update({
                "qc_level": qcd.get("level"),
                "qc_label": qcd.get("level_label") or qcd.get("level"),
                "qc_reasons": qcd.get("reasons") or [],
                "qc_score": qcd.get("score"),
                "grid_has_prod": qcd.get("grid_has_prod"),
                "window_ok": qcd.get("window_ok"),
                "cross_phi": cross[0],
                "cross_dt": cross[1],
            })
            n = len(rows)
            source = f"MFAST .clustxy（{n} 窗）"
            if entry.wbeg is not None and entry.wend is not None:
                source += f" · 生产窗 {entry.wbeg:.3f}–{entry.wend:.3f} s"
            else:
                source += " · 缺生产窗"
            if entry.band:
                source += f" · {entry.band[0]:g}–{entry.band[1]:g} Hz"
            else:
                source += " · 缺生产频带"
            panels = None
            try:
                from ...core.mfast_panels import load_panels
                panels = load_panels(rec, prod_info,
                                     getattr(self.cfg, "mfast_root", "") or "")
            except Exception:  # noqa: BLE001 - 六联图失败不影响体检
                LOG.warning("MFAST 六联图数据读取失败", exc_info=True)
            return {
                "state": "ok",
                "source": source,
                "rows": rows,
                "panels": panels,
                "summary": summary,
                "surface": surface,
                "sharpness": sharp,
                "note": note,
                "qc": qcd,
                "prod": prod_info,
                "cross": {"phi": cross[0], "dt": cross[1]},
            }

        th = CheckThread(record_id, work, parent=self)
        th.ok.connect(self._on_check_ok)
        th.failed.connect(self._on_check_failed)
        th.progress.connect(lambda msg, frac: self.status_left.setText(f"检查：{msg}"))
        th.finished.connect(th.deleteLater)
        self._check_thread = th
        th.start()

    def _show_mfast_panels(self, panels: dict | None) -> None:
        """检查模式：显示自绘六联图；没有数值文件时回退到散点稳定性图。"""
        data = None
        if panels:
            data = dict(panels)
            wf = self.current_wf
            if wf is not None and not data.get("raw"):
                # 只有 MFAST .e/.n/.z 读不到时才退回 cut 原始 SAC
                data["raw"] = {"t": wf.t, "e": wf.e, "n": wf.n, "z": wf.z,
                               "s_pick": getattr(self.current, "s_pick", None)}
        self.result_panel.set_mfast_panels(data)

    def _apply_check_state(self, state: str, text: str, prod: dict | None = None) -> None:
        """no_prod / no_entry / no_data 的统一空态（不画假稳定性）。"""
        self._last_check_payload = {"record_id": self.current.id if self.current else "",
                                    "state": state, "prod": prod or {}, "summary": {}}
        self._show_mfast_panels(None)
        self.result_panel.set_stability([], {}, "")
        self.result_panel.set_check_surface({}, prod=prod or {}, sharpness={})
        self.status_left.setText(text)

    def _stop_check_thread(self, timeout_ms: int = 800) -> None:
        """请求中断并短暂等待；超时就把线程挂到孤儿表，关窗时统一等。

        ⚠ 旧实现 wait(3000) 在 GUI 线程同步阻塞（冷启动建索引时实测卡 3 s），
        超时后还直接置 None ⇒ 关窗时 _stop_threads 找不到它 ⇒ abort。
        v0.18 起：映射改为只扫本站目录（~90 ms），这里再兜一层。
        """
        th = getattr(self, "_check_thread", None)
        if th is None:
            return
        try:
            th.requestInterruption()
        except RuntimeError:          # C++ 对象已 deleteLater：没什么可等的
            self._check_thread = None
            return
        try:
            running = th.isRunning()
        except RuntimeError:
            running = False
        if running:
            # 不在 GUI 线程 wait（冷启动实测会卡 3 s）；挂孤儿表，关窗时统一等
            from ..threads import orphan_thread
            orphan_thread(self, th, request=False)
        self._check_thread = None

    # ------------------------------------------------------------------
    # 结果回填
    # ------------------------------------------------------------------
    def _on_check_ok(self, record_id: str, payload: dict) -> None:
        # 旧线程晚到的结果：新检查已启动 ⇒ sender 不是当前线程，丢弃
        try:
            if self.sender() is not None and self.sender() is not self._check_thread:
                return
        except RuntimeError:          # sender 的 C++ 对象已析构
            return
        # 留一份给脚本/测试核对（生产解、窗数、来源、体检结论）
        self._last_check_payload = {"record_id": record_id, **(payload or {})}
        if not self._check_mode():
            return                      # 已切出检查模式：不要把检查面写进测量模式
        if self.current is None or record_id != self.current.id:
            return                      # 切记录了：丢掉这条结果
        payload = payload or {}
        state = payload.get("state", "ok")
        prod = payload.get("prod") or {}
        if state != "ok":
            text = {
                "no_prod": "该记录不在生产表（无 A/B 生产测量）—— 不显示稳定性/目标函数",
                "no_entry": "生产表有这一行，但找不到对应的 .res/.clustxy（映射失败）",
                "no_data": "缺少可用的 .clustxy —— 无法评估窗稳定性",
            }.get(state, payload.get("source") or "检查无数据")
            self._apply_check_state(state, text, prod=prod)
            if payload.get("source") and state != "no_data":
                self.status_left.setText(f"{text}：{payload['source']}")
            return
        summary = payload.get("summary") or {}
        source = payload.get("source") or ""
        qc = payload.get("qc") or {}
        self._show_mfast_panels(payload.get("panels"))
        self.result_panel.set_stability(payload.get("rows") or [], summary, source)
        self.result_panel.set_check_surface(
            payload.get("surface") or {},
            prod=prod,
            sharpness=payload.get("sharpness") or {},
        )
        n = summary.get("n", 0)
        nulls = summary.get("n_null", 0)
        phi_dev = summary.get("prod_phi_dev")
        dt_dev = summary.get("prod_dt_dev")
        label = qc.get("level_label") or qc.get("level") or "—"
        bits = [f"检查完成：{label}"]
        if phi_dev is not None:
            bits.append(f"φ离散 {float(summary.get('phi_spread') or 0):.1f}°")
            bits.append(f"生产偏离 {float(phi_dev):.1f}°")
        if dt_dev is not None:
            bits.append(f"δt离散 {float(summary.get('dt_spread') or 0) * 1000:.0f} ms")
        bits.append(f"窗 {n}（null {nulls}）")
        reasons = qc.get("reasons") or []
        if reasons:
            bits.append("；".join(reasons[:3]))
        if payload.get("note"):
            bits.append(payload["note"])
        self.status_left.setText(" · ".join(bits))

    def _on_check_failed(self, record_id: str, message: str) -> None:
        try:
            if self.sender() is not None and self.sender() is not self._check_thread:
                return
        except RuntimeError:
            return
        if not self._check_mode():
            return
        if self.current is None or record_id != self.current.id:
            return
        self._show_mfast_panels(None)
        self.result_panel.set_stability([], {}, "")
        self.status_left.setText(f"检查失败：{message.splitlines()[0]}")
