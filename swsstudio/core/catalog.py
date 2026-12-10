"""记录目录 / 历史 MFAST 结果索引。

这一层**不依赖 Qt**：扫描数据目录、读 SAC 头段、拼 Record、关联历史 MFAST 测量。
UI、测试、脚本都可以直接复用。

设计取舍
--------
- 批量扫描只读 632 字节头段（`read_header_fast`），比 obspy 读整条快一个量级；
- 目录扫描按「同名三分量」成组：只有 .e/.n/.z 齐全才收；
- 派生文件（MFAST 的 .fb*.e、nospicks/ 等）显式跳过；
- 历史 MFAST 优先读 `mfast_ab_measurements.tsv`（一行一条 AB 级测量），
  没有该表时再扫 `*.summ`（只取 selroseAB.<STA>.summ 或首个 summ）。
"""
from __future__ import annotations

import csv
import hashlib
from concurrent import futures
import json
import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Callable, Iterable, Optional

from .models import Record, mfast_row_rank
from .sacio import read_header_fast

LOG = logging.getLogger(__name__)

class ScanCancelled(Exception):
    """扫描被用户取消（progress 回调里抛出，用于尽早结束）。"""


_PERIOD_RE = re.compile(r"^p\d(\+\d)?$")
_LINEAGE_RE = re.compile(r"^(real|velest|nlloc)(_std_m95)?$")
_SKIP_DIRS = {"nospicks", "missing_comps", "snrbad", "__pycache__", ".git", "cache"}
_PROGRESS_EVERY = 2000


def _iter_triplets(root: Path) -> Iterable[tuple[str, dict[str, Path]]]:
    """遍历目录，产出 (basename, {"e":path,"n":path,"z":path})。"""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
        groups: dict[str, dict[str, Path]] = {}
        for fname in filenames:
            if ".fb" in fname or fname.startswith("."):
                continue
            stem, dot, comp = fname.rpartition(".")
            if dot and comp in ("e", "n", "z"):
                groups.setdefault(stem, {})[comp] = Path(dirpath) / fname
        for stem, comps in groups.items():
            if len(comps) == 3:
                yield stem, comps


def _classify_path(path: Path, root: Path) -> tuple[Optional[str], Optional[str]]:
    """从路径里推断 (lineage, period)。"""
    lineage = period = None
    try:
        rel = path.relative_to(root)
    except ValueError:
        rel = path
    for part in rel.parts[:-1]:
        m = _LINEAGE_RE.match(part)
        if m and lineage is None:
            lineage = m.group(1)
        if _PERIOD_RE.match(part) and period is None:
            period = part
    return lineage, period


def _guess_s_pick(hdr: dict) -> Optional[float]:
    for key in ("t5", "t0", "t6", "t1", "t2", "t3", "t4"):
        v = hdr.get(key)
        if v is not None and 0.0 <= float(v) < 600.0:
            return float(v)
    return None


