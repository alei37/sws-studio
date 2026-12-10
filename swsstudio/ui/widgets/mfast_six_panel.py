"""自绘 MFAST 六联图（fs / error / wind / clusters / raw / rt）。

不是显示 MFAST 的 EPS，而是读 MFAST 的数值文件（``.sf/.ss``、``.error``、
``.clustxy``、``.clusters``、``.sro/.sto/.src/.stc``）用 matplotlib 重画；
版式模仿 ``ass_plot6``，不可交互，只用于审核。
"""
from __future__ import annotations

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure
from PySide6.QtWidgets import QVBoxLayout, QWidget

_BLACK = "#111111"
_GREY = "#777777"
_RED = "#d62728"
_BLUE = "#1565c0"


def _style(ax, xlabel="", ylabel="", title=""):
    ax.set_facecolor("white")
    ax.tick_params(labelsize=6.5, colors=_BLACK, length=2, width=0.6)
    for sp in ax.spines.values():
        sp.set_color(_BLACK)
        sp.set_linewidth(0.6)
    if xlabel:
        ax.set_xlabel(xlabel, fontsize=7, color=_BLACK, labelpad=1)
    if ylabel:
        ax.set_ylabel(ylabel, fontsize=7, color=_BLACK, labelpad=1)
    if title:
        ax.set_title(title, fontsize=7.5, color=_BLACK, pad=2)
    ax.grid(False)


