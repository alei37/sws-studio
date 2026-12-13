"""matplotlib 出图（导出/打印用；交互图走前端 Canvas）。

口径要求：**与桌面版 v0.35.2 的图画同一份数据**（``plotdata`` 的输出），
因此这里的函数只做「画」，不做任何物理计算。

全部返回 ``bytes``（SVG/PNG），由路由直接回给浏览器 ``<img>`` 或下载。
"""
from __future__ import annotations

import io
import logging

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402

LOG = logging.getLogger("swsstudio.web.plotting")

#: 中文字体回退链（缺字时不出方框；按顺序取第一个存在的）
_CJK = ["Noto Sans CJK SC", "Noto Sans SC", "WenQuanYi Micro Hei", "WenQuanYi Zen Hei",
        "Source Han Sans SC", "Microsoft YaHei", "SimHei", "DejaVu Sans"]


def _apply_style() -> None:
    plt.rcParams["font.sans-serif"] = _CJK
    plt.rcParams["axes.unicode_minus"] = False
    plt.rcParams["svg.fonttype"] = "none"      # SVG 保留文字（可搜索/可编辑）
    plt.rcParams["figure.facecolor"] = "white"
    plt.rcParams["axes.facecolor"] = "white"


_apply_style()

INK = "#1b2530"
DIM = "#5d6b7a"
GRID = "#d8e0e8"
ACCENT = "#0288d1"
FAST = "#00838f"
SLOW = "#c2185b"
BAD = "#c62828"
WARN = "#ef6c00"


def _fig(w: float, h: float) -> Figure:
    fig = Figure(figsize=(w, h), dpi=110, facecolor="white")
    return fig


def _to_bytes(fig: Figure, fmt: str = "svg") -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format=fmt, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return buf.getvalue()


def _style_ax(ax, xlabel="", ylabel="", title=""):
    ax.grid(True, ls=":", color=GRID, lw=0.6)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    for sp in ("left", "bottom"):
        ax.spines[sp].set_color(DIM)
    ax.tick_params(labelsize=7, colors=DIM)
    if xlabel:
        ax.set_xlabel(xlabel, fontsize=8, color=DIM)
    if ylabel:
        ax.set_ylabel(ylabel, fontsize=8, color=DIM)
    if title:
        ax.set_title(title, fontsize=9, color=INK, pad=4)


# ---------------------------------------------------------------- 快慢波
def fs_svg(data: dict, fmt: str = "svg", title: str = "") -> bytes:
    """快慢波：上=原始（fast 实线 / slow 虚线），下=校正后（fast / slow(δt)）。"""
    t = np.asarray(data.get("t") or [])
    if t.size == 0:
        return _empty_svg("没有快慢波数据", fmt)
    fig = _fig(6.4, 4.4)
    ax1 = fig.add_subplot(2, 1, 1)
    ax2 = fig.add_subplot(2, 1, 2, sharex=ax1)
    fast = np.asarray(data.get("fast") or [], dtype=float)
    slow = np.asarray(data.get("slow") or [], dtype=float)
    aligned = np.asarray(data.get("slowAligned") or [], dtype=float)
    # ⚠ 纵轴不能写死 ±1：payload 只按 |fast| 归一化，slow/校正后幅值可远超 1
    #   （实测 dt=0.3 s 时 1.85 倍）；另外 slow_adv 末尾 tail 点是 interp 的边界
    #   填充（会被画成一条假平坦线）⇒ 从这里裁掉。
    tail = max(0, int(data.get("alignTail") or 0))
    if tail and aligned.size > tail:
        t_al, aligned_plot = t[:-tail], aligned[:-tail]
    else:
        t_al, aligned_plot = t, aligned
    amp = max([1e-9] + [float(np.nanmax(np.abs(a))) for a in (fast, slow, aligned) if a.size])
    ylim = amp * 1.08
    ax1.plot(t, fast, color=INK, lw=1.0, label="fast")
    ax1.plot(t, slow, color=SLOW, lw=0.9, ls="--", label="slow")
    ax2.plot(t, fast, color=INK, lw=1.0, label="fast")
    if aligned_plot.size:
        ax2.plot(t_al, aligned_plot, color=ACCENT, lw=1.2, label="slow (δt)")
    sp = data.get("sPick")
    for ax in (ax1, ax2):
        ax.set_ylim(-ylim, ylim)
        if sp is not None:
            ax.axvline(float(sp), color="#888", lw=0.8, ls="--")
    _style_ax(ax1, "", "rel. amp.", (title + "  ") + "原始 fast / slow")
    _style_ax(ax2, "time (s)", "rel. amp.", "校正后（峰对峰 = 可信）")
    ax1.legend(fontsize=7, frameon=False, ncol=2, loc="upper right")
    ax2.legend(fontsize=7, frameon=False, ncol=2, loc="upper right")
    fig.tight_layout(h_pad=0.6)
    return _to_bytes(fig, fmt)