def _scan(root: Path, progress: Optional[Callable[[int, int], None]] = None,
          verify_sizes: bool = True) -> list[Record]:
    """扫描一个根目录下的三分量记录。

    真实数据在机械盘上 cold-read 单文件约 20–40 ms（每次只读 632 B 头段也躲不掉
    寻道延迟），顺序扫 3000 条要 2 分钟；GUI 启动不能等这么久。因此先收集三元组，
    再用线程池并发读头段（I/O 受限，16 线程通常 5–10× 加速）。

    ``verify_sizes``：用**已打开句柄的 fstat**（零额外 I/O）核对
    「文件大小 == 632 + 4×npts」，只查 .e 分量（.n/.z 在加载记录时再查）。
    """
    trips = list(_iter_triplets(root))
    total = len(trips)
    workers = min(16, max(4, (os.cpu_count() or 4) * 2))

    def _one(item: tuple[str, dict[str, Path]]) -> Optional[Record]:
        stem, comps = item
        try:
            parts = stem.split(".")
            if len(parts) < 5:
                return None
            station = parts[-1]
            # 事件键 = 完整 basename（如 2023.334.16.24.BAS）：mfast_ab_measurements.tsv
            # 的 event 列就是这个名字，短名（去掉站码）无法与历史测量关联。
            event = stem
            lineage, period = _classify_path(comps["e"], root)
            if lineage is None:            # 根目录本身就是血缘目录（如 …/real_std_m95）
                m = _LINEAGE_RE.match(root.name)
                if m:
                    lineage = m.group(1)
            hdr = read_header_fast(comps["e"])
        except Exception as exc:  # noqa: BLE001
            LOG.debug("跳过坏记录 %s: %s", stem, exc)
            return None
        size_ok = True
        file_size = int(hdr.get("file_size") or 0)
        if verify_sizes:
            npts = int(hdr.get("npts") or 0)
            size_ok = (file_size == 632 + 4 * npts)
            if not size_ok:
                LOG.warning("SAC 字节数与头段不符 %s: 实际 %d B ≠ 期望 %d B",
                            stem, file_size, 632 + 4 * npts)
        meta = {
            "delta": hdr.get("delta"), "npts": hdr.get("npts"),
            "b": hdr.get("b"), "e": hdr.get("e"),
            "t0": hdr.get("t0"), "t5": hdr.get("t5"),
            "stla": hdr.get("stla"), "stlo": hdr.get("stlo"), "stel": hdr.get("stel"),
            "evla": hdr.get("evla"), "evlo": hdr.get("evlo"), "evdp": hdr.get("evdp"),
            "mag": hdr.get("mag"),
            "dist": hdr.get("dist"), "baz": hdr.get("baz"), "gcarc": hdr.get("gcarc"),
            "file_size": file_size, "size_ok": size_ok,
        }
        rid = f"{lineage or 'na'}|{period or 'na'}|{station}|{stem}"
        return Record(
            id=rid, station=station, basename=stem,
            paths={c: str(comps[c]) for c in ("e", "n", "z")},
            event=event, lineage=lineage, period=period,
            s_pick=_guess_s_pick(hdr), meta=meta, source=str(comps["e"]),
        )

    records: list[Record] = []
    if total <= 8:
        for item in trips:
            rec = _one(item)
            if rec is not None:
                records.append(rec)
        if progress:
            progress(len(records), total)
        return records

    done = 0
    with futures.ThreadPoolExecutor(max_workers=workers) as pool:
        for rec in pool.map(_one, trips):
            done += 1
            if rec is not None:
                records.append(rec)
            if progress and (done % _PROGRESS_EVERY == 0 or done == total):
                progress(len(records), done)
    return records


# ⚠ SNR 闸门值**随那次运行变**（历史 snr2 已移除；现行 snrmax=3），
#   所以文案里不写死数字：表里带 `snrmax` 列就用它，否则退化成通用说法。
_REASON_TEXT = {
    "snr_gate": "SNR 闸门：所有候选滤波带都没过闸（MFAST 打印 no good filter found）",
    "grader_crash": "测量阶段崩溃：zgrade_mfm.f:44 var_overall(0) 越界（有 .fb 无 .done）",
    "pre_reject": "MFAST 前置检查拒绝（.reject，如缺 Z 分量）",
}

# 列内短码（表格窄，长文本看不清）
_REASON_CODE = {
    "snr_gate": "SNR",
    "grader_crash": "崩",
    "pre_reject": "拒",
}


def load_nograde_tsv(path) -> dict[tuple[str, str, str], dict]:
    """读「无评级成因表」→ {(lineage, station, record): {reason, max_snr, ...}}。

    由 dsh_workflow/scripts/mfast_nograde_diagnose.py 生成。
    """
    out: dict[tuple[str, str, str], dict] = {}
    if path in (None, ""):
        return out                       # 空串 ≠ "."：Path("") 是当前目录，会 IsADirectoryError
    path = Path(path)
    if not path.is_file():
        return out
    with open(path, newline="") as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            key = (row.get("lineage", ""), row.get("station", ""), row.get("record", ""))
            reason = row.get("reason", "")
            if not reason or reason == "ok":
                continue
            gate = (row.get("snrmax") or "").strip()
            code = _REASON_CODE.get(reason, "—")
            text = _REASON_TEXT.get(reason, reason)
            if reason == "snr_gate" and gate:
                code = f"SNR<{gate}"
                text = f"SNR 闸门（snrmax={gate}）：所有候选滤波带都没过闸（MFAST 打印 no good filter found）"
            out[key] = {
                "reason": reason,
                "code": code,
                "text": text,
                "max_snr": row.get("max_snr", ""),
                "snrmax": gate,
            }
    return out


