"""进程内单例服务：工作区状态、扫描、测量、判定库、缓存。

**并发模型**
- FastAPI 默认在线程池里跑同步路由 ⇒ 这里的锁都是 ``threading.Lock``；
- 全局「单写者」：扫描 / 检查 / 批量体检同一时刻只跑一个，其余排队（多标签页共享）；
- 所有对 ``core`` 的调用都在锁外做重活、锁内只改状态。
"""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..config import AppConfig
from ..core.catalog import (annotate_max_snr, best_grade, best_row,
                            load_nograde_tsv, scan_workspace)
from ..core.models import Record
from ..core.review_store import ReviewStore

LOG = logging.getLogger("swsstudio.web.services")


def _jsonable(obj):
    """递归转成纯 JSON 类型（numpy 标量 / ndarray / Path / 其它对象 str 兜底）。"""
    import numpy as np

    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return np.round(obj, 6).tolist()
    if isinstance(obj, (np.floating, np.integer, np.bool_)):
        return obj.item()
    if isinstance(obj, Path):
        return str(obj)
    if hasattr(obj, "to_dict"):
        try:
            return _jsonable(obj.to_dict())
        except Exception:  # noqa: BLE001
            pass
    return str(obj)


class JobState:
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class Job:
    id: str
    kind: str
    state: str = JobState.QUEUED
    progress: float = 0.0
    message: str = ""
    result: Any = None
    error: str = ""
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    cancel: threading.Event = field(default_factory=threading.Event)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "state": self.state,
            "progress": round(float(self.progress), 4), "message": self.message,
            "error": self.error,
            "elapsed": round(time.time() - self.started_at, 2),
        }