# ---------------------------------------------------------------- 质点运动
def motion_svg(data: dict, fmt: str = "svg", title: str = "") -> bytes:
    if not data:
        return _empty_svg("没有质点运动数据", fmt)
    fig = _fig(6.0, 3.0)
    for i, key in enumerate(("raw", "corrected")):
        ax = fig.add_subplot(1, 2, i + 1)
        seg = data.get(key)
        if seg:
            x = np.asarray(seg.get("slow") or [])
            y = np.asarray(seg.get("fast") or [])
            if x.size and y.size:
                ax.plot(x, y, color=INK, lw=0.8)
        ax.set_xlim(-1.05, 1.05)
        ax.set_ylim(-1.05, 1.05)
        ax.set_aspect("equal", adjustable="box")
        _style_ax(ax, "slow", "fast" if i == 0 else "",
                  "原始" if i == 0 else "校正后（应接近直线）")
    if title:
        fig.suptitle(title, fontsize=9, color=INK)
    fig.tight_layout()
    return _to_bytes(fig, fmt)


# ---------------------------------------------------------------- λ² 面
def surface_svg(data: dict, fmt: str = "svg", title: str = "") -> bytes:
    if not data or not data.get("z"):
        return _empty_svg("没有目标函数面", fmt)
    phis = np.asarray(data["phi"])
    lag = np.asarray(data["lag"])
    z = np.asarray(data["z"], dtype=float)
    fig = _fig(5.2, 4.2)
    ax = fig.add_subplot(1, 1, 1)
    xy = ax.pcolormesh(lag, phis, z, cmap="viridis_r", shading="auto")
    cb = fig.colorbar(xy, ax=ax, fraction=0.046, pad=0.03)
    cb.ax.tick_params(labelsize=6, colors=DIM)
    levels = np.linspace(float(data.get("vmin") or z.min()),
                         float(data.get("vmax") or z.max()), 8)[1:-1]
    if levels.size:
        try:
            ax.contour(lag, phis, z, levels=levels, colors="white",
                       linewidths=0.5, alpha=0.7)
        except Exception:  # noqa: BLE001
            pass
    best = data.get("best") or {}
    if best.get("lag") is not None:
        ax.plot([best["lag"]], [best["phi"]], "x", color="white", ms=9, mew=2)
        ax.plot([best["lag"]], [best["phi"]], "x", color=BAD, ms=5, mew=1.5)
    _style_ax(ax, "δt (s)", "φ (°)", title or "λ² 目标函数面")
    ax.set_ylim(0, 180)
    fig.tight_layout()
    return _to_bytes(fig, fmt)