_GRADE_ORDER = {"A": 0, "B": 1, "C": 2, "D": 3, "N": 9}


def _row_rank(row: dict) -> tuple:
    """重选规则的排序键（**AB 优先 → SNR 最大 → |Dfast| 最小**，A/B 同级）。

    与主项目 `scripts/mfast_snr_reselect.py` 的 `pick()` 一致；
    实现放在 `core/models.py::mfast_row_rank`，引擎与 UI 共用同一把尺子。
    """
    return mfast_row_rank(row)


def best_row(rec) -> dict | None:
    """该记录**要显示的那一条**历史 MFAST 测量。

    规则（v0.11.8，与生产表严格一致）：
    1. 有生产表行（``source == "prod_ab"``）⇒ 就用它（下游方位角/φ 场统计用的就是它）；
    2. 否则（只有全评级表的 C/D/N 记录）按重选规则取最优：AB 优先 → SNR 最大 → |Dfast| 最小。

    ⚠️ 旧实现只按评级字母排序（A<B<C<D），会在 143 条记录上取到**不是生产表那条**
       （prod=BCl vs all_grades=ACl，φ 能差 80°）⇒ 面板与表对不上。
    """
    rows = [r for r in (rec.mfast or []) if r.get("grade")]
    if not rows:
        return None
    prod = [r for r in rows if r.get("source") == "prod_ab"]
    pool = prod or rows
    return max(pool, key=_row_rank)


def best_grade(rec) -> str:
    """记录**显示出来那一条**的评级字母（A/B/C/D/N）；没有历史测量返回 ""。

    ⚠️ `N` 前缀 = null 测量（φ 与入射偏振夹角不在 20–70°）⇒ 平面上无可观测分裂，
    做统计要剔除，但人眼核验时值得单独看。
    """
    row = best_row(rec)
    if not row:
        return ""
    g = str(row.get("grade", "")).strip().upper()
    return g[0] if g else ""


#: δt 单位判定阈值（秒）：超过它就认为原始值是毫秒
DT_UNIT_THRESHOLD_S = 5.0


def _as_seconds(value) -> float:
    """把可能是毫秒的 δt 统一成秒（> 5 s 视为毫秒）。"""
    try:
        v = float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return v / 1000.0 if v > DT_UNIT_THRESHOLD_S else v


def load_mfast_tsv(tsv: Path, source: str = "tsv") -> dict[tuple[str, str, str], list[dict]]:
    """读 MFAST 测量表 → {(lineage, station, event): [测量...]}。

    兼容两种列名：`station/event`（mfast_ab_measurements.tsv）与 `sta/evt`（全评级表）。

    ⚠️ `source` 用来区分**这张表在口径里的地位**（v0.11.8）：
      - ``prod_ab``   = 生产表 `mfast_ab_measurements.tsv`（snrmax=3 那一行）
                        ⇒ **权威行**：面板 φ/δt/评级 必须显示它，才能与下游统计（方位角改正、
                          φ 场）用的是同一个数；
      - ``all_grades``= 全评级表（A/B/C/D/N，按 (台,事件) 取最好一档）⇒ 只补 prod 没有的
                        C/D/N 记录（实测 446 条 C/D 全部不在 prod 表里）。
    两表评级不同的有 143 条（prod=BCl vs all_grades=ACl）——那正是旧实现取错行的地方。
    """
    index: dict[tuple[str, str, str], list[dict]] = {}
    if tsv in (None, ""):
        return index
    tsv = Path(tsv)
    if not tsv.is_file():
        return index
    with open(tsv, newline="") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        for row in reader:
            try:
                key = (row.get("lineage", ""),
                       row.get("station") or row.get("sta") or "",
                       row.get("event") or row.get("evt") or "")
                item = {
                    "phi_deg": float(row["phi_deg"]),
                    # ⚠ 单位：生产表 dt_s 是**秒**；有些历史表存的是**毫秒**。
                    #   用一个显式阈值区分（>5 s 的「秒」值不可能是真实 δt），
                    #   原来是一个裸魔数 5，看不出含义。
                    "dt_s": _as_seconds(row.get("dt_s")),
                    "dt_err_s": float(row.get("dt_err_s") or 0),
                    "phi_err_deg": float(row.get("phi_err_deg") or 0),
                    "grade": row.get("grade", ""),
                    "snr": float(row.get("snr") or 0),
                    "anginc_deg": float(row.get("anginc_deg") or 0),
                    "dist_km": float(row.get("dist_km") or 0),
                    "depth_km": float(row.get("depth_km") or 0),
                    "baz_deg": float(row.get("baz_deg") or 0),
                    "lambdamax": float(row.get("lambdamax") or 0),
                    "n_filters": int(float(row.get("n_filters") or 0)),
                    "has_null": int(float(row.get("has_null") or 0)),
                    "null_grade": row.get("null_grade", ""),
                    "source": source,
                }
            except (KeyError, TypeError, ValueError):
                continue
            index.setdefault(key, []).append(item)
    return index


