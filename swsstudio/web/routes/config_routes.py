"""导入数据：查看/校验/保存数据目录，以及服务端目录浏览。

设计取舍：Web 端拿不到浏览器里的绝对路径（``<input type=file>`` 只给文件名），
所以这里做的是「填路径 → 服务端预检 → 保存并扫描」。预检只做**便宜的统计**
（目录遍历 + fstat），不做完整扫描，保证点一下 1–3 秒内出结果。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .deps import svc_of

router = APIRouter(tags=["config"])

# 预检上限：再大就不数了（避免用户手滑填了 / 或 /mnt 这种超级目录卡死服务）
_MAX_WALK_FILES = 400_000
_MAX_TABLE_ROWS = 5_000_000
_MAX_DIR_ENTRIES = 400
_SKIP_DIRS = {"nospicks", "missing_comps", "snrbad", "__pycache__", ".git", "cache",
              "node_modules", ".venv", "lost+found"}
# 生产表里至少要有的列（少一列就没法关联）
_TABLE_REQUIRED = {"lineage", "station", "event", "phi_deg", "dt_s"}


class DataConfig(BaseModel):
    """导入面板能改的字段（其余配置项保持不动）。"""
    data_roots: list[str] = Field(default_factory=list)
    mfast_root: str = ""
    mfast_table_tsv: str = ""
    # ⚠ 这两个导入面板不编辑：None = 不传 = 保持原值。
    #   若给成 ""（默认 str），前端没传就会把用户原有的全评级表/无评级表路径清空。
    mfast_all_tsv: str | None = None
    mfast_nograde_tsv: str | None = None
    hide_snr_below2: bool = True
    hide_nograde: bool = True
    rescan: bool = True


def _as_paths(raw: list[str]) -> list[Path]:
    """去空行、去重、展开 ~（用户可能从文件管理器复制了带引号的路径）。"""
    out: list[Path] = []
    for s in raw or []:
        t = str(s or "").strip().strip('"').strip("'")
        if not t:
            continue
        p = Path(t).expanduser()
        if p not in out:
            out.append(p)
    return out


# --------------------------------------------------------------------- 预检
def _walk_sac(root: Path, progress=None) -> dict:
    """数三分量组：只遍历目录（一次），不读头段。

    分组口径必须与 ``core/catalog._iter_triplets`` 一致：**同一目录内**同名
    ``.e/.n/.z`` 三件齐全才算一条；否则会被扫描器静默丢掉，预检不能报成"有"。
    """
    full = partial = 0
    stations: set[str] = set()
    bad_names: list[str] = []
    n_files = 0
    truncated = False
    t0 = time.perf_counter()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
        groups: dict[str, set[str]] = {}
        for fname in filenames:
            if fname.startswith("."):
                continue
            n_files += 1
            if progress is not None and n_files % 2000 == 0:
                progress(n_files)
            if n_files > _MAX_WALK_FILES:
                truncated = True
                break
            stem, dot, comp = fname.rpartition(".")
            if dot and comp in ("e", "n", "z"):
                groups.setdefault(stem, set()).add(comp)
        for stem, comps in groups.items():
            if len(comps) == 3:
                full += 1
                parts = stem.split(".")
                if len(parts) >= 5:
                    stations.add(parts[-1])
                elif len(bad_names) < 5:
                    bad_names.append(stem)
            else:
                partial += 1
        if truncated:
            break
    return {"path": str(root), "n_files": n_files, "n_records": full,
            "n_partial": partial, "n_stations": len(stations),
            "bad_names": bad_names, "truncated": truncated,
            "elapsed_s": round(time.perf_counter() - t0, 2)}


def _size_mismatch(root: Path, sample: int = 300) -> dict:
    """抽检 SAC 字节数是否等于 632 + 4×npts（截断文件不会报错，只会少数据）。"""
    from ...core.sacio import read_header_fast

    checked = bad = 0
    examples: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
        for fname in filenames:
            if not fname.endswith(".e"):
                continue
            p = Path(dirpath) / fname
            checked += 1
            try:
                hdr = read_header_fast(p)
                npts = int(hdr.get("npts") or 0)
                size = int(hdr.get("file_size") or p.stat().st_size)
                if npts and size != 632 + 4 * npts:
                    bad += 1
                    if len(examples) < 3:
                        examples.append(f"{fname}：{size} B ≠ {632 + 4 * npts} B")
            except Exception:  # noqa: BLE001 — 读不了就是坏的，计入
                bad += 1
                if len(examples) < 3:
                    examples.append(f"{fname}：读头段失败")
            if checked >= sample:
                return {"checked": checked, "bad": bad, "examples": examples}
    return {"checked": checked, "bad": bad, "examples": examples}


def _walk_mfast(root: Path, progress=None) -> dict:
    """数 MFAST 产物：有 .res 才算一条；同时看有没有 .clustxy（检查模式要用）。"""
    n_res = n_clustxy = 0
    stations: set[str] = set()
    truncated = False
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
        for fname in filenames:
            if fname.endswith(".res"):
                n_res += 1
                stations.add(Path(dirpath).name)
                if progress is not None and n_res % 500 == 0:
                    progress(n_res)
                if n_res > _MAX_WALK_FILES:
                    truncated = True
                    break
            elif fname.endswith(".clustxy"):
                n_clustxy += 1
        if truncated:
            break
    return {"path": str(root), "n_res": n_res, "n_clustxy": n_clustxy,
            "n_stations": len(stations), "truncated": truncated}


def _count_table(path: Path) -> dict:
    """读表头 + 数行（流式，不整表进内存）。"""
    cols: list[str] = []
    n = 0
    with path.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            if not line.strip():
                continue
            n += 1
            if n == 1:
                cols = line.rstrip("\n").split("\t")
            if n > _MAX_TABLE_ROWS:
                break
    missing = sorted(_TABLE_REQUIRED - set(cols))
    return {"path": str(path), "n_rows": max(0, n - 1), "columns": cols,
            "missing_columns": missing}


def _preflight(cfg: DataConfig, progress=None) -> dict:
    roots = _as_paths(cfg.data_roots)
    checks: list[dict] = []
    ok_any = False

    if not roots:
        checks.append({"kind": "sac", "level": "error", "path": "",
                       "message": "还没填 SAC 根目录"})
    for root in roots:
        if not root.exists():
            checks.append({"kind": "sac", "level": "error", "path": str(root),
                           "message": "目录不存在（盘没挂载？路径写错？）"})
            continue
        if not root.is_dir():
            checks.append({"kind": "sac", "level": "error", "path": str(root),
                           "message": "这不是目录"})
            continue
        if not os.access(root, os.R_OK | os.X_OK):
            checks.append({"kind": "sac", "level": "error", "path": str(root),
                           "message": "没有读权限"})
            continue
        try:
            info = _walk_sac(root, progress=(lambda n: progress(0.05 + 0.4 * min(1, n / 50000),
                                                                f"数 SAC 三分量… {n} 个文件")
                                             if progress else None))
        except OSError as exc:
            checks.append({"kind": "sac", "level": "error", "path": str(root),
                           "message": f"遍历失败：{exc}"})
            continue
        if progress:
            progress(0.5, "抽检 SAC 字节数…")
        sz = _size_mismatch(root)
        info.update({"sd": sz})
        if info["n_records"] == 0:
            info["level"] = "error"
            info["message"] = "一条三分量记录都没找到（目录结构/命名对不上？）"
        elif sz["bad"]:
            info["level"] = "warn"
            info["message"] = f"抽检 {sz['checked']} 个 .e 有 {sz['bad']} 个字节数不符"
        elif info["n_partial"]:
            info["level"] = "warn"
            info["message"] = f"{info['n_partial']} 组缺分量（不会被收录）"
        elif info["truncated"]:
            info["level"] = "warn"
            info["message"] = "目录太大，只数了一部分"
        else:
            info["level"] = "ok"
            info["message"] = "正常"
        info["kind"] = "sac"
        checks.append(info)
        ok_any = ok_any or info["n_records"] > 0

    mroot = Path(str(cfg.mfast_root or "").strip()).expanduser()
    if str(cfg.mfast_root or "").strip():
        if not mroot.exists():
            checks.append({"kind": "mfast", "level": "warn", "path": str(mroot),
                           "message": "MFAST 目录不存在 —— 仍可看波形和手动测量，但没有历史 MFAST/六联图/检查模式"})
        else:
            try:
                if progress:
                    progress(0.7, "数 MFAST 产物…")
                mi = _walk_mfast(mroot)
                mi.update({"kind": "mfast", "level": "ok" if mi["n_res"] else "warn",
                           "message": "正常" if mi["n_res"] else "没有 .res 文件"})
                if mi["n_clustxy"] == 0 and mi["n_res"]:
                    mi["level"] = "warn"
                    mi["message"] = "有 .res 但没有 .clustxy ⇒「检查 MFAST」用不了"
                checks.append(mi)
            except OSError as exc:
                checks.append({"kind": "mfast", "level": "warn", "path": str(mroot),
                               "message": f"遍历失败：{exc}"})
    else:
        checks.append({"kind": "mfast", "level": "warn", "path": "",
                       "message": "没填 MFAST 目录（可选，但会少很多功能）"})

    tsv_raw = str(cfg.mfast_table_tsv or "").strip()
    tsv = Path(tsv_raw).expanduser() if tsv_raw else (
        mroot / "mfast_ab_measurements.tsv" if str(cfg.mfast_root or "").strip() else None)
    if tsv is not None:
        if not tsv.is_file():
            checks.append({"kind": "table", "level": "warn", "path": str(tsv),
                           "message": "生产表不存在（自动探测 <mfast_root>/mfast_ab_measurements.tsv）"})
        else:
            try:
                if progress:
                    progress(0.92, "读生产表…")
                ti = _count_table(tsv)
                if ti["missing_columns"]:
                    ti.update({"level": "error",
                               "message": "缺必需列：" + "、".join(ti["missing_columns"])})
                elif ti["n_rows"] == 0:
                    ti.update({"level": "error", "message": "表里只有表头"})
                else:
                    ti.update({"level": "ok", "message": "正常"})
                ti["kind"] = "table"
                checks.append(ti)
            except OSError as exc:
                checks.append({"kind": "table", "level": "error", "path": str(tsv),
                               "message": f"读表失败：{exc}"})

    levels = {c["level"] for c in checks}
    verdict = "error" if "error" in levels else ("warn" if "warn" in levels else "ok")
    return {"verdict": verdict, "checks": checks, "can_save": ok_any}


# --------------------------------------------------------------------- 端点
@router.get("/config/data")
def get_data_config(request: Request):
    """导入面板要显示/编辑的那几项（不暴露 db、路径映射等内部配置）。"""
    cfg = svc_of(request).cfg
    return {
        "data_roots": list(cfg.data_roots),
        "mfast_root": cfg.mfast_root,
        "mfast_table_tsv": cfg.mfast_table_tsv,
        "mfast_all_tsv": getattr(cfg, "mfast_all_tsv", ""),
        "mfast_nograde_tsv": getattr(cfg, "mfast_nograde_tsv", ""),
        "hide_snr_below2": bool(getattr(cfg, "hide_snr_below2", True)),
        "hide_nograde": bool(getattr(cfg, "hide_nograde", True)),
        "config_path": str(cfg.config_path),
        "current": {"dataset": svc_of(request).dataset_label(),
                    "records": len(svc_of(request).records),
                    "roots": svc_of(request).roots()},
    }


@router.post("/config/data/preflight")
def preflight_data(request: Request, body: DataConfig):
    """只检查、不落盘。走后台 job（全库遍历要 10–30 s，不能卡住 HTTP）。

    前端拿到 ``job.id`` 后轮询 ``/api/jobs/{id}``，``result`` 就是预检报告。
    """
    svc = svc_of(request)

    def work(job):
        return _preflight(body, progress=lambda f, m: svc._update_job(job, f, m))

    return {"job": svc.run_job("preflight", work).to_dict()}


@router.post("/config/data")
def save_data_config(request: Request, body: DataConfig):
    """校验通过后写回 config.json，并按需重扫。

    **只改配置**：数据目录全程只读，这里不创建/移动/删除任何数据文件。
    """
    report = _preflight(body)
    if not report["can_save"]:
        raise HTTPException(status_code=400,
                            detail={"message": "预检未通过：至少要有一个能读出记录的 SAC 目录",
                                    "report": report})

    svc = svc_of(request)
    cfg = svc.cfg
    cfg.data_roots = [str(p) for p in _as_paths(body.data_roots)]
    cfg.mfast_root = str(Path(body.mfast_root.strip()).expanduser()) if body.mfast_root.strip() else ""
    cfg.mfast_table_tsv = str(Path(body.mfast_table_tsv.strip()).expanduser()) if body.mfast_table_tsv.strip() else ""
    # 面板没编这两个字段 ⇒ 原样保留（None 表示"没传"）
    if body.mfast_all_tsv is not None and hasattr(cfg, "mfast_all_tsv"):
        t = body.mfast_all_tsv.strip()
        cfg.mfast_all_tsv = str(Path(t).expanduser()) if t else ""
    if body.mfast_nograde_tsv is not None and hasattr(cfg, "mfast_nograde_tsv"):
        t = body.mfast_nograde_tsv.strip()
        cfg.mfast_nograde_tsv = str(Path(t).expanduser()) if t else ""
    cfg.hide_snr_below2 = bool(body.hide_snr_below2)
    cfg.hide_nograde = bool(body.hide_nograde)
    cfg.last_dataset = "config"
    saved_to = ""
    try:
        saved_to = str(cfg.save())
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"写配置失败：{exc}") from exc

    job = None
    if body.rescan:
        job = svc.scan_async(force=True).to_dict()
    return {"ok": True, "savedTo": saved_to, "report": report,
            "job": job, "roots": svc.roots(), "mfastRoot": cfg.mfast_root}


@router.get("/fs/dirs")
def list_dirs(path: str = ""):
    """导入面板的目录浏览：只列子目录（不给文件内容，不能读文件）。"""
    p = Path(path or "~").expanduser()
    if not p.exists():
        raise HTTPException(status_code=404, detail=f"目录不存在：{p}")
    if not p.is_dir():
        raise HTTPException(status_code=400, detail=f"不是目录：{p}")
    try:
        entries = sorted(
            (e for e in os.scandir(p) if e.is_dir() and not e.name.startswith(".")),
            key=lambda e: e.name.lower())
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=f"没有读权限：{p}") from exc
    dirs = [{"name": e.name, "path": str(Path(e.path))} for e in entries[:_MAX_DIR_ENTRIES]]
    return {"path": str(p), "parent": str(p.parent), "dirs": dirs,
            "truncated": len(entries) > _MAX_DIR_ENTRIES,
            "n_entries": len(entries)}
