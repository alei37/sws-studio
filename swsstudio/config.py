"""应用配置与机器相关路径（可在 ~/.config/swsstudio/config.json 覆盖）。"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, asdict
from pathlib import Path

APP_NAME = "SWS Studio"
APP_VERSION = "0.14.0"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_DIR = Path(os.environ.get("SWSSTUDIO_CONFIG_DIR",
                                         os.path.expanduser("~/.config/swsstudio")))
DEFAULT_CACHE_DIR = Path(os.environ.get("SWSSTUDIO_CACHE_DIR",
                                        os.path.expanduser("~/.cache/swsstudio")))
DEMO_DATA_DIR = PROJECT_ROOT / "demo_data"

# ---- 机器相关默认值（本机 ljl-pc；换机器请改 config.json） ----
MFAST_BIN = "/home/ljl/mfast/mfast2.2/mfast/bin"
SPLIT_BIN = "/home/ljl/mfast/mfast2.2/split_mfm/bin"
TAUP_BIN = "/home/ljl/src/TauP-2.6.1/bin"
SAC_BIN = "/usr/local/sac/bin"
SACHOME = "/usr/local/sac"
SACAUX = "/usr/local/sac/aux"
GMT_BIN = "/home/ljl/miniforge3/envs/gmt/bin"

# 波形数据根 = cut 产物目录（只读）。
# ⚠ 不要把 /mnt/wdblue3t/mfast_in 也当波形根：那是送给 MFAST 的**拷贝**，
#   MFAST 会原地改写其中的 SAC，且与 cut_m95 内容重复 ⇒ 扫它会让每条记录出现两遍。
#   历史 MFAST 结果另有专用的 mfast_root（读 mfast_ab_measurements.tsv / *.summ）。
DEFAULT_DATA_ROOTS = [
    "/mnt/wdblue3t/cut_m95",
]

BAND_PRESETS = [
    ("1–8 Hz（MFAST 生产带）", (1.0, 8.0)),
    ("1–5 Hz", (1.0, 5.0)),
    ("2–10 Hz", (2.0, 10.0)),
    ("0.5–2 Hz", (0.5, 2.0)),
    ("1–20 Hz", (1.0, 20.0)),
]
# ⚠ PySide6 6.9.2 的 QComboBox.findData 对**模块级常量 tuple** 会返回 -1
#   （字面量 tuple 可以）⇒ 频带下拉一律用「遍历 itemData 比对」的下标法，
#   不要用 findData((lo, hi))。见 tests/test_v07.py。


@dataclass
class EngineConfig:
    mfast_enabled: bool = True
    mfast_variant: str = "gradepick_fb"
    mfast_timeout_s: float = 900.0
    ev_phi_step: float = 1.0
    # 保留 MFAST 的临时工作目录（.res/.error 等调试产物）——原来代码里读这个键，
    # 但配置里根本没有 ⇒ 永远是 None ⇒ 工作目录恒被删掉（想调试也没得看）。
    keep_workdirs: bool = False


@dataclass
class AppConfig:
    data_roots: list[str] = field(default_factory=lambda: list(DEFAULT_DATA_ROOTS))
    mfast_root: str = "/mnt/wdblue3t/mfast_in"
    # ⚠ 生产口径是 snrmax=2（2026-11-12 用户拍板），它的「重选后」结果在这里：
    #     <root>/<血缘>/<STA>/selroseAB.<STA>.summ  ← 与生产表 mfast_ab_measurements.tsv 逐行一致
    # mfast_root 里的 *.res 是 snrmax=3 旧口径 ⇒ 回放要用这个目录，否则 φ/δt 与生产表对不上。
    mfast_resel_root: str = "/mnt/wdblue3t/mfast_in_snrmax2_resel"
    # 全评级表（A/B/C/D/N）：mfast_ab_measurements.tsv 只有 AB 级，人眼核算 C/D 要用它
    # ⚠ 必须用 **snr2 版**（生产口径 snrmax=2）；旧的无后缀版是 snrmax=3 旧口径。
    mfast_all_tsv: str = ("/home/ljl/dsh/dsh_workflow/results/mfast_quality/"
                          "mfast_all_grades_snr2.tsv")
    # 无评级成因表（snr_gate / grader_crash / pre_reject）：给「—」加提示用（同上，snr2 版）
    mfast_nograde_tsv: str = ("/home/ljl/dsh/dsh_workflow/results/mfast_quality/"
                              "nograde_diagnosis_snr2.tsv")
    # ⚠ MFAST 的 snrmax 闸门在宏文件里：全局安装是 snrmax=3（**旧口径**），
    #   生产用的是 shim（MACRODIR 指自己的 macros/sn_rms_filtprod，snrmax 3→2）。
    #   mfast_mfm 等脚本是 `source mfast_config` ⇒ **PATH 里谁排在前面谁生效**。
    #   把这个目录放最前 ⇒ GUI 里 Ctrl+M 重跑与生产口径一致（不改全局安装）。
    mfast_config_shim: str = "/home/ljl/dsh/dsh_workflow/scripts/mfast_snrmax2"
    # 「检查 MFAST」模式用：MFAST 自带的 **.clustxy**（逐窗 φ/δt 真值表，每条记录
    # 75 个候选窗 = 5 起点 × 15 终点）⇒ 不用重算就能看「换个测量窗结果动多少」。
    # 目录结构：<root>/<血缘>/<STA>/<event>.<STA>.<lo>-<hi>.fbN.clustxy
    # ⚠ 要用 **snr2 新跑**的目录（mfast_in_snrmax2，18023 个）；旧 mfast_in 只有 40 个。
    mfast_clustxy_root: str = "/mnt/wdblue3t/mfast_in_snrmax2"
    # 扫描时核对「SAC 字节数 == 632 + 4×npts」（用已打开句柄 fstat ⇒ 零额外 I/O）。
    # 截断文件会**静默少数据**，是新数据到手必查项之一（AGENTS.md 硬规则）。
    verify_sac_size: bool = True
    demo_workspace: str = str(DEMO_DATA_DIR)
    db_path: str = str(DEFAULT_CONFIG_DIR / "review.sqlite")
    cache_dir: str = str(DEFAULT_CACHE_DIR)
    reviewer: str = "ljl"
    default_band: tuple[float, float] = (1.0, 8.0)
    # 默认测量窗 = S 拾取前 0.5 s 到后 0.9 s（共 1.4 s）。
    # 依据（2026-11-12 窗长正交试验）：窗长是主导误差项，0.5 s 窗 δt 饱和 24–29 %、
    # φ 与 1.5 s 窗差 36–38°；最优固定窗 1.25 s，故默认落在 1.25–1.5 s 区间。
    # MFAST 自己选的窗几何是 S−1.1 … S+0.69（中位长 1.64 s），见 docs/ARCHITECTURE.md。
    default_window_pre: float = 0.5
    default_window_post: float = 0.9
    tlag_max: float = 0.5
    # 主题：light（默认，白底）/ dark
    theme: str = "light"
    engine: EngineConfig = field(default_factory=EngineConfig)
    mfast_bin: str = MFAST_BIN
    split_bin: str = SPLIT_BIN
    taup_bin: str = TAUP_BIN
    sac_bin: str = SAC_BIN
    sachome: str = SACHOME
    sacaux: str = SACAUX
    gmt_bin: str = GMT_BIN
    max_cache_artifacts: int = 12
    # 上次用的数据集（demo / config）与核验队列路径：下次启动直接续上
    last_dataset: str = "demo"
    last_queue_path: str = ""

    # ------------------------------------------------------------------
    def __post_init__(self) -> None:
        # 配置文件跟**数据库同目录** ⇒ 自检脚本用临时库时，写配置不会覆盖用户的
        # ~/.config/swsstudio/config.json（踩过一次：realcheck 把临时 db_path 写进了用户配置）。
        self._path: Path | None = None
        if Path(self.db_path).parent != DEFAULT_CONFIG_DIR:
            self._path = Path(self.db_path).parent / "config.json"

    @property
    def config_path(self) -> Path:
        """这份配置实际写到哪个文件。"""
        return Path(self._path or (DEFAULT_CONFIG_DIR / "config.json"))

    def set_path(self, path: Path | str) -> Path:
        """显式指定配置文件的落盘位置（load/save 内部也用）。"""
        self._path = Path(path)
        return self._path

    @classmethod
    def load(cls, path: Path | None = None) -> "AppConfig":
        path = Path(path or (DEFAULT_CONFIG_DIR / "config.json"))
        cfg = cls()
        cfg._path = path
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if "engine" in raw and isinstance(raw["engine"], dict):
                    raw["engine"] = EngineConfig(**raw["engine"])
                for key, val in raw.items():
                    if hasattr(cfg, key):
                        setattr(cfg, key, val)
            except Exception:                    # noqa: BLE001  配置坏了不阻塞启动
                pass
        return cfg

    def save(self, path: Path | None = None) -> Path:
        path = Path(path or self.config_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = asdict(self)
        data["engine"] = asdict(self.engine)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    # ------------------------------------------------------------------
    def ensure_dirs(self) -> None:
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        Path(self.cache_dir).mkdir(parents=True, exist_ok=True)

    def mfast_env(self, workdir: Path | None = None) -> dict:
        env = dict(os.environ)
        parts = [self.mfast_bin, self.split_bin, self.taup_bin, self.sac_bin,
                 self.gmt_bin, "/home/ljl/src/PROGRAMS.330/bin", "/home/ljl/bin",
                 "/home/ljl/.local/bin", "/usr/local/bin", "/usr/bin", "/bin"]
        # ⚠ snrmax shim 必须排在 mfast_bin **前面**：mfast_mfm 脚本头是
        #   `source mfast_config` ⇒ 它按 PATH 找配置，shim 里的副本 MACRODIR 指向
        #   自己那份 macros（sn_rms_filtprod 里 snrmax 3→2）⇒ 与生产口径一致。
        shim = str(self.mfast_config_shim or "")
        if shim and Path(shim).is_dir():
            parts.insert(0, shim)
        env["PATH"] = ":".join([p for p in parts if p] + [env.get("PATH", "")])
        env.pop("GMT6HOME", None)
        env["SACHOME"] = self.sachome
        env["SACAUX"] = self.sacaux
        env["SAC_USE_DATABASE"] = "0"
        env.setdefault("MPLCONFIGDIR", "/tmp/mplconfig_swsstudio")
        if workdir is not None:
            for key, sub in (("GMT_SESSIONDIR", ".gmt/sessions"),
                             ("GMT_WORKDIR", ".gmt/work")):
                p = Path(workdir) / sub
                p.mkdir(parents=True, exist_ok=True)
                env[key] = str(p)
        return env