def scan_mfast_summ(mfast_root: Path) -> dict[tuple[str, str, str], list[dict]]:
    """兜底：扫 <lineage>/<STA>/*.summ（优先 selroseAB.*.summ）。"""
    index: dict[tuple[str, str, str], list[dict]] = {}
    for line_dir in sorted(p for p in mfast_root.iterdir() if p.is_dir()):
        lineage = line_dir.name
        for sta_dir in sorted(p for p in line_dir.iterdir() if p.is_dir()):
            station = sta_dir.name
            summ_files = sorted(sta_dir.glob(f"selroseAB.{station}.summ")) or sorted(sta_dir.glob(f"*.{station}.summ"))
            for summ in summ_files[:1]:
                try:
                    rows = _parse_summ(summ)
                    if not rows:
                        LOG.warning("summ 解析为空（列位/格式变了？）: %s", summ)
                    for row in rows:
                        key = (lineage, station, row["event"])
                        index.setdefault(key, []).append(row)
                except Exception as exc:  # noqa: BLE001
                    LOG.warning("summ 解析失败 %s: %s", summ, exc)
    if not index:
        LOG.warning("summ 兜底没解析出任何测量 —— 历史 MFAST 会全部显示为「无」")
    return index


# MFAST summ/.res 的列位（0-based）—— 与 core/history.py 的 _parse_res_file 一致
_SUMM_COL = dict(wbeg=15, wend=16, snr=19, tlag=20, dtlag=21, phi=22, dfast=23,
                 anginc=24, grade=30, lo=31, hi=32, lambdamax=36, ttime=39)


def _parse_summ(path: Path) -> list[dict]:
    r"""解析 MFAST 的 ``selroseAB.<STA>.summ`` / ``<STA>.<NNN>.summ``。

    ⚠ 三个坑（2026-11-13 修，之前这段**实测 100% 解析不出东西**）：
      1. **必须按 "," 切、且保留空字段**：真实行里第 17/18 列是空的
         （`...,7.995000,8.932225,,,2.39916,...`），用 `re.split(r"[,\s]+")` 会把空列
         吃掉 ⇒ 后面所有列位左移 ⇒ `float("anginc_corr")` 逐行 ValueError。
      2. **tlag 已经是秒**（0.045 = 45 ms），再除 1000 会变成 4.5e-5 s。
      3. 记录名要取**前 5 段**（年.儒略日.时.分.台站），取前 4 段会把台码丢掉。
    """
    out: list[dict] = []
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        cols = [c.strip() for c in line.rstrip().split(",")]
        if len(cols) < 40 or not cols[0]:
            continue
        if cols[0].startswith("1event"):   # .res 的表头行
            continue
        rec = cols[0]
        event = ".".join(rec.split(".")[:5])
        try:
            tlag = float(cols[_SUMM_COL["tlag"]])
            dtlag = float(cols[_SUMM_COL["dtlag"]])
            phi = float(cols[_SUMM_COL["phi"]])
            dfast = float(cols[_SUMM_COL["dfast"]])
            grade = cols[_SUMM_COL["grade"]]
            snr = float(cols[_SUMM_COL["snr"]])
            anginc = float(cols[_SUMM_COL["anginc"]])
            lambdamax = float(cols[_SUMM_COL["lambdamax"]])
            lo = float(cols[_SUMM_COL["lo"]])
            hi = float(cols[_SUMM_COL["hi"]])
        except (ValueError, IndexError):
            continue
        out.append({
            "event": event, "phi_deg": phi, "dt_s": tlag,
            "dt_err_s": dtlag, "phi_err_deg": dfast,
            "grade": grade, "snr": snr, "anginc_deg": anginc,
            "dist_km": 0.0, "depth_km": 0.0, "baz_deg": 0.0,
            "lambdamax": lambdamax, "n_filters": 0, "source": "summ",
            "band_lo": lo, "band_hi": hi,
        })
    return out


