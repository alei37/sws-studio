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
import os
from concurrent import futures
import json
import logging
import os
import re
from pathlib import Path
from typing import Callable, Iterable, Optional

from .models import Record
from .sacio import read_header_fast

LOG = logging.getLogger(__name__)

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


def _scan(root: Path, progress: Optional[Callable[[int, int], None]] = None) -> list[Record]:
    """扫描一个根目录下的三分量记录。

    真实数据在机械盘上 cold-read 单文件约 20–40 ms（每次只读 632 B 头段也躲不掉
    寻道延迟），顺序扫 3000 条要 2 分钟；GUI 启动不能等这么久。因此先收集三元组，
    再用线程池并发读头段（I/O 受限，16 线程通常 5–10× 加速）。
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
        meta = {
            "delta": hdr.get("delta"), "npts": hdr.get("npts"),
            "b": hdr.get("b"), "e": hdr.get("e"),
            "t0": hdr.get("t0"), "t5": hdr.get("t5"),
            "stla": hdr.get("stla"), "stlo": hdr.get("stlo"), "stel": hdr.get("stel"),
            "evla": hdr.get("evla"), "evlo": hdr.get("evlo"), "evdp": hdr.get("evdp"),
            "dist": hdr.get("dist"), "baz": hdr.get("baz"), "gcarc": hdr.get("gcarc"),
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


_REASON_TEXT = {
    "snr_gate": "SNR 闸门：所有候选滤波带 SNR < 3（MFAST 打印 no good filter found）",
    "grader_crash": "测量阶段崩溃：zgrade_mfm.f:44 var_overall(0) 越界（有 .fb 无 .done）",
    "pre_reject": "MFAST 前置检查拒绝（.reject，如缺 Z 分量）",
}

# 列内短码（表格窄，长文本看不清）
_REASON_CODE = {
    "snr_gate": "SNR<3",
    "grader_crash": "崩",
    "pre_reject": "拒",
}


def load_nograde_tsv(path) -> dict[tuple[str, str, str], dict]:
    """读「无评级成因表」→ {(lineage, station, record): {reason, max_snr, ...}}。

    由 dsh_workflow/scripts/mfast_nograde_diagnose.py 生成。
    """
    out: dict[tuple[str, str, str], dict] = {}
    path = Path(path)
    if not path.exists():
        return out
    with open(path, newline="") as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            key = (row.get("lineage", ""), row.get("station", ""), row.get("record", ""))
            reason = row.get("reason", "")
            if not reason or reason == "ok":
                continue
            out[key] = {
                "reason": reason,
                "code": _REASON_CODE.get(reason, "—"),
                "text": _REASON_TEXT.get(reason, reason),
                "max_snr": row.get("max_snr", ""),
            }
    return out


_GRADE_ORDER = {"A": 0, "B": 1, "C": 2, "D": 3, "N": 9}


def best_grade(rec) -> str:
    """记录最好的一档 MFAST 评级字母（A/B/C/D/N）；没有历史测量返回 ""。

    ⚠️ `N` 前缀 = null 测量（φ 与入射偏振夹角不在 20–70°）⇒ 平面上无可观测分裂，
    做统计要剔除，但人眼核验时值得单独看。
    """
    best = None
    for row in (rec.mfast or []):
        g = str(row.get("grade", "")).strip().upper()
        if not g:
            continue
        rank = _GRADE_ORDER.get(g[0], 5)
        if best is None or rank < best[0]:
            best = (rank, g[0])
    return best[1] if best else ""


def load_mfast_tsv(tsv: Path) -> dict[tuple[str, str, str], list[dict]]:
    """读 MFAST 测量表 → {(lineage, station, event): [测量...]}。

    兼容两种列名：`station/event`（mfast_ab_measurements.tsv）与 `sta/evt`（全评级表）。
    """
    index: dict[tuple[str, str, str], list[dict]] = {}
    if not tsv.exists():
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
                    "dt_s": float(row["dt_s"]) / 1000.0 if float(row.get("dt_s") or 0) > 5 else float(row.get("dt_s") or 0),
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
                    "source": "tsv",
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
                    for row in _parse_summ(summ):
                        key = (lineage, station, row["event"])
                        index.setdefault(key, []).append(row)
                except Exception as exc:  # noqa: BLE001
                    LOG.debug("summ 解析失败 %s: %s", summ, exc)
    return index


def _parse_summ(path: Path) -> list[dict]:
    out: list[dict] = []
    for line in path.read_text(errors="replace").splitlines():
        cols = [c for c in re.split(r"[,\s]+", line.strip()) if c]
        if len(cols) < 25 or not cols[0]:
            continue
        rec = cols[0]
        parts = rec.split(".")
        event = ".".join(parts[:4])
        try:
            tlag = float(cols[20])
            dtlag = float(cols[21])
            phi = float(cols[22])
            dfast = float(cols[23])
            grade = cols[30] if len(cols) > 30 else ""
        except ValueError:
            continue
        out.append({
            "event": event, "phi_deg": phi, "dt_s": tlag / 1000.0,
            "dt_err_s": dtlag / 1000.0, "phi_err_deg": dfast,
            "grade": grade, "snr": 0.0, "anginc_deg": 0.0,
            "dist_km": 0.0, "depth_km": 0.0, "baz_deg": 0.0,
            "lambdamax": 0.0, "n_filters": 0, "source": "summ",
        })
    return out


def build_index(mfast_root: Optional[Path],
                all_grades_tsv: Optional[Path] = None) -> dict[tuple[str, str, str], list[dict]]:
    """历史 MFAST 测量索引。

    正常来源 = `mfast_ab_measurements.tsv`（AB 级、非 null）；
    若另给 **全评级表**（A/B/C/D/N，见 scripts/mfast_all_grades_tsv.py），则合并进来
    ⇒ GUI 能看到 C/D 评级与 null 测量，供人眼核算。
    """
    index: dict[tuple[str, str, str], list[dict]] = {}
    if mfast_root and Path(mfast_root).exists():
        index.update(load_mfast_tsv(Path(mfast_root) / "mfast_ab_measurements.tsv"))
    if all_grades_tsv:
        extra = load_mfast_tsv(Path(all_grades_tsv))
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
            rec.mfast = sorted(uniq, key=lambda r: str(r.get("grade", "")))[:12]
            n += 1
    return n


def scan_workspace(
    roots: Iterable[str | Path],
    mfast_root: Optional[str | Path] = None,
    progress: Optional[Callable[[int, int], None]] = None,
    all_grades_tsv: Optional[str | Path] = None,
) -> tuple[list[Record], dict]:
    """扫描多个数据根目录并关联历史 MFAST，返回 (records, stats)。"""
    records: list[Record] = []
    seen: set[str] = set()
    errors = 0
    for root in roots:
        root = Path(root).expanduser()
        if not root.exists():
            continue
        try:
            batch = _scan(root, progress=progress)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("扫描失败 %s: %s", root, exc)
            errors += 1
            continue
        for rec in batch:
            if rec.id in seen:
                continue
            seen.add(rec.id)
            records.append(rec)
    n_mfast = 0
    if mfast_root or all_grades_tsv:
        index = build_index(Path(mfast_root) if mfast_root else None,
                            Path(all_grades_tsv) if all_grades_tsv else None)
        n_mfast = attach_mfast(records, index)
    grades: dict[str, int] = {}
    for rec in records:
        g = best_grade(rec)
        if g:
            grades[g] = grades.get(g, 0) + 1
    stats = {
        "n_records": len(records),
        "n_with_mfast": n_mfast,
        "n_stations": len({r.station for r in records}),
        "errors": errors,
        "grades": grades,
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