class MfastSixPanel(QWidget):
    """六联图容器（matplotlib canvas；不可交互）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.fig = Figure(figsize=(10.5, 11.0), dpi=100, facecolor="white")
        self.canvas = FigureCanvas(self.fig)
        lay.addWidget(self.canvas, 1)

    def clear(self) -> None:
        self.fig.clear()
        self.canvas.draw_idle()

    def set_data(self, data: dict | None) -> None:
        self.fig.clear()
        if not data:
            self.canvas.draw_idle()
            return
        self._draw(data)
        self.canvas.draw_idle()

    # ------------------------------------------------------------------
    def _draw(self, d: dict) -> None:
        gs = self.fig.add_gridspec(3, 2, height_ratios=[1.45, 1.0, 1.15],
                                   hspace=0.42, wspace=0.28,
                                   left=0.07, right=0.98, top=0.94, bottom=0.05)
        meta = d.get("meta") or {}
        gmt = d.get("gmt") or {}
        title = (f"{meta.get('event', '')}  {meta.get('station', '')}   "
                 f"fast={_fmt(meta.get('phi'), '°')}  "
                 f"dt={_fmt(meta.get('dt'), 's')}  "
                 f"grade={meta.get('grade') or '—'}")
        self.fig.suptitle(title, fontsize=9, color=_BLACK, y=0.985)

        self._panel_fs(gs[0, 0].subgridspec(2, 2, hspace=0.45, wspace=0.28), d, gmt)
        self._panel_error(self.fig.add_subplot(gs[0, 1]), d, gmt)
        self._panel_wind(gs[1, 0].subgridspec(2, 1, hspace=0.55), d, gmt)
        self._panel_clusters(self.fig.add_subplot(gs[1, 1]), d, gmt)
        self._panel_raw(self.fig.add_subplot(gs[2, 0]), d, gmt)
        self._panel_rt(self.fig.add_subplot(gs[2, 1]), d, gmt)

    # ------------------------------------------------------------------
    def _panel_fs(self, subs, d, gmt):
        sf, ss = d.get("sf"), d.get("ss")
        ssc = d.get("ssc")
        pm, pmc = d.get("pm"), d.get("pmc")
        wbeg, wend = gmt.get("wbeg"), gmt.get("wend")
        spick = gmt.get("spick")
        ax1 = self.fig.add_subplot(subs[0, 0])
        ax2 = self.fig.add_subplot(subs[0, 1])
        ax3 = self.fig.add_subplot(subs[1, 0])
        ax4 = self.fig.add_subplot(subs[1, 1])
        if sf is not None and ss is not None:
            t = sf[:, 0]
            ax1.plot(t, sf[:, 1], color=_BLACK, lw=0.9, label="fast")
            ax1.plot(t, ss[:, 1], color=_BLUE, lw=0.9, ls="--", label="slow")
            if ssc is not None:
                ax2.plot(ssc[:, 0], sf[:, 1], color=_BLACK, lw=0.9)
                ax2.plot(ssc[:, 0], ssc[:, 1], color="#64b5f6", lw=0.9)
            for ax in (ax1, ax2):
                _shade(ax, wbeg, wend)
                _sline(ax, spick)
                ax.set_xlim(t[0], t[-1])
                ax.set_ylim(-1.05, 1.05)
            _style(ax1, "", "rel. amp.", "Original")
            _style(ax2, "", "", "Corrected")
            ax1.legend(fontsize=5.5, loc="upper right", frameon=False, ncol=2)
        else:
            _empty(ax1, "no .sf/.ss")
            _empty(ax2, "")
        for ax, arr, lab in ((ax3, pm, "PM"), (ax4, pmc, "PM corrected")):
            if arr is not None and arr.shape[1] >= 2:
                ax.plot(arr[:, 0], arr[:, 1], color=_BLACK, lw=0.7)
            else:
                _empty(ax, "no " + lab)
            ax.set_xlim(-1.05, 1.05)
            ax.set_ylim(-1.05, 1.05)
            ax.set_aspect("equal", adjustable="box")
            _style(ax, "slow", "fast", lab)

    def _panel_error(self, ax, d, gmt):
        err = d.get("error")
        tscale = gmt.get("tlag_scale")
        if err is not None and err.shape[1] >= 3:
            lag, phi, z = err[:, 0], err[:, 1], err[:, 2]
            ulag, uphi = np.unique(lag), np.unique(phi)
            if ulag.size * uphi.size == z.size:
                Z = z.reshape(uphi.size, ulag.size)
                levels = sorted({1, 2, 5, 10, 15, 20, 30})
                try:
                    cs = ax.contour(ulag, uphi, Z, levels=levels,
                                    colors=_GREY, linewidths=0.5)
                    ax.clabel(cs, inline=True, fontsize=4.5, fmt="%g")
                except Exception:  # noqa: BLE001
                    pass
            else:
                ax.tricontour(lag, phi, z, levels=8, colors=_GREY, linewidths=0.5)
            if tscale:
                ax.set_xlim(0, float(tscale))
            ax.set_ylim(-90, 90)
            m = d.get("meta") or {}
            if m.get("dt") is not None and m.get("phi") is not None:
                ax.plot([abs(float(m["dt"]))], [float(m["phi"]) % 180.0 - 90.0],
                        "x", color=_BLUE, ms=7, mew=1.5)
            _style(ax, "δt (s)", "fast direction (°)", "λ² error surface")
        else:
            _empty(ax, "no .error")

    def _panel_wind(self, subs, d, gmt):
        c = d.get("clustxy")
        soln = d.get("soln")
        ax1 = self.fig.add_subplot(subs[0])
        ax2 = self.fig.add_subplot(subs[1])
        if c is None or c.shape[1] < 7:
            _empty(ax1, "no .clustxy")
            _empty(ax2, "")
            return
        win = c[:, 0]
        ax1.errorbar(win, c[:, 3], yerr=np.abs(c[:, 4]), fmt="o", ms=2.2,
                     color=_BLACK, ecolor=_GREY, elinewidth=0.5, capsize=0)
        ax2.errorbar(win, c[:, 5], yerr=np.abs(c[:, 6]), fmt="o", ms=2.2,
                     color=_BLACK, ecolor=_GREY, elinewidth=0.5, capsize=0)
        if soln is not None and soln.shape[1] >= 3:
            ax1.plot(soln[:, 0], soln[:, 2], "x", color=_BLUE, ms=7, mew=1.4)
            ax2.plot(soln[:, 0], soln[:, 1], "x", color=_BLUE, ms=7, mew=1.4)
        _style(ax1, "", "φ (°)", "φ vs window")
        _style(ax2, "window number", "δt (s)", "δt vs window")
        ax1.set_ylim(-90, 90)

    def _panel_clusters(self, ax, d, gmt):
        c = d.get("clustxy")
        cl = d.get("clusters")
        soln = d.get("soln")
        if c is not None and c.shape[1] >= 7:
            ax.scatter(c[:, 5], c[:, 3], s=3, color=_BLACK, linewidths=0)
        if cl is not None and cl.shape[1] >= 2:
            ax.scatter(cl[:, 0], cl[:, 1], marker="^", s=16,
                       facecolors="none", edgecolors=_RED, linewidths=0.8)
        if soln is not None and soln.shape[1] >= 3:
            ax.plot(soln[:, 1], soln[:, 2], "x", color=_BLUE, ms=7, mew=1.5)
        tscale = gmt.get("tlag_scale")
        if tscale:
            ax.set_xlim(0, float(tscale))
        ax.set_ylim(-90, 90)
        _style(ax, "δt (s)", "φ (°)", "clusters")

    def _panel_raw(self, ax, d, gmt):
        raw = d.get("raw")
        if not raw:
            _empty(ax, "no raw waveform")
            return
        t = np.asarray(raw["t"])
        x0, x1 = _raw_xlim(gmt, t, raw.get("s_pick"))
        comps = (("e", "E"), ("n", "N"), ("z", "Z"))
        for i, (k, lab) in enumerate(comps):
            v = np.asarray(raw[k], dtype=float)
            m = np.max(np.abs(v)) or 1.0
            ax.plot(t, v / m * 0.8 + (2 - i) * 1.6, color=_BLACK, lw=0.7)
            ax.text(x0, (2 - i) * 1.6 + 0.95, lab, fontsize=6, color=_BLACK)
        _shade(ax, gmt.get("wbeg"), gmt.get("wend"))
        _sline(ax, gmt.get("spick") or raw.get("s_pick"))
        ax.set_xlim(x0, x1)
        ax.set_yticks([])
        _style(ax, "seconds", "", "raw E/N/Z")

    def _panel_rt(self, ax, d, gmt):
        traces = (("sro", "Radial"), ("sto", "Transverse"),
                  ("src", "Corrected P"), ("stc", "Corrected T"))
        t0 = None
        drawn = []
        for i, (k, lab) in enumerate(traces):
            a = d.get(k)
            if a is None or a.shape[1] < 2:
                continue
            t = a[:, 0]
            if k == "src":
                t = t + float((d.get("meta") or {}).get("dt") or 0.0)
            t0 = t if t0 is None else t0
            v = a[:, 1]
            m = np.max(np.abs(v)) or 1.0
            ax.plot(t, v / m * 0.8 + (3 - i) * 1.6, color=_BLACK, lw=0.7)
            drawn.append(((3 - i) * 1.6 + 0.95, lab))
        if t0 is None:
            _empty(ax, "no .sro/.sto/.src/.stc")
            return
        x0, x1 = _raw_xlim(gmt, t0, gmt.get("spick"))
        for y, lab in drawn:
            ax.text(x0, y, lab, fontsize=5.8, color=_BLACK)
        _shade(ax, gmt.get("wbeg"), gmt.get("wend"))
        _sline(ax, gmt.get("spick"))
        ax.set_xlim(x0, x1)
        ax.set_yticks([])
        _style(ax, "seconds", "", "radial / transverse / corrected")


# ---------------------------------------------------------------- helpers
def _fmt(v, unit=""):
    try:
        return f"{float(v):.2f}{unit}"
    except (TypeError, ValueError):
        return "—"


def _shade(ax, beg, end):
    try:
        beg, end = float(beg), float(end)
    except (TypeError, ValueError):
        return
    if end > beg:
        ax.axvspan(beg, end, color="#d9d9d9", lw=0, zorder=0)


def _sline(ax, sp):
    try:
        sp = float(sp)
    except (TypeError, ValueError):
        return
    ax.axvline(sp, color=_BLACK, lw=0.7, ls="--")


def _raw_xlim(gmt, t, spick):
    w1, w4 = gmt.get("w1"), gmt.get("w4")
    if w1 is not None and w4 is not None:
        return max(float(t[0]), float(w1) - 1.2), min(float(t[-1]), float(w4) + 1.8)
    sp = spick if spick is not None else float(t[0])
    return max(float(t[0]), sp - 1.5), min(float(t[-1]), sp + 4.0)


def _empty(ax, text):
    ax.text(0.5, 0.5, text, ha="center", va="center", fontsize=7,
            color=_GREY, transform=ax.transAxes)
    ax.set_xticks([])
    ax.set_yticks([])