class WorkspaceService:
    """一条进程的工作区：记录列表 + 扫描 + 判定库 + 缓存。"""

    def __init__(self, cfg: AppConfig):
        self.cfg = cfg
        self._lock = threading.RLock()
        self._write_lock = threading.Lock()      # 单写者（扫描/检查同一时刻只一个）
        self._store_lock = threading.RLock()     # 判定库访问串行化（同连接多线程）
        self.records: list[Record] = []
        self.rec_by_id: dict[str, Record] = {}
        self.stats: dict = {}
        self.loaded_at: float = 0.0
        self.scan_state: dict = {"running": False, "message": "未扫描", "progress": 0.0}
        self._nograde: dict = load_nograde_tsv(getattr(cfg, "mfast_nograde_tsv", ""))
        # ⚠ 所有 store 都要 check_same_thread=False：FastAPI 在线程池里跑同步路由，
        #   同一个服务实例会被不同线程访问；写操作由 _lock / _write_lock 串行化。
        self._store = ReviewStore(cfg.db_path, check_same_thread=False)
        self._wave_cache: dict[str, tuple[float, Any]] = {}
        self._measure_cache: dict[str, list] = {}
        self.jobs: dict[str, Job] = {}
        self.health: dict[str, dict] = {}      # record_id → QcResult dict（扫描后自动体检填充）
        self.health_counts: dict[str, int] = {}
        self.health_n: int = 0
        self._job_listeners: list[Callable[[dict], None]] = []

    @property
    def store(self) -> ReviewStore:
        """判定库（跨线程共享连接 ⇒ sqlite 串行化 + 自旋超时）。"""
        return self._store

    # ------------------------------------------------------------ 基础
    def dataset_label(self) -> str:
        return getattr(self.cfg, "last_dataset", "") or "config"

    def roots(self) -> list[str]:
        kind = getattr(self.cfg, "last_dataset", "demo")
        if kind == "demo":
            return [self.cfg.demo_workspace]
        return list(self.cfg.data_roots)

    def nograde_info(self, rec: Record) -> dict | None:
        return self._nograde.get((rec.lineage or "", rec.station, rec.basename))

    def max_snr(self, rec: Record) -> float | None:
        v = (rec.meta or {}).get("max_snr")
        try:
            return None if v in (None, "") else float(v)
        except (TypeError, ValueError):
            return None

    def reviews(self) -> dict:
        with self._store_lock:
            return self.store.get_reviews()

    # ------------------------------------------------------------ 扫描
    def scan(self, *, force: bool = False, kind: str | None = None,
             progress: Callable[[str, float], None] | None = None) -> dict:
        """同步扫描（调用方负责放线程里跑）。返回统计。"""
        if kind:
            self.cfg.last_dataset = kind
        roots = self.roots()
        readable = [r for r in roots if Path(r).expanduser().is_dir()]
        if not readable:
            # ⚠ 一个数据根都读不到（盘没挂 / 路径写错）⇒ 直接报错，别把全库判定标成孤儿
            raise RuntimeError(f"数据根目录都读不到：{roots}")
        with self._lock:
            self.scan_state = {"running": True, "message": "扫描中…", "progress": 0.0}
        t0 = time.perf_counter()

        def _p(n: int, total: int) -> None:
            frac = 0.0 if not total else min(0.95, n / max(1, total) * 0.9)
            with self._lock:
                self.scan_state.update({"progress": frac,
                                        "message": f"已收录 {n} 条 / 文件名 {total}"})
            if progress:
                progress(f"已收录 {n} 条 / 文件名 {total}", frac)

        recs, stats = scan_workspace(
            roots,
            mfast_root=self.cfg.mfast_root or None,
            progress=_p,
            all_grades_tsv=getattr(self.cfg, "mfast_all_tsv", None),
            verify_sizes=bool(getattr(self.cfg, "verify_sac_size", True)),
            table_tsv=getattr(self.cfg, "mfast_table_tsv", None) or None,
            cache_dir=getattr(self.cfg, "cache_dir", None),
            use_cache=not force,
            nograde_tsv=getattr(self.cfg, "mfast_nograde_tsv", None),
        )
        # 与桌面版一致：再挂一次 max SNR（扫描内部已做，这里幂等）
        try:
            annotate_max_snr(recs, getattr(self.cfg, "mfast_nograde_tsv", ""))
        except Exception:  # noqa: BLE001
            LOG.debug("annotate_max_snr 跳过", exc_info=True)
        with self._lock:
            self.records = recs
            self.rec_by_id = {r.id: r for r in recs}
            self.stats = dict(stats or {})
            self.stats["elapsed_s"] = round(time.perf_counter() - t0, 2)
            self.stats["roots"] = roots
            self.stats["dataset"] = self.dataset_label()
            self.loaded_at = time.time()
            self._wave_cache.clear()
            self._measure_cache.clear()
            # MFAST 重跑是原地覆盖同名 .sf/.clustxy ⇒ 不清六联图 LRU 会一直显示旧图
            try:
                from ..core.mfast_panels import clear_cache as _clear_panels
                _clear_panels()
            except Exception:  # noqa: BLE001
                LOG.debug("清六联图缓存失败", exc_info=True)
            self.scan_state = {"running": False, "message": "完成", "progress": 1.0}
        try:
            with self._store_lock:
                self.store.upsert_records(recs)
        except Exception:  # noqa: BLE001
            LOG.warning("判定库 upsert 失败", exc_info=True)
        try:                        # 无评级原因表会被诊断脚本重写 ⇒ 每轮扫描重读
            fresh = load_nograde_tsv(getattr(self.cfg, "mfast_nograde_tsv", ""))
            if fresh is not None:
                with self._lock:
                    self._nograde = fresh
        except Exception:  # noqa: BLE001
            LOG.debug("重读无评级原因表失败", exc_info=True)
        if getattr(self.cfg, "auto_health_check", True) and recs:
            # 扫描完自动体检（旧桌面版行为）：否则「体检=稳/可疑」筛选与健康列全空。
            # 有落盘快照且覆盖当前记录时直接恢复 —— 重启后 1 秒就能用，不必等 1~2 分钟。
            try:
                if self.load_health_snapshot():
                    return self.stats
            except Exception:  # noqa: BLE001  快照坏了不该挡住扫描
                LOG.warning("体检快照恢复失败，改为重跑", exc_info=True)
            self.auto_health_async()
        return self.stats

    def scan_async(self, *, force: bool = False, kind: str | None = None) -> Job:
        return self.run_job("scan", lambda job: self._scan_job(job, force, kind))

    def _scan_job(self, job: Job, force: bool, kind: str | None) -> dict:
        stats = self.scan(force=force, kind=kind,
                          progress=lambda msg, frac: self._update_job(job, frac, msg))
        return stats

    # ------------------------------------------------------------ 记录
    def get(self, record_id: str) -> Record | None:
        return self.rec_by_id.get(record_id)

    def best(self, rec: Record) -> dict | None:
        return best_row(rec)

    def waveform(self, rec: Record):
        """带缓存的波形加载（LRU 32 条）。"""
        from ..core.sacio import load_record

        key = rec.id
        now = time.time()
        with self._lock:
            hit = self._wave_cache.get(key)
            if hit and now - hit[0] < 600:
                return hit[1]
        wf = load_record(rec)
        with self._lock:
            self._wave_cache[key] = (now, wf)
            if len(self._wave_cache) > 32:
                oldest = min(self._wave_cache.items(), key=lambda kv: kv[1][0])[0]
                self._wave_cache.pop(oldest, None)
        return wf

    def remember_measurements(self, record_id: str, rows: list) -> None:
        with self._lock:
            self._measure_cache[record_id] = list(rows)
            while len(self._measure_cache) > 160:
                self._measure_cache.pop(next(iter(self._measure_cache)))

    def measurements_for(self, record_id: str) -> list:
        with self._lock:
            return list(self._measure_cache.get(record_id) or [])

    # ------------------------------------------------------------ 任务
    def active_job(self, kind: str) -> Job | None:
        """同类任务里仍在排队/运行的那一个（避免重复点「扫描」起两个）。"""
        with self._lock:
            for j in self.jobs.values():
                if j.kind == kind and j.state in (JobState.QUEUED, JobState.RUNNING):
                    return j
        return None

    def cancel_job(self, job_id: str) -> bool:
        j = self.jobs.get(job_id)
        if j is None:
            return False
        j.cancel.set()
        # 测量内核注册了自己的 cancel Event（见 measure_routes._RUNNING）
        ev = _RUNNING_CANCELS.get(job_id)
        if ev is not None:
            ev.set()
        self._update_job(j, j.progress, "取消中…")
        return True

    def run_job(self, kind: str, fn: Callable[[Job], Any]) -> Job:
        job = Job(id=uuid.uuid4().hex[:12], kind=kind)
        with self._lock:
            self.jobs[job.id] = job
        with self._lock:
            self._trim_jobs()
        t = threading.Thread(target=self._job_runner, args=(job, fn), daemon=True,
                             name=f"sws-job-{kind}")
        t.start()
        return job

    def _job_runner(self, job: Job, fn: Callable[[Job], Any]) -> None:
        with self._write_lock:
            if job.cancel.is_set():
                job.state = JobState.CANCELLED
                job.finished_at = time.time()
                self._notify(job)
                return
            job.state = JobState.RUNNING
            self._notify(job)
            try:
                if job.cancel.is_set():
                    # 排队期间被取消：不跑、不留半截结果
                    job.state = JobState.CANCELLED
                    return
                # ⚠ 结果就地清洗成纯 JSON 类型（numpy 标量/Path → 原生），
                # 否则 /api/jobs/{id} 与 /api/health/batch 都会 500
                job.result = _jsonable(fn(job))
                job.state = JobState.CANCELLED if job.cancel.is_set() else JobState.DONE
                job.progress = 1.0
            except Exception as exc:  # noqa: BLE001
                LOG.exception("任务失败: %s", job.kind)
                job.state = JobState.FAILED
                job.error = f"{type(exc).__name__}: {exc}"
            finally:
                _RUNNING_CANCELS.pop(job.id, None)
                job.finished_at = time.time()
                self._notify(job)

    def _update_job(self, job: Job, frac: float, msg: str = "") -> None:
        job.progress = max(0.0, min(1.0, float(frac)))
        if msg:
            job.message = msg
        self._notify(job)

    def add_job_listener(self, fn: Callable[[dict], None]) -> None:
        with self._lock:
            self._job_listeners.append(fn)

    def remove_job_listener(self, fn: Callable[[dict], None]) -> None:
        with self._lock:
            try:
                self._job_listeners.remove(fn)
            except ValueError:
                pass

    def _notify(self, job: Job) -> None:
        payload = job.to_dict()
        for fn in list(self._job_listeners):
            try:
                fn(payload)
            except Exception:  # noqa: BLE001
                pass

    def get_job(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    _MAX_JOBS = 24

    def _trim_jobs(self) -> None:
        """只留最近 N 个任务：扫描每次都会起一个 health job，其 result 是
        3635 条结果的深拷贝（≈3.6 MB），不裁就是线性内存增长。"""
        if len(self.jobs) <= self._MAX_JOBS:
            return
        keep = sorted(self.jobs.values(), key=lambda j: j.started_at)[-self._MAX_JOBS:]
        keep_ids = {j.id for j in keep}
        self.jobs = {k: v for k, v in self.jobs.items() if k in keep_ids}

    def recent_jobs(self, limit: int = 20) -> list[dict]:
        with self._lock:
            jobs = sorted(self.jobs.values(), key=lambda j: j.started_at, reverse=True)
        return [j.to_dict() for j in jobs[:limit]]


#: job id → threading.Event（测量内核的取消信号；由 measure_routes 注册/注销）
_RUNNING_CANCELS: dict[str, threading.Event] = {}

_SHARED: dict[str, WorkspaceService] = {}


def get_service(cfg: AppConfig) -> WorkspaceService:
    """每份配置（db_path）一个服务实例；测试里可 ``reset_services()``。"""
    key = str(Path(cfg.db_path).expanduser())
    svc = _SHARED.get(key)
    if svc is None:
        svc = WorkspaceService(cfg)
        _SHARED[key] = svc
    return svc


def reset_services() -> None:
    for svc in list(_SHARED.values()):
        try:
            svc.store.close()
        except Exception:  # noqa: BLE001
            pass
    _SHARED.clear()

def _install_auto_health() -> None:
    """扫描后自动体检（旧桌面版行为）。

    实现放这里而不是 ``__init__`` 附近：``scan()`` 里调用 ``auto_health_async``，
    但用户在 v1.0.1 反馈「扫描完体检列全空」—— 根因就是这个方法漏了定义。
    """
    # ---------------------------------------------------- 体检快照（落盘）
    def _health_snapshot_path(self) -> Path:
        cache = Path(getattr(self.cfg, "cache_dir", "~/.cache/swsstudio")).expanduser()
        return cache / "health_snapshot.json"

    def _health_fingerprint(self) -> str:
        """体检快照的失效指纹：记录 id 集合 + 生产表 stat。

        只比 id 数不够（换一条也是同样条数）；只比生产表 mtime 也不够（新一期数据
        落盘时表可能没动）。
        """
        import hashlib
        h = hashlib.sha1()
        for rid in sorted(self.rec_by_id):
            h.update(rid.encode("utf-8", "replace"))
            h.update(b"\n")
        try:
            tsv = Path(str(self.cfg.effective_table_tsv()))
            st = tsv.stat()
            h.update(f"{st.st_size}:{st.st_mtime_ns}".encode())
        except OSError:
            h.update(b"no-tsv")
        return h.hexdigest()

    def save_health_snapshot(self) -> None:
        """把批量体检结果写盘：重启后能秒恢复「体检=稳/可疑」筛选和每行徽标。"""
        with self._lock:
            payload = {"n": self.health_n, "counts": dict(self.health_counts),
                       "fp": self._health_fingerprint(),
                       "results": dict(self.health)}
        if not payload["results"]:
            return
        try:
            path = self._health_snapshot_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)              # 原子替换，避免半截文件
        except OSError:
            LOG.debug("体检快照写盘失败", exc_info=True)

    def load_health_snapshot(self) -> bool:
        """读回上次的体检快照；记录集合变了就不复用（返回 False 让上层重跑）。"""
        try:
            path = self._health_snapshot_path()
            if not path.is_file():
                return False
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        results = raw.get("results") or {}
        if not results:
            return False
        # ⚠ 双向校验：既不能有「快照里有、现在没了」，也不能有「现在有、快照里没有」。
        #   只查前一半会漏掉「新一期数据落盘」⇒ 新记录永远没有体检结果，
        #   体检筛选把它当 no_prod；生产表重跑后也会继续显示旧 level。
        missing = [rid for rid in results if rid not in self.rec_by_id]
        if missing:
            LOG.info("体检快照有 %d 条记录本次没扫到，丢弃快照", len(missing))
            return False
        fresh = raw.get("fp")
        now_fp = self._health_fingerprint()
        if fresh and fresh != now_fp:
            LOG.info("记录集合/生产表变了（fp %s → %s），丢弃快照重跑体检",
                     str(fresh)[:12], str(now_fp)[:12])
            return False
        with self._lock:
            self.health = results
            self.health_counts = raw.get("counts") or {}
            self.health_n = int(raw.get("n") or len(results))
        LOG.info("已从快照恢复体检结果：%d 条", len(results))
        return True

    def auto_health_async(self) -> "Job | None":
        existing = self.active_job("health")
        if existing is not None:
            return existing
        from .check_service import JobCancelled, batch_health

        def work(job: Job) -> dict:
            try:
                res = batch_health(self, report=lambda f, m: self._update_job(job, f, m),
                                   is_cancelled=job.cancel.is_set)
            except JobCancelled:
                return {"cancelled": True, "results": {}, "counts": {}, "n": 0}
            with self._lock:
                self.health = res.get("results") or {}
                self.health_counts = res.get("counts") or {}
                self.health_n = int(res.get("n") or 0)
            self.save_health_snapshot()
            return res

        return self.run_job("health", work)

    WorkspaceService._health_snapshot_path = _health_snapshot_path
    WorkspaceService._health_fingerprint = _health_fingerprint
    WorkspaceService.save_health_snapshot = save_health_snapshot
    WorkspaceService.load_health_snapshot = load_health_snapshot
    WorkspaceService.auto_health_async = auto_health_async


_install_auto_health()