# ---------------------------------------------------------------- 稳定性
def stability_svg(data: dict, fmt: str = "svg", title: str = "") -> bytes:
    """窗口稳定性：上 φ 相对生产解，下 δt；**固定坐标**（0–30 s / ±90° / 0–1 s）。"""
    rows = data.get("rows") or []
    fig = _fig(6.2, 4.6)
    ax1 = fig.add_subplot(2, 1, 1)
    ax2 = fig.add_subplot(2, 1, 2)
    fixed = data.get("fixed") or {}
    if rows:
        wbeg = [r["wbeg"] for r in rows if r.get("wbeg") is not None and r.get("phiRel") is not None]
        yphi = [r["phiRel"] for r in rows if r.get("wbeg") is not None and r.get("phiRel") is not None]
        ax1.errorbar(wbeg, yphi,
                     yerr=[r.get("dphi") or 0.0 for r in rows
                           if r.get("wbeg") is not None and r.get("phiRel") is not None],
                     fmt="o", ms=3, color=FAST, ecolor=GRID, elinewidth=0.6, capsize=0)
        wend = [r["wend"] for r in rows if r.get("wend") is not None and r.get("dt") is not None]
        ydt = [r["dt"] for r in rows if r.get("wend") is not None and r.get("dt") is not None]
        ax2.errorbar(wend, ydt,
                     yerr=[r.get("ddt") or 0.0 for r in rows
                           if r.get("wend") is not None and r.get("dt") is not None],
                     fmt="o", ms=3, color=SLOW, ecolor=GRID, elinewidth=0.6, capsize=0)
    if data.get("refPhi") is not None:
        ax1.axhline(0.0, color=BAD, lw=1.0, ls="--")
    if data.get("prodDt") is not None:
        ax2.axhline(float(data["prodDt"]), color=BAD, lw=1.0, ls="--")
    ax1.set_xlim(fixed.get("xMin", 0.0), fixed.get("xMax", 30.0))
    ax1.set_ylim(fixed.get("phiMin", -90.0), fixed.get("phiMax", 90.0))
    ax2.set_xlim(fixed.get("xMin", 0.0), fixed.get("xMax", 30.0))
    ax2.set_ylim(fixed.get("dtMin", 0.0), fixed.get("dtMax", 1.0))
    _style_ax(ax1, "", "φ − 生产解 (°)", title or "窗口稳定性：φ")
    _style_ax(ax2, "窗时间 (s)", "δt (s)", "窗口稳定性：δt")
    summary = data.get("summary") or {}
    txt = (f"窗 {summary.get('n', 0)}（null {summary.get('n_null', 0)}）· "
           f"φ 中位 {summary.get('phi_median')}° · δt 中位 "
           f"{(summary.get('dt_median') or 0) * 1000:.0f} ms")
    fig.suptitle(txt, fontsize=8, color=DIM)
    fig.tight_layout(h_pad=0.8)
    return _to_bytes(fig, fmt)


# ---------------------------------------------------------------- 六联（MFAST 版式）
def six_svg(panels: dict, fmt: str = "svg", title: str = "") -> bytes:
    """MFAST ``ass_plot6`` 版式的六联图（fs / error / wind / clusters / raw / rt）。

    数据来自 ``core.mfast_panels.load_panels``；这里只排版。
    """
    fig = _fig(8.6, 9.0)
    gs = fig.add_gridspec(3, 2, height_ratios=[1.5, 1.0, 1.15], hspace=0.45,
                          wspace=0.3, left=0.06, right=0.98, top=0.95, bottom=0.05)
    gmt = panels.get("gmt") or {}
    meta = panels.get("meta") or {}
    suptitle = (title or f"{meta.get('event', '')} {meta.get('station', '')}  "
                f"fast={_fmt(meta.get('phi'))}° dt={_fmt(meta.get('dt'))}s "
                f"grade={meta.get('grade') or '—'}")
    fig.suptitle(suptitle, fontsize=9, color=INK)
    _six_fs(fig, gs[0, 0].subgridspec(2, 2, hspace=0.5, wspace=0.3), panels, gmt)
    _six_error(fig.add_subplot(gs[0, 1]), panels, gmt)
    _six_wind(fig, gs[1, 0].subgridspec(2, 1, hspace=0.6), panels, gmt)
    _six_clusters(fig.add_subplot(gs[1, 1]), panels, gmt)
    _six_raw(fig.add_subplot(gs[2, 0]), panels, gmt)
    _six_rt(fig.add_subplot(gs[2, 1]), panels, gmt)
    return _to_bytes(fig, fmt)


def _fmt(v) -> str:
    try:
        return f"{float(v):.2f}"
    except (TypeError, ValueError):
        return "—"


