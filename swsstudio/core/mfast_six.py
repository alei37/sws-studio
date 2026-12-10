"""MFAST 原生六联图（ass_plot6 合成图）的定位与栅格化。

MFAST 的 ``ass_plot6`` 会把 eventinfo1/2、fs、error、wind、clusters、raw、rt
八个 EPS 拼成一张 A4 的 ``all6_<base>.ps``。审核时直接看这张原图最可信
（和 MFAST 自己出图逐像素一致），所以这里只负责：

1. 从 ``.res`` 路径推出 ``all6_<base>.ps``；
2. 用 Ghostscript 栅格化成 PNG 并缓存（同一文件只转一次）。

不做任何重新绘图；GUI 只显示图片，不可交互。
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

LOG = logging.getLogger("swsstudio.core.mfast_six")

#: 默认 110 dpi：A4 拼图约 900×1280，文字可读，单张渲染约 0.2 s
DEFAULT_DPI = 110


def six_ps_path(res_file: str | os.PathLike | None) -> Path | None:
    """``.res`` 路径 → ``all6_<base>.ps``；文件不存在返回 None。"""
    if not res_file:
        return None
    res = Path(str(res_file))
    if res.suffix != ".res":
        return None
    stem = res.stem                      # 2023.334...2-3.fb1.11月
    stem = re.sub(r"\.\d+月$", "", stem)  # 去掉生产批次的「11月」
    ps = res.with_name("all6_" + stem + ".ps")
    return ps if ps.is_file() else None


def _gs_binary() -> str | None:
    for cand in ("/usr/bin/gs", shutil.which("gs")):
        if cand and Path(cand).is_file():
            return cand
    return None


def six_ps_for_record(record, prod: dict | None, mfast_root: str | os.PathLike | None):
    """按记录找 all6 PS：优先生产表 ``res_file``，否则按 台站/事件/频带 glob。

    生产表（snr3）很多行没有 ``res_file`` 列，不能只依赖 prod["file"]。
    """
    prod = prod or {}
    ps = six_ps_path(prod.get("file"))
    if ps is not None:
        return ps
    if record is None or not mfast_root:
        return None
    station = getattr(record, "station", "") or ""
    event = getattr(record, "event", "") or ""
    lineage = getattr(record, "lineage", "") or ""
    if not station or not event:
        return None
    root = Path(mfast_root).expanduser()
    cands = []
    for lin in ([lineage] if lineage else []) + ["nlloc", "real", "velest_std", "real_std"]:
        d = root / lin / station
        if not d.is_dir():
            continue
        cands.extend(sorted(d.glob(f"all6_{event}.*.ps")))
        if cands:
            break
    if not cands:
        return None
    band = prod.get("band") or []
    if len(band) == 2:
        try:
            tag = f".{float(band[0]):g}-{float(band[1]):g}."
        except (TypeError, ValueError):
            tag = ""
        if tag:
            hit = [p for p in cands if tag in p.name]
            if hit:
                return hit[-1]
    return cands[-1]


def render_six_png(res_file: str | os.PathLike | None, cache_dir: str | os.PathLike,
                   dpi: int = DEFAULT_DPI) -> Path | None:
    """把 MFAST 六联图 PS 渲染成缓存 PNG；没有 PS / 没有 gs 时返回 None。"""
    ps = six_ps_path(res_file)
    if ps is None:
        return None
    return render_ps_png(ps, cache_dir, dpi=dpi)


def render_ps_png(ps: str | os.PathLike, cache_dir: str | os.PathLike,
                  dpi: int = DEFAULT_DPI) -> Path | None:
    """把任意 all6 PS 渲染成缓存 PNG。"""
    ps = Path(ps)
    if not ps.is_file():
        return None
    gs = _gs_binary()
    if gs is None:
        LOG.warning("没有 Ghostscript，无法渲染 MFAST 六联图：%s", ps)
        return None
    try:
        st = ps.stat()
    except OSError:
        return None
    key = hashlib.sha1(
        f"{ps}|{st.st_size}|{st.st_mtime_ns}|{dpi}".encode()).hexdigest()[:16]
    out_dir = Path(cache_dir).expanduser() / "mfast_six"
    out = out_dir / f"{key}.png"
    if out.is_file() and out.stat().st_size > 0:
        return out
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(out_dir), prefix=key + ".",
                                        suffix=".png")
        os.close(fd)
        try:
            proc = subprocess.run(
                [gs, "-q", "-dNOPAUSE", "-dBATCH", "-dSAFER",
                 "-sDEVICE=png16m", f"-r{int(dpi)}",
                 "-dTextAlphaBits=4", "-dGraphicsAlphaBits=4",
                 f"-sOutputFile={tmp_name}", str(ps)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
            if proc.returncode != 0 or not os.path.getsize(tmp_name):
                LOG.warning("Ghostscript 渲染失败（%s）：%s", ps,
                            (proc.stderr or b"")[-300:].decode("utf-8", "replace"))
                os.unlink(tmp_name)
                return None
            os.replace(tmp_name, out)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        return out
    except Exception:  # noqa: BLE001 - 出图失败不能拖垮检查
        LOG.warning("MFAST 六联图渲染异常：%s", ps, exc_info=True)
        return None


def render_six_for_record(record, prod: dict | None, mfast_root, cache_dir,
                          dpi: int = DEFAULT_DPI) -> Path | None:
    """记录 + 生产行 → 六联图 PNG（没有 PS 时 None）。"""
    ps = six_ps_for_record(record, prod, mfast_root)
    if ps is None:
        return None
    return render_ps_png(ps, cache_dir, dpi=dpi)
