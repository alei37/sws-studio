"""pytest 共享设置（v1.0 Web 版：不再有 GUI 测试，纯 core + Web API）。"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

# ⚠ 测试隔离：任何用例都不得读到/写用户真实的 ~/.config/swsstudio（判定库在那儿）。
# 在导入 AppConfig 之前把配置根改到临时目录。
_CFG_ROOT = Path(tempfile.mkdtemp(prefix="sws_test_cfg_"))
os.environ.setdefault("SWSSTUDIO_CONFIG_DIR", str(_CFG_ROOT))
os.environ.setdefault("SWSSTUDIO_CACHE_DIR", str(_CFG_ROOT / "cache"))

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

#: demo 数据目录（小样本，测试默认用它）
DEMO_DIR = PROJECT_ROOT / "swsstudio" / "data"

#: 本机真实 MFAST 根（没有就跳过依赖它的测试）
REAL_MFAST_ROOT = "/mnt/wdblue3t/mfast_in"
REAL_CUT_ROOT = "/mnt/wdblue3t/cut_m95"


def has_real_data() -> bool:
    return Path(REAL_MFAST_ROOT).is_dir() and Path(REAL_CUT_ROOT).is_dir()


@pytest.fixture()
def app_client(tmp_path):
    """基于 demo 数据的 TestClient（每个测试独立 db / cache）。"""
    from fastapi.testclient import TestClient

    from swsstudio.config import AppConfig
    from swsstudio.web.app import create_app
    from swsstudio.web.services import reset_services

    cfg = AppConfig(
        db_path=str(tmp_path / "review.sqlite"),
        cache_dir=str(tmp_path / "cache"),
        data_roots=[str(DEMO_DIR)],
        mfast_root=str(tmp_path / "no_mfast"),
    )
    cfg.ensure_dirs()
    app = create_app(cfg, dataset="demo")
    with TestClient(app) as client:
        yield client
    reset_services()


def wait_job(client, jid: str, timeout: float = 60.0) -> dict:
    """轮询直到任务结束；失败/超时都给出**能看懂**的报告（别让最后快照冒充断言）。"""
    import time

    deadline = time.time() + timeout
    job: dict = {}
    while time.time() < deadline:
        job = client.get(f"/api/jobs/{jid}").json()["job"]
        if job["state"] in ("done", "failed", "cancelled"):
            break
        time.sleep(0.05)
    else:
        raise AssertionError(f"任务超时（{timeout}s）仍未结束：{job}")
    if job["state"] == "failed":
        raise AssertionError(f"任务失败：{job.get('error') or job.get('message')}")
    return job
