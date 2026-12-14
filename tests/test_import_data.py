"""导入数据（数据目录配置）的接口测试。

覆盖：
- 预检走后台 job，报告能数出三分量组 / 缺分量 / 表行列
- 目录不存在、不是数据目录 ⇒ 不许保存
- 保存只写 config.json，不改数据目录；坏路径 400 且配置不变
- 服务端目录浏览只给目录
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest


def _wait_job(client, job_id: str, timeout_s: float = 120.0):
    import time
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        d = client.get(f"/api/jobs/{job_id}").json()
        if d["job"]["state"] not in ("queued", "running"):
            return d
        time.sleep(0.2)
    raise AssertionError(f"job {job_id} 超时")


@pytest.fixture()
def cfg_client(tmp_path):
    """独立 app：配置落在 tmp_path，避免改到用户真实 config.json。"""
    from fastapi.testclient import TestClient

    from swsstudio.config import AppConfig
    from swsstudio.web.app import create_app
    from swsstudio.web.services import reset_services

    cfg = AppConfig.load()
    cfg.db_path = str(tmp_path / "review.sqlite")
    cfg.cache_dir = str(tmp_path / "cache")
    cfg.ensure_dirs()
    cfg.set_path(tmp_path / "config.json")
    app = create_app(cfg, dataset="demo")
    try:
        with TestClient(app) as c:
            yield c
    finally:
        reset_services()


def _preflight(client, body: dict) -> dict:
    r = client.post("/api/config/data/preflight", json=body)
    assert r.status_code == 200, r.text
    d = _wait_job(client, r.json()["job"]["id"])
    assert d["job"]["state"] == "done", d
    return d["result"]


def test_get_data_config(cfg_client):
    d = cfg_client.get("/api/config/data").json()
    for k in ("data_roots", "mfast_root", "mfast_table_tsv", "config_path", "current"):
        assert k in d, d
    assert isinstance(d["data_roots"], list)


def test_preflight_counts_demo_triplets(cfg_client):
    """demo_data 里 18 条合成记录，预检必须数出 18 组三分量。"""
    from swsstudio.config import DEMO_DATA_DIR

    rep = _preflight(cfg_client, {"data_roots": [str(DEMO_DATA_DIR)], "mfast_root": ""})
    sac = [c for c in rep["checks"] if c["kind"] == "sac"][0]
    assert sac["n_records"] == 18, sac
    assert sac["n_partial"] == 0, sac
    assert sac["n_stations"] >= 4, sac
    assert rep["can_save"] is True


def test_preflight_missing_dir_blocks_save(cfg_client):
    rep = _preflight(cfg_client, {"data_roots": ["/no/such/dir/at/all"], "mfast_root": ""})
    assert rep["verdict"] == "error"
    assert rep["can_save"] is False
    sac = [c for c in rep["checks"] if c["kind"] == "sac"][0]
    assert "不存在" in sac["message"]


def test_preflight_dir_without_sac_is_error(cfg_client, tmp_path):
    empty = tmp_path / "empty_root"
    empty.mkdir()
    rep = _preflight(cfg_client, {"data_roots": [str(empty)], "mfast_root": ""})
    assert rep["can_save"] is False
    assert rep["verdict"] == "error"


def test_preflight_reports_partial_groups(cfg_client, tmp_path):
    """缺 .z 的组要被数进 n_partial（扫描器会静默丢掉它们，界面上得能看见）。"""
    from swsstudio.core.sacio import read_sac
    from swsstudio.config import DEMO_DATA_DIR

    root = tmp_path / "root"
    root.mkdir()
    src = next(Path(DEMO_DATA_DIR).glob("*.e"))
    base = src.name[:-2]
    for comp in ("e", "n"):
        (root / f"{base}.{comp}").write_bytes((Path(DEMO_DATA_DIR) / f"{base}.{comp}").read_bytes())
    rep = _preflight(cfg_client, {"data_roots": [str(root)], "mfast_root": ""})
    sac = [c for c in rep["checks"] if c["kind"] == "sac"][0]
    assert sac["n_records"] == 0
    assert sac["n_partial"] == 1
    assert rep["can_save"] is False


def test_save_rejects_bad_path_without_touching_config(cfg_client):
    before = cfg_client.get("/api/config/data").json()
    r = cfg_client.post("/api/config/data",
                        json={"data_roots": ["/no/such/dir"], "mfast_root": "",
                              "mfast_table_tsv": "", "rescan": False})
    assert r.status_code == 400
    assert "预检未通过" in json.dumps(r.json(), ensure_ascii=False)
    after = cfg_client.get("/api/config/data").json()
    assert before["data_roots"] == after["data_roots"]


def test_save_writes_config_and_keeps_data_readonly(cfg_client, tmp_path):
    """保存只写 config.json；数据目录里的文件一个都不能变。"""
    from swsstudio.config import DEMO_DATA_DIR

    demo = Path(DEMO_DATA_DIR)
    before = {p.name: p.stat().st_mtime_ns for p in demo.glob("*.*")}
    r = cfg_client.post("/api/config/data",
                        json={"data_roots": [str(demo)], "mfast_root": "",
                              "mfast_table_tsv": "", "rescan": False})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["job"] is None                     # rescan=False
    saved = Path(body["savedTo"])
    assert saved.is_file()
    data = json.loads(saved.read_text())
    assert data["data_roots"] == [str(demo)]
    after = {p.name: p.stat().st_mtime_ns for p in demo.glob("*.*")}
    assert before == after, "数据目录被改动了"


def test_fs_dirs_lists_only_directories(cfg_client, tmp_path):
    (tmp_path / "d1").mkdir()
    (tmp_path / "d2").mkdir()
    (tmp_path / "afile.txt").write_text("x")
    d = cfg_client.get(f"/api/fs/dirs?path={tmp_path}").json()
    names = [e["name"] for e in d["dirs"]]
    assert "d1" in names and "d2" in names
    assert "afile.txt" not in names
    assert d["parent"] == str(tmp_path.parent)


def test_fs_dirs_rejects_missing(cfg_client):
    r = cfg_client.get("/api/fs/dirs?path=/no/such/dir")
    assert r.status_code == 404


def test_save_preserves_untouched_aux_tables(cfg_client):
    """导入面板不编辑 mfast_all_tsv / mfast_nograde_tsv ⇒ 保存后必须原样保留。

    回归：这两个字段原来是 str 默认 ""，前端不传就把用户的全评级表/无评级表路径清空了。
    """
    from swsstudio.config import DEMO_DATA_DIR

    cfg = cfg_client.app.state.sws.svc.cfg
    cfg.mfast_all_tsv = "/tmp/all_grades.tsv"
    cfg.mfast_nograde_tsv = "/tmp/nograde.tsv"
    r = cfg_client.post("/api/config/data",
                        json={"data_roots": [str(DEMO_DATA_DIR)], "mfast_root": "",
                              "mfast_table_tsv": "", "rescan": False})
    assert r.status_code == 200, r.text
    assert cfg.mfast_all_tsv == "/tmp/all_grades.tsv"
    assert cfg.mfast_nograde_tsv == "/tmp/nograde.tsv"
    # 显式传值时才覆盖
    r2 = cfg_client.post("/api/config/data",
                         json={"data_roots": [str(DEMO_DATA_DIR)], "mfast_root": "",
                               "mfast_table_tsv": "", "mfast_all_tsv": "/tmp/other.tsv",
                               "rescan": False})
    assert r2.status_code == 200
    assert cfg.mfast_all_tsv == "/tmp/other.tsv"