def build_index(mfast_root: Optional[Path],
                all_grades_tsv: Optional[Path] = None,
                table_tsv: Optional[Path] = None) -> dict[tuple[str, str, str], list[dict]]:
    """历史 MFAST 测量索引。

    正常来源 = 生产测量表（默认 ``<mfast_root>/mfast_ab_measurements.tsv``；
    v0.16 起固定读生产表，不再有 snr2 对照）；
    若另给 **全评级表**（A/B/C/D/N，见 scripts/mfast_all_grades_tsv.py），则合并进来
    ⇒ GUI 能看到 C/D 评级与 null 测量，供人眼核算。
    """
    index: dict[tuple[str, str, str], list[dict]] = {}
    table = Path(table_tsv) if table_tsv else (
        Path(mfast_root) / "mfast_ab_measurements.tsv" if mfast_root else None)
    if table is not None and table.is_file():
        index.update(load_mfast_tsv(table, source="prod_ab"))
    elif table is not None:
        LOG.warning("生产测量表不存在：%s", table)
    if all_grades_tsv:
        extra = load_mfast_tsv(Path(all_grades_tsv), source="all_grades")
        for k, rows in extra.items():
            index.setdefault(k, []).extend(rows)
        LOG.info("历史 MFAST：全评级表 %s → %s 条记录", all_grades_tsv, len(extra))
    if index:
        LOG.info("历史 MFAST：%s 条记录（tsv）", len(index))
        return index
    if mfast_root and Path(mfast_root).exists():
        index = scan_mfast_summ(Path(mfast_root))
        LOG.info("历史 MFAST：%s 条记录（summ 兜底）", len(index))
    return index


def annotate_max_snr(records: list[Record], nograde_tsv: Optional[str | Path] = None) -> None:
    """给每条记录算一个 max_snr（用于「隐藏 SNR<2」过滤）。

    有历史测量 ⇒ 取所有滤波带行里的最大 SNR；
    没有测量（MFAST 闸门拒绝）⇒ 取 nograde_diagnosis.tsv 的 max_snr；
    两者都没有 ⇒ ``meta["max_snr"] = None``（未知，界面不隐藏）。
    """
    ng: dict[tuple[str, str, str], float] = {}
    path = Path(nograde_tsv) if nograde_tsv else None
    if path is not None and path.is_file():
        try:
            with path.open("r", encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f, delimiter="\t"):
                    try:
                        key = (str(row.get("lineage") or ""), str(row.get("station") or ""),
                               str(row.get("record") or ""))
                        raw = row.get("max_snr")
                        if raw in (None, "", "nan", "NaN"):
                            continue
                        ng[key] = float(raw)
                    except (TypeError, ValueError):
                        continue
        except OSError as exc:
            LOG.warning("读无评级表失败 %s: %s", path, exc)
    for rec in records:
        vals: list[float] = []
        for r in rec.mfast or []:
            raw = r.get("snr")
            if raw in (None, "", "nan", "NaN"):
                continue
            try:
                vals.append(float(raw))
            except (TypeError, ValueError):
                continue
        if vals:
            rec.meta["max_snr"] = max(vals)
        else:
            rec.meta["max_snr"] = ng.get((rec.lineage or "", rec.station, rec.event))


