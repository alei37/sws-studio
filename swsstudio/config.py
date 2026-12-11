"""应用配置与机器相关路径（可在 ~/.config/swsstudio/config.json 覆盖）。"""
from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field, asdict
from datetime import date
from pathlib import Path

APP_NAME = "SWS Studio"
APP_VERSION = "1.0.0"
#: 配置 schema 版本（v0.16 起 3 = 仅 snr3；旧配置在 MainWindow 启动时迁移）
CONFIG_VERSION = 3

PROJECT_ROOT = Path(__file__).resolve().parent.parent
#: 主项目（dsh_workflow）根目录——导出后「回填」命令用；换机器改 config.json
DEFAULT_PROJECT_ROOT = "/home/ljl/dsh/dsh_workflow"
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


# ---------------------------------------------------------------------------
# 生产口径（v0.16：只保留 snrmax=3，snr2 已彻底移除）
#
# 现行口径 = snrmax=3（2026-11-16 用户定）；生产表 3638 行。
# snr2 目录/表不再被读入；旧配置首次启动会把仍指向 snr2 的字段重置成下面这组。
# ---------------------------------------------------------------------------
PRODUCTION_TABLE_TSV = "/mnt/wdblue3t/mfast_in/mfast_ab_measurements.tsv"
MASTER_INDEX_TSV = ("/home/ljl/dsh/dsh_workflow/results/mfast_review/"
                    "master_index.tsv")
CLUSTXY_ROOT = "/mnt/wdblue3t/mfast_in"
ALL_GRADES_TSV = ("/home/ljl/dsh/dsh_workflow/results/mfast_quality/"
                  "mfast_all_grades.tsv")
NOGRADE_TSV = ("/home/ljl/dsh/dsh_workflow/results/mfast_quality/"
               "nograde_diagnosis.tsv")

#: 旧 v0.14/v0.15 配置里指向 snr2 的默认值 —— 迁移时只重置这些（别的自定义字段不动）
LEGACY_SNR2_PATHS = {
    "mfast_all_tsv": ("/home/ljl/dsh/dsh_workflow/results/mfast_quality/"
                      "mfast_all_grades_snr2.tsv"),
    "mfast_nograde_tsv": ("/home/ljl/dsh/dsh_workflow/results/mfast_quality/"
                          "nograde_diagnosis_snr2.tsv"),
    "mfast_clustxy_root": "/mnt/wdblue3t/mfast_in_snrmax2",
}
#: 旧配置里的 snr2 专用字段（新 schema 已删除；load 时会被忽略，save 时自然消失）
DROPPED_LEGACY_FIELDS = ("caliber", "mfast_resel_root", "mfast_config_shim")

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
    # 生产测量表；空 = <mfast_root>/mfast_ab_measurements.tsv
    mfast_table_tsv: str = ""
    # 全评级表（A/B/C/D/N）：生产表只有 AB 级，人眼核算 C/D 要用它
    mfast_all_tsv: str = ALL_GRADES_TSV
    # 无评级成因表（snr_gate / grader_crash / pre_reject）：给「—」加提示用
    mfast_nograde_tsv: str = NOGRADE_TSV
    # 「检查 MFAST」/体检用：MFAST 自带的 .clustxy（逐窗 φ/δt 表，71–80 窗/条）
    mfast_clustxy_root: str = CLUSTXY_ROOT
    # 生产记录映射表（生产表逐条 -> 带频带的 record）。有它走快路径，
    # 没有/失效时回退扫 .res
    production_index_tsv: str = MASTER_INDEX_TSV
    # 配置 schema 版本；v0.14 及以前是 0
    config_version: int = 0
    # 扫描时核对「SAC 字节数 == 632 + 4×npts」（用已打开句柄 fstat ⇒ 零额外 I/O）。
    # 截断文件会**静默少数据**，是新数据到手必查项之一（AGENTS.md 硬规则）。
    verify_sac_size: bool = True
    # 启动即隐藏 MFAST 最大 SNR<2 的记录（只影响显示；文件一个不动）
    hide_snr_below2: bool = True
    # 隐藏「无评级」记录（SNR 闸门/grader 崩溃/前置拒收）——它们没有可用 MFAST 测量
    hide_nograde: bool = True
    demo_workspace: str = str(DEMO_DATA_DIR)
    db_path: str = str(DEFAULT_CONFIG_DIR / "review.sqlite")
    cache_dir: str = str(DEFAULT_CACHE_DIR)
    reviewer: str = "ljl"
    #: 主项目根目录（导出后「回填」命令用；换机器可改 config.json）
    project_root: str = DEFAULT_PROJECT_ROOT
    #: 上次选中的记录与左右分栏宽度（下次启动恢复工作现场）
    last_record_id: str = ""
    splitter_sizes: list[int] = field(default_factory=list)
    #: 主表排序（列号 / 是否升序）；启动时恢复
    sort_column: int = 0
    sort_ascending: bool = True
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
    # v0.17：记住上次用的模式（分析为主，测量模式默认）；自动体检仍默认开
    last_mode: str = "measure"
    auto_health_check: bool = True
    # 看波形的预处理（**只影响画图**，不参与测量）：见 core.preprocess.VIEW_MODES
    #   raw / demean / linear / bp_0.02_20 / bp_0.1_20 / bp_1_8
    view_preprocess: str = "bp_0.02_20"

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

    # ------------------------------------------------------------------
    # 生产表/体检路径
    # ------------------------------------------------------------------
    def effective_table_tsv(self) -> str:
        """生产测量表的实际路径（空 = <mfast_root>/mfast_ab_measurements.tsv）。"""
        if self.mfast_table_tsv:
            return str(self.mfast_table_tsv)
        return str(Path(self.mfast_root) / "mfast_ab_measurements.tsv")

    def migrate_legacy(self) -> bool:
        """把 v0.15 及以前的 snr2 配置重置为 snr3（只改旧 snr2 默认值）。

        不删用户自定义字段；snr2 专用字段在新 schema 里已不存在，
        ``save()`` 后自然消失。迁移前写 ``config.json.bak_snr2_YYYYMMDD``。
        """
        if int(getattr(self, "config_version", 0) or 0) >= CONFIG_VERSION:
            return False
        change = {
            key: (ALL_GRADES_TSV if key == "mfast_all_tsv"
                  else NOGRADE_TSV if key == "mfast_nograde_tsv"
                  else CLUSTXY_ROOT)
            for key, old in LEGACY_SNR2_PATHS.items()
            if getattr(self, key, None) == old
        }
        if str(getattr(self, "mfast_root", "")) == "/mnt/wdblue3t/mfast_in_snrmax2":
            change["mfast_root"] = "/mnt/wdblue3t/mfast_in"
        if "mfast_snr2" in str(getattr(self, "mfast_table_tsv", "")):
            change["mfast_table_tsv"] = ""
        if change:
            path = Path(self.config_path)
            if path.exists():
                bak = path.with_name(path.name + f".bak_snr2_{date.today():%Y%m%d}")
                if not bak.exists():
                    try:
                        shutil.copy2(path, bak)
                    except OSError:
                        pass
            for key, val in change.items():
                setattr(self, key, val)
        self.config_version = CONFIG_VERSION
        self._migration_note = (
            f"snr2 口径已移除：重置 {len(change)} 个旧路径" if change else "配置已升级到 v0.16")
        return True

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
        self.config_version = CONFIG_VERSION
        data = asdict(self)
        data["engine"] = asdict(self.engine)
        # 内部属性不进 JSON
        data.pop("_path", None)
        data.pop("_migration_note", None)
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
