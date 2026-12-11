"""pytest 共享设置（v1.0 Web 版：不再有 GUI 测试，纯 core + Web API）。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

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
