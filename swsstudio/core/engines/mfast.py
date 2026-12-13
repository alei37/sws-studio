"""MFAST 2.2 内核（生产链 gradepick_fb）。

生产链（步骤与 ``docs`` 记录一致）::

    mfast_checkspick_gradepick -f <base>
    mfast_mfm -x 9              -f <base>
    mfast_mfm -r                -f <target>     # gradepick: base；gradepick_fb: 每个 .fbN
    mfast_logfiles -a -s <STA>

硬约束
------
* MFAST **原地改写 SAC** ⇒ 每次在缓存目录建真拷贝、独立子目录、跑前重建；
* 环境必须显式给（PATH/SACHOME/SACAUX、unset GMT6HOME），否则静默零产出；
* 一条记录会得到多行（多滤波器）⇒ 返回 list[Measurement]。
"""
from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np

from ..models import Measurement, Waveform, iso_now, mfast_row_rank
from ..preprocess import window_indices, window_indices_clipped
from .base import Engine, MeasureRequest, error_measurement
from .ev_fast import _align

ENGINE_ID = "mfast"


_BAND_RE = re.compile(r"\.(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)\.fb\d+$")


def _band_from_record(record: str) -> tuple[float, float] | None:
    """从 MFAST 记录名（``<event>.<lo>-<hi>.fb<N>``）解析滤波带。"""
    m = _BAND_RE.search(record or "")
    if not m:
        return None
    return (float(m.group(1)), float(m.group(2)))

def _parse_summ(workdir: Path, base: str) -> list[dict]:
    rows: list[dict] = []
    for path in sorted(glob.glob(str(Path(workdir) / "*.summ"))):
        try:
            lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            parts = [x.strip() for x in line.rstrip().split(",")]
            if len(parts) < 31:
                parts = line.split()
            if len(parts) < 31 or parts[0].startswith("#"):
                continue
            if base and not parts[0].startswith(base):
                continue
            try:
                rows.append(dict(
                    record=parts[0], sta=parts[1],
                    evla=float(parts[7]), evlo=float(parts[8]),
                    dist=float(parts[9]), dep=float(parts[10]), baz=float(parts[12]),
                    # ⚠ summ 里也有 MFAST 自选窗（15=wbeg 16=wend）——MFAST 不用我们传的窗
                    wbeg=float(parts[15]), wend=float(parts[16]),
                    snr=float(parts[19]), tlag=float(parts[20]), dtlag=float(parts[21]),
                    phi=float(parts[22]), dfast=float(parts[23]),
                    anginc=float(parts[24]), grade=parts[30].strip(),
                    band_lo=float(parts[31]) if len(parts) > 31 else 0.0,
                    band_hi=float(parts[32]) if len(parts) > 32 else 0.0,
                ))
            except (ValueError, IndexError):
                continue
    return rows


def _parse_res(workdir: Path, base: str) -> list[dict]:
    """解析 MFAST 的 ``*.res``（每次测量一行）：自选窗 + 该窗测出的 φ/δt。

    列位置（0-based，见 ``.res`` 第 1 行表头）：
    15=wbeg 16=wend 19=SNR 20=tlag 21=Dtlag 22=fast 23=Dfast 30=grade
    31=filt_lo 32=filt_HI 39=ttime(S 拾取)。MFAST **自己**搜窗，不用我们传的窗 —— 这两个值就是它实际用的窗。
    """
    rows: list[dict] = []
    for path in sorted(glob.glob(str(Path(workdir) / "*.res"))):
        try:
            lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            parts = [x.strip() for x in line.rstrip().split(",")]
            if len(parts) < 40 or not parts[0]:
                continue
            if base and not parts[0].startswith(base):
                continue
            try:
                rows.append(dict(
                    record=parts[0],
                    wbeg=float(parts[15]), wend=float(parts[16]),
                    snr=float(parts[19]), tlag=float(parts[20]),
                    # ⚠ 保留 MFAST **原生有符号 ±90°**（生产表 mfast_ab_measurements.tsv
                    #   的 phi_deg 就是这个口径，如 −7.0）⇒ 审核面板数字与生产表逐位一致。
                    #   _align() 对 φ 与 φ+180 等价（实测 rect 都是 0.9859），故不影响快慢波分解。
                    phi=float(parts[22]),
                    grade=parts[30].strip(),
                    band_lo=float(parts[31]), band_hi=float(parts[32]),
                    ttime=float(parts[39]) if parts[39] not in ("", "nan") else None,
                ))
            except (ValueError, IndexError):
                continue
    return rows