def _six_fs(fig, subs, d, gmt):
    sf, ss = d.get("sf"), d.get("ss")
    ssc = d.get("ssc")
    pm, pmc = d.get("pm"), d.get("pmc")
    ax1 = fig.add_subplot(subs[0, 0])
    ax2 = fig.add_subplot(subs[0, 1])
    ax3 = fig.add_subplot(subs[1, 0])
    ax4 = fig.add_subplot(subs[1, 1])
    if sf is not None and ss is not None:
        t = np.asarray(sf)[:, 0]
        ax1.plot(t, np.asarray(sf)[:, 1], color=INK, lw=0.9, label="fast")
        ax1.plot(t, np.asarray(ss)[:, 1], color=ACCENT, lw=0.9, ls="--", label="slow")
        if ssc is not None:
            ax2.plot(np.asarray(ssc)[:, 0], np.asarray(sf)[:, 1], color=INK, lw=0.9)
            ax2.plot(np.asarray(ssc)[:, 0], np.asarray(ssc)[:, 1], color="#5bb8e8", lw=0.9)
        for ax in (ax1, ax2):
            _shade_span(ax, gmt.get("wbeg"), gmt.get("wend"))
            if gmt.get("spick") is not None:
                ax.axvline(float(gmt["spick"]), color=INK, lw=0.7, ls="--")
            ax.set_xlim(t[0], t[-1])
            ax.set_ylim(-1.05, 1.05)
        _style_ax(ax1, "", "rel. amp.", "原始 fast/slow")
        _style_ax(ax2, "", "", "校正后")
        ax1.legend(fontsize=6, frameon=False, ncol=2)
    for ax, arr, lab in ((ax3, pm, "PM"), (ax4, pmc, "PM 校正")):
        if arr is not None and np.asarray(arr).shape[1] >= 2:
            a = np.asarray(arr)
            ax.plot(a[:, 0], a[:, 1], color=INK, lw=0.7)
        ax.set_xlim(-1.05, 1.05)
        ax.set_ylim(-1.05, 1.05)
        ax.set_aspect("equal", adjustable="box")
        _style_ax(ax, "slow", "fast", lab)


def _shade_span(ax, beg, end):
    try:
        beg, end = float(beg), float(end)
    except (TypeError, ValueError):
        return
    if end > beg:
        ax.axvspan(beg, end, color="#e2e2e2", lw=0, zorder=0)


def _six_error(ax, d, gmt):
    err = d.get("error")
    if err is None:
        _empty_ax(ax, "无 .error")
        return
    e = np.asarray(err)
    lag, phi, z = e[:, 0], e[:, 1], e[:, 2]
    ulag, uphi = np.unique(lag), np.unique(phi)
    try:
        if ulag.size * uphi.size == z.size:
            Z = z.reshape(uphi.size, ulag.size)
            # ⚠ GMT 里 λ² 是绝对阈值；这里先按相对值（最小 + 0.1/0.25/0.5/1/2）
            # 再加几条绝对线，否则整片超阈会变成一整块蓝色（v1.0-alpha 踩过）
            zmin = float(np.nanmin(Z))
            rel = [zmin + x for x in (0.1, 0.25, 0.5, 1.0, 2.0)]
            levels = sorted({round(v, 4) for v in rel if v < float(np.nanmax(Z))})
            if levels:
                ax.contour(ulag, uphi, Z, levels=levels, colors=DIM, linewidths=0.6)
        else:
            ax.tricontour(lag, phi, z, levels=8, colors=DIM, linewidths=0.5)
    except Exception:  # noqa: BLE001
        LOG.debug("error 等值线失败", exc_info=True)
    if gmt.get("tlag_scale") is not None:
        ax.set_xlim(0, float(gmt["tlag_scale"]))
    ax.set_ylim(-90, 90)
    meta = d.get("meta") or {}
    if meta.get("dt") is not None and meta.get("phi") is not None:
        ax.plot([abs(float(meta["dt"]))], [float(meta["phi"]) % 180 - 90], "x",
                color=ACCENT, ms=7, mew=1.5)
    _style_ax(ax, "δt (s)", "fast direction (°)", "λ² 误差面")


def _six_wind(fig, subs, d, gmt):
    c = d.get("clustxy")
    soln = d.get("soln")
    ax1 = fig.add_subplot(subs[0])
    ax2 = fig.add_subplot(subs[1])
    if c is None:
        _empty_ax(ax1, "无 .clustxy")
        return
    a = np.asarray(c)
    ax1.errorbar(a[:, 0], a[:, 3], yerr=np.abs(a[:, 4]), fmt="o", ms=2.2, color=INK,
                 ecolor=GRID, elinewidth=0.5)
    ax2.errorbar(a[:, 0], a[:, 5], yerr=np.abs(a[:, 6]), fmt="o", ms=2.2, color=INK,
                 ecolor=GRID, elinewidth=0.5)
    if soln is not None:
        s = np.asarray(soln)
        if s.ndim == 2 and s.shape[1] >= 3:
            ax1.plot(s[:, 0], s[:, 2], "x", color=ACCENT, ms=7, mew=1.4)
            ax2.plot(s[:, 0], s[:, 1], "x", color=ACCENT, ms=7, mew=1.4)
    ax1.set_ylim(-90, 90)
    _style_ax(ax1, "", "φ (°)", "φ vs 窗号")
    _style_ax(ax2, "window number", "δt (s)", "δt vs 窗号")