def attach_mfast(records: list[Record], index: dict[tuple[str, str, str], list[dict]]) -> int:
    """把历史 MFAST 测量挂到 records 上，返回命中数。"""
    n = 0
    for rec in records:
        rows = list(index.get((rec.lineage or "", rec.station, rec.event), []))
        if not rows and rec.lineage:
            rows = list(index.get((f"{rec.lineage}_std_m95", rec.station, rec.event), []))
        if rec.mfast and rows:
            rows = rec.mfast + rows
        if rows:
            # 去重（同一 φ/δt 在 tsv 与 summ 各一行的情况）
            seen, uniq = set(), []
            for row in rows:
                key = (round(row.get("phi_deg") or 0, 2), round(row.get("dt_s") or 0, 4), row.get("grade", ""))
                if key not in seen:
                    seen.add(key)
                    uniq.append(row)
            # ⚠ 截断到 12 行时**必须保住生产表那一行**（面板要显示它）：
            #   排序键先按「是不是 prod_ab」分层，再按评级字母。
            rec.mfast = sorted(uniq,
                               key=lambda r: (0 if r.get("source") == "prod_ab" else 1,
                                              str(r.get("grade", ""))))[:12]
            n += 1
    return n


#: 目录扫描缓存版本（结构变了就 +1，旧缓存自动失效）
_CATALOG_CACHE_VERSION = 2


def _dir_fingerprint(roots: Iterable[str | Path]) -> list[list]:
    """目录 + SAC 文件的 (路径, size, mtime_ns) 指纹。

    ⚠ 只看目录 mtime：文件增删/改名会变，**同名原地覆盖不会**。
    这是启动速度（0.2 s）与极端场景正确性的取舍；遇到原地覆盖点「重新扫描」
    （force=True）即可重建缓存。
    """
    fp: list[list] = []
    for root in roots:
        root = Path(root).expanduser()
        if not root.exists():
            fp.append([str(root), -1])
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
            try:
                st = os.stat(dirpath)
            except OSError:
                continue
            fp.append([dirpath, st.st_mtime_ns])
            # 不逐文件 stat：8341 条 × 3 分量在机械盘上要 1.1 s，直接把启动缓存
            # 优势吃光。同名原地覆盖（cp/重切）检测不到 ⇒ 用「重新扫描」强制重读；
            # 常规 workflow 的 cut 产物按目录落盘，增删会改目录 mtime。
    return fp


def _catalog_cache_path(cache_dir: Path, roots: list[str], verify_sizes: bool) -> Path:
    key = hashlib.sha1(
        ("|".join(str(Path(r).expanduser().resolve()) for r in roots)
         + f"|{verify_sizes}|{_CATALOG_CACHE_VERSION}").encode()).hexdigest()[:16]
    return Path(cache_dir) / f"catalog_{key}.json"


def _load_catalog_cache(path: Path, roots: list[str], verify_sizes: bool,
                        fingerprint: list[list] | None = None):
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if data.get("v") != _CATALOG_CACHE_VERSION:
        return None
    fp = fingerprint if fingerprint is not None else _dir_fingerprint(roots)
    if data.get("fingerprint") != fp:
        return None
    out: list[Record] = []
    for d in data.get("records", []):
        try:
            out.append(Record(
                id=d["id"], station=d["station"], basename=d["basename"],
                paths={k: Path(v) for k, v in d["paths"].items()},
                event=d.get("event", ""), lineage=d.get("lineage", ""),
                period=d.get("period", ""), s_pick=d.get("s_pick"),
                meta=d.get("meta") or {}, source=d.get("source", "")))
        except (KeyError, TypeError):
            return None
    return out