def _run(cmd: list[str], cwd: Path, env: dict, timeout: float) -> tuple[int, str, float]:
    t0 = time.perf_counter()
    try:
        p = subprocess.run(cmd, cwd=str(cwd), env=env, text=True,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=timeout)
        return p.returncode, (p.stdout or "").strip(), time.perf_counter() - t0
    except subprocess.TimeoutExpired:
        return 124, f"TIMEOUT {timeout}s", time.perf_counter() - t0
    except FileNotFoundError:
        return 127, f"command not found: {cmd[0]}", time.perf_counter() - t0
    except Exception as exc:                     # noqa: BLE001
        return 1, f"{type(exc).__name__}: {exc}", time.perf_counter() - t0


class MFASTEngine(Engine):
    id = ENGINE_ID
    name = "MFAST 2.2（生产链）"
    version = "2.2"
    kind = "外部程序（生产基准）"
    description = ("Savage et al. (2010) MFAST：自动选窗 + 多滤波器 + 聚类分级。"
                   "gradepick_fb 为生产口径（每滤波器测量），数秒/条。")
    capabilities = ("auto", "multi_row", "production")

    def __init__(self, config: dict | object | None = None) -> None:
        super().__init__(config)
        engine_cfg = self.config.get("engine", {}) or {}
        if not isinstance(engine_cfg, dict):
            import dataclasses
            engine_cfg = dataclasses.asdict(engine_cfg) if dataclasses.is_dataclass(engine_cfg) else {}
        self.mfast_bin = self.config.get("mfast_bin", "")
        self.timeout = float(self.config.get("timeout_s")
                             or engine_cfg.get("mfast_timeout_s") or 900.0)
        self.cache_dir = Path(self.config.get("cache_dir") or tempfile.gettempdir())
        self.variant = str(self.config.get("variant")
                           or engine_cfg.get("mfast_variant") or "gradepick_fb")

    def available(self) -> tuple[bool, str]:
        """MFAST 是否可用。

        ⚠ 2026-11-13：原来是 classmethod，**读不到用户配置的 mfast_bin**
        （只能查 PATH 和硬编码的 /home/ljl/mfast/...）⇒ 用户把 MFAST 装在别处时
        会误报「不可用」。现在用实例的配置（self.mfast_bin / self.config["mfast_bin"]）。
        """
        import shutil as _sh

        bins = ("mfast_checkspick_gradepick", "mfast_mfm", "mfast_logfiles")
        missing = [b for b in bins if _sh.which(b) is None]
        # 用户配置的 mfast_bin 优先
        cfg_bin = str(self.config.get("mfast_bin") or "").strip()
        cand_dirs = [Path(cfg_bin)] if cfg_bin else []
        # 注意：本机 MFAST 不在默认 PATH，用常见位置兜底判断
        cand_dirs.append(Path("/home/ljl/mfast/mfast2.2/mfast/bin"))
        for d in cand_dirs:
            if d.is_dir():
                for b in bins:
                    if (d / b).exists():
                        missing = [m for m in missing if m != b]
        if missing:
            return False, f"缺少可执行文件: {', '.join(missing)}"
        return True, ""

    # ------------------------------------------------------------------
    def measure(self, req: MeasureRequest) -> list[Measurement]:
        t_start = time.perf_counter()
        try:
            return self._measure(req, t_start)
        except Exception as exc:                       # noqa: BLE001
            return [error_measurement(self.id, req, exc, self.variant)]

    def _measure(self, req: MeasureRequest, t_start: float) -> list[Measurement]:
        ok, why = self.available()
        if not ok:
            return [Measurement(engine=self.id, variant=self.variant, status="error",
                                window=req.window, band=req.band, note=why,
                                created_at=iso_now())]
        wf = req.waveform
        base = self._basename(wf, req)
        root = Path(self.cache_dir) / "mfast"
        root.mkdir(parents=True, exist_ok=True)
        workdir = Path(tempfile.mkdtemp(prefix=f"run_{base}_", dir=str(root)))
        try:
            return self._run_chain(req, wf, workdir, base, t_start)
        finally:
            if (self.config.get("keep_workdirs") is not True):
                shutil.rmtree(workdir, ignore_errors=True)

    # ------------------------------------------------------------------
    def _basename(self, wf: Waveform, req: MeasureRequest) -> str:
        meta = wf.sac_meta
        sta = str(meta.get("kstnm") or req.options.get("station") or "STA").strip() or "STA"
        ev = str(req.options.get("event") or "EV").strip() or "EV"
        safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in f"{ev}.{sta}")
        return safe[:60]

    def _write_inputs(self, wf: Waveform, workdir: Path, base: str) -> None:
        from ..sacio import write_sac

        meta = wf.sac_meta
        hdr = dict(
            b=0.0, e=float(wf.npts - 1) / wf.fs,
            stla=meta.get("stla"), stlo=meta.get("stlo"), stel=meta.get("stel"),
            evla=meta.get("evla"), evlo=meta.get("evlo"), evdp=meta.get("evdp"),
            baz=meta.get("baz"), dist=meta.get("dist"), gcarc=meta.get("gcarc"),
            o=0.0, a=0.0, kstnm=str(meta.get("kstnm") or base.split(".")[-1]),
        )
        s_pick = meta.get("t5") or self.config.get("s_pick")
        if s_pick is not None:
            hdr["t5"] = float(s_pick)
            hdr["t0"] = float(s_pick)
        # 清除 SAC 空值
        hdr = {k: v for k, v in hdr.items() if v is not None}
        # 写入前把几何字段换算成 SAC 单位：evdp 米→千米
        if "evdp" in hdr and hdr["evdp"] > 1000:
            hdr["evdp"] = hdr["evdp"] / 1000.0
        for comp, arr in (("e", wf.e), ("n", wf.n), ("z", wf.z)):
            write_sac(workdir / f"{base}.{comp}", arr, wf.fs, hdr)

    # ------------------------------------------------------------------
    def _run_chain(self, req: MeasureRequest, wf: Waveform, workdir: Path,
                   base: str, t_start: float) -> list[Measurement]:
        from ...config import AppConfig

        # ⚠ 用**引擎自己的** config 构造环境（UI 传进来的 AppConfig 已经含 shim 路径、
        #   自定义 mfast_bin 等）；只有拿不到时才回落到用户全局 config.json。
        #   现行 snrmax=3 = 全局安装默认，不再注入 shim。
        cfg = AppConfig()
        for key, val in (self.config or {}).items():
            if key != "engine" and hasattr(cfg, key):
                setattr(cfg, key, val)
        if not (self.config or {}).get("mfast_bin"):
            cfg = AppConfig.load()
        env = cfg.mfast_env(workdir)
        self._write_inputs(wf, workdir, base)
        base = base
        sta = str(wf.sac_meta.get("kstnm") or base.split(".")[-1])
        logs: list[str] = []
        runtime = 0.0

        def step(label: str, cmd: list[str], frac: float) -> tuple[int, str]:
            nonlocal runtime
            req.report(frac, label)
            rc, out, dt = _run(cmd, workdir, env, self.timeout)
            runtime += dt
            logs.append(f"[{label}] rc={rc} {dt:.1f}s")
            return rc, out

        rc1, out1 = step("S 拾取检查", ["mfast_checkspick_gradepick", "-f", base], 0.12)
        if rc1 != 0:
            status = "no_measure" if ("nospick" in out1.lower() or "no pick" in out1.lower()) else "error"
            return [self._fail(req, base, status, f"checkspick rc={rc1}: {out1[-200:]}",
                               runtime, t_start, wf)]
        rc2, out2 = step("自动选滤波器", ["mfast_mfm", "-x", "9", "-f", base], 0.35)
        # ⚠️ MFAST 的 `mfast_findfilt_prod` 有一个已知假失败：若存活滤波器少于 3 个，
        #    最后一句 `[ -f fb3 ] && mv` 返回非零 ⇒ 打印 "no good filter found" 并 exit -1，
        #    但 fb1/fb2 其实已经生成（生产脚本也是忽略 rc 继续）。因此这里以产物为准。
        fb_targets = sorted({Path(p).name[:-2] for p in glob.glob(str(workdir / f"{base}*.fb*.e"))})
        if not fb_targets:
            low = (out2 or "").lower()
            why = "no good filter found（且无 .fbN 产物）"
            if "no good filter" not in low:
                why = f"选滤波器失败 rc={rc2}: {(out2 or '')[-200:]}"
            return [self._fail(req, base, "no_measure", why, runtime, t_start, wf)]
        # 测量
        if self.variant == "gradepick_fb":
            targets = fb_targets
        else:
            targets = [base]
        failed: list[str] = []
        for i, tgt in enumerate(targets):
            rc, _out = step(f"测量 {i + 1}/{len(targets)}", ["mfast_mfm", "-r", "-f", tgt],
                            0.45 + 0.45 * (i + 1) / max(1, len(targets)))
            # ⚠ rc 不能丢：某一个滤波带失败时结果会安静地少一条，
            #   用户会以为「这条记录就是只测出 N 个频带」。
            if rc != 0:
                failed.append(Path(str(tgt)).name)
        step("汇总", ["mfast_logfiles", "-a", "-s", sta], 0.97)
        req.report(0.99, "解析结果")
        rows = _parse_summ(workdir, base)
        if not rows:
            return [self._fail(req, base, "no_measure",
                               "summ 无本记录测量行；" + " | ".join(logs[-3:]),
                               runtime, t_start, wf)]
        # MFAST 自己选的窗（每个滤波带一行）—— 用来在波形上核对它到底测了哪一段
        self._res_rows = _parse_res(workdir, base)
        ms = self._to_measurements(req, wf, base, rows, runtime, t_start, logs)
        if failed:
            warn = f"部分滤波带测量失败（mfast_mfm rc≠0）：{', '.join(failed)}"
            for m in ms:
                m.note = (m.note + "；" + warn) if m.note else warn
        return ms

    # ------------------------------------------------------------------
    def _fail(self, req: MeasureRequest, base: str, status: str, note: str,
              runtime: float, t_start: float, wf: Waveform) -> Measurement:
        return Measurement(
            engine=self.id, variant=self.variant, mode="auto", status=status,
            window=req.window, band=(0.0, 0.0), note=note, runtime_s=time.perf_counter() - t_start,
            created_at=iso_now(),
            artifacts=self._viz_artifacts(wf, req, None, None),
        )

    def _viz_artifacts(self, wf: Waveform, req: MeasureRequest,
                       phi: float | None, dt: float | None,
                       window: tuple[float, float] | None = None) -> dict:
        """画图用的原始片段。

        ⚠ `window` = **MFAST 自己选的窗**（wbeg/wend）。MFAST 不用我们请求的窗
        （它只拿 S 拾取自己搜窗）⇒ 用请求窗画 fast/slow 会与它实际测的窗不符。
        """
        win = window or req.window
        i0, i1, clipped = window_indices_clipped(wf, win[0], win[1])
        # ⚠ 数组从 i0 切，t 也必须从 i0 起（原来漏了 i0 ⇒ 快慢波图横轴 0~1.5 s，
        #   S 拾取线跑到图外；history.py / ev_fast.py 都是对的，只有这里漏了）
        t = wf.t0 + (i0 + np.arange(i1 - i0)) / wf.fs
        art = dict(t=t, e_raw=wf.e[i0:i1].copy(), n_raw=wf.n[i0:i1].copy(),
                   z_raw=wf.z[i0:i1].copy(), window_clipped=bool(clipped),
                   s_pick=(req.options or {}).get("s_pick"))
        if phi is not None and dt is not None:
            ew = wf.e[i0:i1] - np.mean(wf.e[i0:i1])
            nw = wf.n[i0:i1] - np.mean(wf.n[i0:i1])
            fast, slow, slow_adv, e_rec, n_rec = _align(ew, nw, phi, dt, wf.fs)
            art.update(dict(e=ew, n=nw, fast=fast, slow=slow, slow_aligned=slow_adv,
                            align_tail=int(round(abs(float(dt)) * wf.fs)),
                            e_rec=e_rec, n_rec=n_rec))
        return art

    # ------------------------------------------------------------------
    def _to_measurements(self, req: MeasureRequest, wf: Waveform, base: str,
                         rows: list[dict], runtime: float, t_start: float,
                         logs: list[str]) -> list[Measurement]:
        out: list[Measurement] = []
        # ⚠ 排序必须与生产重选规则一致（AB 同级 → SNR 最大 → |Dfast| 最小），
        #   否则「当前显示/状态栏」那条可能不是生产表那条 ⇒ 审核锚点对不上。
        rows = sorted(rows, key=mfast_row_rank, reverse=True)
        res_by_record = {w.get("record"): w for w in (getattr(self, "_res_rows", []) or [])}
        for r in rows:                          # ⚠ 不再截断（截断会静默丢行）
            grade = r["grade"] or ""
            is_null = bool(grade) and grade[0].upper() == "N"
            q = dict(snr=r["snr"], dfast_deg=r["dfast"], dtlag_s=r["dtlag"],
                     snr_kind="mfast_filtered",   # 与 EV 的 raw_rms 口径不同，别混用
                     anginc_deg=r["anginc"], baz_deg=r["baz"], dist_km=r["dist"],
                     depth_km=r["dep"])
            # 生产口径：φ 用 MFAST 原生有符号值（不折 180），δt 为正（慢波滞后）。
            # MFAST 的 (φ, δt<0) 与 (φ+90, |δt|) 是同一个解的两种写法；实测 tlag 全 ≥0，
            # 但仍做归一：tlag<0 ⇒ 快轴其实在 φ+90（实测 (83°, −0.045) 与 (−7°, +0.045) 等价）。
            phi = float(r["phi"])
            dt = float(r["tlag"])
            if dt < 0:
                phi += 90.0
                dt = -dt
            # ⚠ 本行对应的 MFAST 自选窗：优先用同名 .res 行（逐位一致），
            #   退化到 summ 自带的 wbeg/wend，再退化到请求窗。
            w = res_by_record.get(r.get("record"))
            if w and w.get("wbeg") is not None:
                win = (float(w["wbeg"]), float(w["wend"]))
            elif r.get("wbeg") is not None:
                win = (float(r["wbeg"]), float(r["wend"]))
            else:
                win = tuple(req.window)
            art = self._viz_artifacts(wf, req, phi, dt, window=win) if not is_null else \
                self._viz_artifacts(wf, req, None, None, window=win)
            # 本行的窗（UI 只显示这一条 ⇒ 不会再「显示另一个滤波带的窗」）
            art["mfast_windows"] = [dict(
                wbeg=win[0], wend=win[1],
                band_lo=(w or {}).get("band_lo", r.get("band_lo", 0.0)),
                band_hi=(w or {}).get("band_hi", r.get("band_hi", 0.0)),
                phi=phi, dt_s=dt, grade=grade,
                snr=r.get("snr"), dfast_deg=r.get("dfast"),
                record=r.get("record", ""),
            )]
            # 全部滤波带的窗（仅供对照，不参与显示）
            all_wins = getattr(self, "_res_rows", []) or []
            if all_wins:
                art["all_mfast_windows"] = [
                    dict(wbeg=x["wbeg"], wend=x["wend"], band_lo=x["band_lo"],
                         band_hi=x["band_hi"], phi=x["phi"], dt_s=x["tlag"],
                         grade=x["grade"], record=x.get("record", ""))
                    for x in all_wins
                ]
            out.append(Measurement(
                engine=self.id, variant=self.variant, mode="auto",
                status="null" if is_null else "ok",
                phi_deg=phi, dt_s=dt, window=win,
                band=_band_from_record(r["record"]) or (0.0, 0.0),
                quality=q, grade=grade,
                note=f"snr={r['snr']:.3g} Dfast={r['dfast']:.2f}° Dtlag={r['dtlag'] * 1000:.0f} ms"
                     f" anginc={r['anginc']:.1f}° rec={r['record']}",
                runtime_s=runtime, created_at=iso_now(), artifacts=art,
            ))
        if not out:
            return [self._fail(req, base, "error", "解析结果为空", runtime, t_start, wf)]
        return out