def _six_clusters(ax, d, gmt):
    c = d.get("clustxy")
    cl = d.get("clusters")
    soln = d.get("soln")
    if c is not None:
        a = np.asarray(c)
        ax.scatter(a[:, 5], a[:, 3], s=3, color=INK, linewidths=0)
    if cl is not None:
        a = np.asarray(cl)
        if a.ndim == 2 and a.shape[1] >= 2:
            ax.scatter(a[:, 0], a[:, 1], marker="^", s=16, facecolors="none",
                       edgecolors=BAD, linewidths=0.8)
    if soln is not None:
        s = np.asarray(soln)
        if s.ndim == 2 and s.shape[1] >= 3:
            ax.plot(s[:, 1], s[:, 2], "x", color=ACCENT, ms=7, mew=1.5)
    if gmt.get("tlag_scale") is not None:
        ax.set_xlim(0, float(gmt["tlag_scale"]))
    ax.set_ylim(-90, 90)
    _style_ax(ax, "δt (s)", "φ (°)", "聚类")


def _six_raw(ax, d, gmt):
    raw = d.get("raw")
    if not raw:
        _empty_ax(ax, "无原始波形")
        return
    t = np.asarray(raw["t"])
    x0, x1 = _raw_xlim(gmt, t)
    for i, comp in enumerate(("e", "n", "z")):
        v = np.asarray(raw[comp], dtype=float)
        m = np.max(np.abs(v)) or 1.0
        ax.plot(t, v / m * 0.8 + (2 - i) * 1.6, color=INK, lw=0.6)
        ax.text(x0, (2 - i) * 1.6 + 0.95, comp.upper(), fontsize=6, color=INK)
    _shade_span(ax, gmt.get("wbeg"), gmt.get("wend"))
    if gmt.get("spick") is not None:
        ax.axvline(float(gmt["spick"]), color=INK, lw=0.7, ls="--")
    ax.set_xlim(x0, x1)
    ax.set_yticks([])
    _style_ax(ax, "seconds", "", "原始 E/N/Z")


def _raw_xlim(gmt, t):
    w1, w4 = gmt.get("w1"), gmt.get("w4")
    if w1 is not None and w4 is not None:
        return max(float(t[0]), float(w1) - 1.2), min(float(t[-1]), float(w4) + 1.8)
    return float(t[0]), float(t[-1])


def _six_rt(ax, d, gmt):
    traces = (("sro", "Radial"), ("sto", "Transverse"),
              ("src", "Corrected P"), ("stc", "Corrected T"))
    drawn = []
    t_first = None
    for i, (k, lab) in enumerate(traces):
        a = d.get(k)
        if a is None:
            continue
        arr = np.asarray(a)
        if arr.ndim != 2 or arr.shape[1] < 2:
            continue
        t = arr[:, 0]
        if k == "src":
            t = t + float((d.get("meta") or {}).get("dt") or 0.0)
        if t_first is None:
            t_first = t
        v = arr[:, 1]
        m = np.max(np.abs(v)) or 1.0
        ax.plot(t, v / m * 0.8 + (3 - i) * 1.6, color=INK, lw=0.6)
        drawn.append(((3 - i) * 1.6 + 0.95, lab))
    if t_first is None:
        _empty_ax(ax, "无 .sro/.sto/.src/.stc")
        return
    x0, x1 = _raw_xlim(gmt, t_first)
    for y, lab in drawn:
        ax.text(x0, y, lab, fontsize=6, color=INK)
    _shade_span(ax, gmt.get("wbeg"), gmt.get("wend"))
    if gmt.get("spick") is not None:
        ax.axvline(float(gmt["spick"]), color=INK, lw=0.7, ls="--")
    ax.set_xlim(x0, x1)
    ax.set_yticks([])
    _style_ax(ax, "seconds", "", "径向/横向/校正")


def _empty_ax(ax, text):
    ax.text(0.5, 0.5, text, ha="center", va="center", fontsize=7, color=DIM,
            transform=ax.transAxes)
    ax.set_xticks([])
    ax.set_yticks([])


def _empty_svg(text: str, fmt: str = "svg") -> bytes:
    fig = _fig(3.2, 1.6)
    ax = fig.add_subplot(1, 1, 1)
    _empty_ax(ax, text)
    fig.tight_layout()
    return _to_bytes(fig, fmt)