def _save_catalog_cache(path: Path, roots: list[str], records: list[Record],
                        fingerprint: list[list] | None = None) -> None:
    payload = {
        "v": _CATALOG_CACHE_VERSION,
        "fingerprint": fingerprint if fingerprint is not None else _dir_fingerprint(roots),
        "records": [{
            "id": r.id, "station": r.station, "basename": r.basename,
            "paths": {k: str(v) for k, v in r.paths.items()},
            "event": r.event, "lineage": r.lineage, "period": r.period,
            "s_pick": r.s_pick, "meta": r.meta, "source": r.source,
        } for r in records],
    }
    tmp_name = ""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(path.parent),
                                        prefix=path.name + ".", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
        os.replace(tmp_name, path)
    except OSError:
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        LOG.warning("目录扫描缓存写入失败：%s", path, exc_info=True)


def scan_workspace(
    roots: Iterable[str | Path],
    mfast_root: Optional[str | Path] = None,
    progress: Optional[Callable[[int, int], None]] = None,
    all_grades_tsv: Optional[str | Path] = None,
    verify_sizes: bool = True,
    table_tsv: Optional[str | Path] = None,
    cache_dir: Optional[str | Path] = None,
    use_cache: bool = False,
    nograde_tsv: Optional[str | Path] = None,
) -> tuple[list[Record], dict]:
    """扫描多个数据根目录并关联历史 MFAST，返回 (records, stats)。

    ``verify_sizes``：核对 SAC 字节数与头段 npts 是否自洽（632 + 4×npts），
    结果写进 ``stats["size_mismatch"]``（数量）。截断文件**静默少数据**，
    这是新数据到手必查项之一（AGENTS.md 硬规则）。
    """
    roots = [str(Path(r).expanduser()) for r in roots]
    cache_path = (_catalog_cache_path(Path(cache_dir).expanduser(), roots, verify_sizes)
                  if use_cache and cache_dir else None)
    records: list[Record] = []
    errors = 0
    fp_before = _dir_fingerprint(roots) if cache_path is not None else None
    if cache_path is not None:
        cached = _load_catalog_cache(cache_path, roots, verify_sizes,
                                     fingerprint=fp_before)
        if cached:
            LOG.info("目录扫描缓存命中：%s（%d 条）", cache_path.name, len(cached))
            records = cached
            if progress:
                progress(len(records), len(records))
    if not records:
        seen: set[str] = set()
        for root in roots:
            root = Path(root)
            if not root.exists():
                continue
            try:
                batch = _scan(root, progress=progress, verify_sizes=verify_sizes)
            except ScanCancelled:
                raise
            except Exception as exc:  # noqa: BLE001
                LOG.warning("扫描失败 %s: %s", root, exc)
                errors += 1
                continue
            for rec in batch:
                if rec.id in seen:
                    continue
                seen.add(rec.id)
                records.append(rec)
        if cache_path is not None and records:
            # 扫描期间数据若被改动，fingerprint 会变：此时不写缓存，
            # 免得把「旧记录 + 新指纹」写进去造成下次误命中。
            fp_after = _dir_fingerprint(roots)
            if fp_before == fp_after:
                _save_catalog_cache(cache_path, roots, records, fingerprint=fp_after)
    n_mfast = 0
    if mfast_root or all_grades_tsv:
        index = build_index(Path(mfast_root) if mfast_root else None,
                            Path(all_grades_tsv) if all_grades_tsv else None,
                            Path(table_tsv) if table_tsv else None)
        n_mfast = attach_mfast(records, index)
    annotate_max_snr(records, nograde_tsv)
    grades: dict[str, int] = {}
    for rec in records:
        g = best_grade(rec)
        if g:
            grades[g] = grades.get(g, 0) + 1
    n_bad_size = sum(1 for r in records if r.meta.get("size_ok") is False)
    stats = {
        "n_records": len(records),
        "n_with_mfast": n_mfast,
        "n_stations": len({r.station for r in records}),
        "errors": errors,
        "grades": grades,
        "size_mismatch": n_bad_size,
    }
    return records, stats


def dump_catalog(records: list[Record], path: Path) -> None:
    path = Path(path)
    path.write_text(json.dumps([_record_brief(r) for r in records], ensure_ascii=False, indent=1))


def _record_brief(rec: Record) -> dict:
    return {
        "id": rec.id, "station": rec.station, "event": rec.event,
        "lineage": rec.lineage, "period": rec.period,
        "s_pick": rec.s_pick, "n_mfast": len(rec.mfast or []),
        "source": rec.source,
    }
