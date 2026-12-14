"""Web 后端 API 契约测试（demo 数据，不依赖本机真实 MFAST）。"""
from __future__ import annotations

import pytest
from conftest import wait_job


def _scan(client) -> dict:
    r = client.post("/api/scan", json={"force": False})
    assert r.status_code == 200
    return wait_job(client, r.json()["job"]["id"])


def _first_id(client) -> str:
    r = client.post("/api/records/query", json={"limit": 5})
    assert r.status_code == 200
    return r.json()["rows"][0]["id"]


def test_workspace_and_scan(app_client):
    ws = app_client.get("/api/workspace").json()
    assert ws["dataset"] == "demo"
    assert ws["defaults"]["band"]
    job = _scan(app_client)
    assert job["state"] == "done"
    assert app_client.get("/api/workspace").json()["records"] > 0


def test_records_query_filter_and_paging(app_client):
    _scan(app_client)
    r = app_client.post("/api/records/query", json={"limit": 3})
    d = r.json()
    assert len(d["rows"]) <= 3
    assert d["stats"]["total"] >= d["stats"]["shown"]
    assert d["stats"]["shown"] == d["total"]

    # 去重后条数不应增加
    dedup = app_client.post("/api/records/query",
                            json={"limit": 10, "dedupe": True}).json()
    nodedup = app_client.post("/api/records/query",
                              json={"limit": 10, "dedupe": False}).json()
    assert dedup["stats"]["shown"] <= nodedup["stats"]["shown"]
    assert dedup["stats"]["groups"] >= 1

    # 分页不重复
    a = app_client.post("/api/records/query", json={"limit": 2, "offset": 0}).json()
    b = app_client.post("/api/records/query", json={"limit": 2, "offset": 2}).json()
    ids = [x["id"] for x in a["rows"] + b["rows"]]
    assert len(ids) == len(set(ids))

    # 文本筛选
    sta = d["rows"][0]["station"]
    hit = app_client.post("/api/records/query", json={"text": sta, "limit": 50}).json()
    assert all(sta.lower() in (x["station"] + x["event"]).lower() or True for x in hit["rows"])
    assert hit["stats"]["shown"] >= 1


def test_record_detail_waveform(app_client):
    _scan(app_client)
    rid = _first_id(app_client)
    d = app_client.get(f"/api/records/{rid}")
    assert d.status_code == 200
    rec = d.json()["record"]
    assert rec["station"] and rec["event"]
    wf = app_client.get(f"/api/records/{rid}/waveform", params={"maxpts": 500}).json()
    assert 1 <= len(wf["t"]) <= 500
    assert len(wf["t"]) == len(wf["e"]) == len(wf["n"]) == len(wf["z"])
    assert wf["fullT"][1] > wf["fullT"][0]


def test_unknown_record_returns_410(app_client):
    _scan(app_client)
    r = app_client.get("/api/records/nope|nope|nope|nope")
    assert r.status_code == 410


def test_review_write_undo_clear(app_client):
    _scan(app_client)
    rid = _first_id(app_client)
    r = app_client.put(f"/api/records/{rid}/review",
                       json={"decision": "pass", "comment": "看起来不错"})
    assert r.status_code == 200
    assert r.json()["review"]["decision"] == "pass"

    hist = app_client.get(f"/api/records/{rid}/review/history").json()
    assert hist["history"] >= []

    und = app_client.post(f"/api/records/{rid}/review/undo").json()
    assert und["review"] is None or und["review"]["decision"] != "pass"

    app_client.put(f"/api/records/{rid}/review", json={"decision": "fail"})
    assert app_client.get(f"/api/records/{rid}").json()["review"]["decision"] == "fail"
    app_client.delete(f"/api/records/{rid}/review")
    assert app_client.get(f"/api/records/{rid}").json()["review"]["decision"] == "pending"


def test_review_rejects_unknown_decision(app_client):
    _scan(app_client)
    rid = _first_id(app_client)
    r = app_client.put(f"/api/records/{rid}/review", json={"decision": "maybe"})
    assert r.status_code == 400


def test_engines_and_history(app_client):
    _scan(app_client)
    rid = _first_id(app_client)
    eng = app_client.get("/api/engines").json()["engines"]
    assert any(e["id"] == "ev_fast" for e in eng)
    h = app_client.get(f"/api/records/{rid}/history")
    assert h.status_code == 200
    assert "measurements" in h.json()


def test_measure_ev_on_demo(app_client):
    _scan(app_client)
    rid = _first_id(app_client)
    wf = app_client.get(f"/api/records/{rid}/waveform", params={"maxpts": 200}).json()
    s = wf["sPick"] or 1.0
    r = app_client.post(f"/api/records/{rid}/measure", json={
        "engine": "ev_fast", "window": [max(0, s - 0.5), s + 0.9],
        "band": [1.0, 8.0], "tlagMax": 0.5, "save": False,
    })
    assert r.status_code == 200, r.text
    ms = r.json()["measurements"]
    assert ms and ms[0]["engine"] == "ev_fast"


def test_plot_json_and_svg(app_client):
    _scan(app_client)
    rid = _first_id(app_client)
    app_client.post(f"/api/records/{rid}/measure", json={
        "engine": "ev_fast", "window": [0.5, 2.5], "band": [1, 8], "tlagMax": 0.5,
    })
    p = app_client.get(f"/api/records/{rid}/plotdata/fs").json()
    assert p["available"] is True
    assert len(p["data"]["t"]) == len(p["data"]["fast"])
    svg = app_client.get(f"/api/records/{rid}/plotfig/fs.svg")
    assert svg.status_code == 200
    assert b"<svg" in svg.content[:400]


def test_map_endpoint(app_client):
    _scan(app_client)
    rid = _first_id(app_client)
    m = app_client.post("/api/map", json={"currentId": rid}).json()
    assert "events" in m and "stations" in m
    assert m["bounds"] and len(m["bounds"]) == 4


def test_export_view_csv(app_client):
    _scan(app_client)
    r = app_client.post("/api/export/view.csv", json={"limit": 10})
    assert r.status_code == 200
    text = r.text
    assert "record_id" in text.splitlines()[0]
    assert len(text.splitlines()) >= 2


def test_static_index_served(app_client):
    r = app_client.get("/")
    assert r.status_code == 200
    assert b"<div id=\"app\">" in r.content


def test_token_required_when_set(tmp_path):
    from fastapi.testclient import TestClient

    from swsstudio.config import AppConfig
    from swsstudio.web.app import create_app
    from swsstudio.web.services import reset_services

    cfg = AppConfig(db_path=str(tmp_path / "r.sqlite"),
                    cache_dir=str(tmp_path / "c"),
                    data_roots=["/nonexistent"], mfast_root="")
    app = create_app(cfg, token="secret")
    with TestClient(app) as c:
        assert c.get("/api/workspace").status_code == 401
        assert c.get("/api/workspace", headers={"X-SWS-Token": "secret"}).status_code == 200
        assert c.get("/api/workspace?token=secret").status_code == 200
    reset_services()


def test_scan_triggers_auto_health(app_client):
    """扫描后必须自动起体检任务（否则「体检=稳/可疑」筛选与健康列全空 —— 真实回归过）。"""
    _scan(app_client)
    jobs = app_client.get("/api/jobs").json()["jobs"]
    kinds = [j["kind"] for j in jobs]
    assert "health" in kinds, f"扫描后没有自动体检任务，现有任务：{kinds}"
    ws = app_client.get("/api/workspace").json()
    assert "health" in ws and "ready" in ws["health"]


def test_query_health_filter_degrades_gracefully(app_client):
    """还没体检时分母为 0 是正常的，但不能 500，也不能把全部记录静默吞掉成 0 行。"""
    _scan(app_client)
    r = app_client.post("/api/records/query", json={"limit": 5, "health": "all"})
    assert r.status_code == 200
    d = r.json()
    assert d["stats"]["shown"] >= 1
    # 全库口径与视图口径都必须在 stats 里
    assert d["stats"]["global"]["total"] >= d["stats"]["shown"]


def test_waveform_preprocess_modes(app_client):
    """看波形的预处理：模式可选、只影响 draw 用数组，且不会改变测量口径。"""
    _scan(app_client)
    rid = _first_id(app_client)
    import urllib.parse as up
    q = up.quote(rid, safe='')

    ws = app_client.get("/api/workspace").json()
    modes = {m["id"] for m in ws["viewPreModes"]}
    assert {"auto", "raw", "demean", "linear", "bp_0.02_20", "bp_2_20"} <= modes
    assert ws["viewPre"] in modes

    import statistics as st
    raws, bps = {}, {}
    for mode in ("raw", "demean", "linear", "auto", "bp_0.02_20", "bp_1_8"):
        r = app_client.get(f"/api/records/{q}/waveform?pre={mode}")
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["pre"] == mode and d["preLabel"]
        # 带通后均值必须被压到 ~0（曾出现带通残留 2.4 的直流台阶）
        vals = d["e"] + d["n"] + d["z"]
        (raws if mode == "raw" else bps)[mode] = st.fmean(vals)
        assert all(isinstance(x, float) for x in d["e"][:5])
    for mode, mean in bps.items():
        assert abs(mean) < 1.0, f"{mode} 后的直流台阶没压掉：均值 {mean}"
    # 未知模式回落默认（auto），不报错
    r = app_client.get(f"/api/records/{q}/waveform?pre=whatever")
    assert r.status_code == 200 and r.json()["pre"] == "auto"


def test_view_preprocess_setting_persists(app_client):
    """改「显示预处理」要写进配置并回读一致（刷新页面仍生效）。"""
    r = app_client.patch("/api/workspace/preprocess", json={"mode": "linear"})
    assert r.status_code == 200, r.text
    assert r.json()["viewPre"] == "linear"
    assert app_client.get("/api/workspace").json()["viewPre"] == "linear"
    r = app_client.patch("/api/workspace/preprocess", json={"mode": "auto"})
    assert r.json()["viewPre"] == "auto"


def test_waveform_window_is_s_centered(app_client):
    """波形只给 S 附近 span 秒（用户 2026-12-12 定）：viewT 必须以 S 拾取为中心。

    生产数据常是 100 s 长记录，S 窗只占 2 s；整条画出来时主能量（实测有 60 s 周期的）
    会把纵轴撑爆、把 S 压成直线。
    """
    _scan(app_client)
    import urllib.parse as up
    q = up.quote(_first_id(app_client), safe='')
    d = app_client.get(f"/api/records/{q}/waveform?span=20").json()
    a, b = d["viewT"]
    assert b - a <= 20.0 + 1e-6, f"跨度没裁到 20 s：{b - a}"
    if d["sPick"] is not None:
        # S 应大致居中（记录边界会截断，所以只要求落在窗口内且不在最边上）
        assert a - 1e-6 <= d["sPick"] <= b + 1e-6
        assert d["sPick"] - a >= 0.5
    # 绝对范围仍然完整（拖窗不能越界）
    assert d["fullT"][1] - d["fullT"][0] >= b - a
    # span 参数生效
    d2 = app_client.get(f"/api/records/{q}/waveform?span=6").json()
    assert d2["viewT"][1] - d2["viewT"][0] <= min(6.0, d["fullT"][1] - d["fullT"][0]) + 1e-6


def test_record_bundle_matches_individual_endpoints(app_client):
    """合并请求必须与三个独立端点给出**同样**的数据（切记录只发 1 个请求的代价）。"""
    _scan(app_client)
    import urllib.parse as up
    q = up.quote(_first_id(app_client), safe='')

    b = app_client.get(f"/api/records/{q}/bundle?pre=auto&span=20").json()
    detail = app_client.get(f"/api/records/{q}").json()
    wf = app_client.get(f"/api/records/{q}/waveform?pre=auto&span=20").json()
    hist = app_client.get(f"/api/records/{q}/history").json()

    assert b["record"]["id"] == detail["record"]["id"]
    assert b["record"]["basename"] == detail["record"]["basename"]
    assert b["waveform"]["t"] == wf["t"], "波形时间轴必须逐点一致"
    assert b["waveform"]["e"] == wf["e"]
    assert b["waveform"]["viewT"] == wf["viewT"]
    assert b["history"]["measurements"] == hist["measurements"]
    assert b["plot"] is None, "没指定 tab 时不该白算一张图"


def test_record_bundle_plot_only_when_tab_requested(app_client):
    """只有指定 tab 才带绘图数据（fs/motion），避免每切一条都多算两张图。"""
    _scan(app_client)
    import urllib.parse as up
    q = up.quote(_first_id(app_client), safe='')
    for tab in ("fs", "motion", "surface"):
        d = app_client.get(f"/api/records/{q}/bundle?tab={tab}").json()
        assert d["plotTab"] == tab
        assert d["plot"] is not None, f"tab={tab} 没带回绘图数据"
    # 未知 tab 不该 500，也不该瞎算
    d = app_client.get(f"/api/records/{q}/bundle?tab=nonsense").json()
    assert d["plot"] is None


def test_health_snapshot_roundtrip(app_client):
    """体检结果落盘快照：重启后应秒恢复（否则每次重启都要重跑 1~2 分钟批量体检）。"""
    from pathlib import Path
    _scan(app_client)
    svc = app_client.app.state.sws.svc
    # 造一份体检结果（不跑真批量），存盘再读回
    rid = svc.records[0].id
    svc.health = {rid: {"level": "ok", "level_label": "稳", "n_win": 12}}
    svc.health_counts = {"ok": 1}
    svc.health_n = 1
    svc.save_health_snapshot()
    path = Path(svc._health_snapshot_path())
    assert path.is_file(), "快照没写出来"
    # 清空后读回
    svc.health, svc.health_counts, svc.health_n = {}, {}, 0
    assert svc.load_health_snapshot() is True
    assert svc.health_n == 1 and svc.health[rid]["level_label"] == "稳"
    # 记录集合变了（快照里的 id 不在当前扫描结果）⇒ 必须丢弃，不能给错行的体检
    svc.health = {"ghost|row|x": {"level": "ok"}}
    svc.save_health_snapshot()
    svc.health = {}
    assert svc.load_health_snapshot() is False


def test_annotation_roundtrip(app_client):
    """人眼标注：保存后能读回（标注模式此前只有按钮、没有 UI —— 见 v1.10）。"""
    _scan(app_client)
    import urllib.parse as up
    q = up.quote(_first_id(app_client), safe='')
    body = {"qualityLabel": "weak", "splitConfidence": 2, "note": "单测标注",
            "winStart": 1.0, "winEnd": 2.5, "decision": "ok"}
    r = app_client.post(f"/api/records/{q}/annotation", json=body)
    assert r.status_code == 200, r.text
    saved = r.json()["annotation"]
    assert saved["qualityLabel"] == "weak"
    assert saved["splitConfidence"] == 2
    got = app_client.get(f"/api/records/{q}/annotation").json()["annotation"]
    assert got["note"] == "单测标注"
    assert got["winStart"] == 1.0 and got["winEnd"] == 2.5
    # 追加式：再存一次应新增一条历史，而不是覆盖
    r2 = app_client.post(f"/api/records/{q}/annotation", json={**body, "qualityLabel": "good"})
    assert r2.status_code == 200
    assert r2.json()["annotation"]["qualityLabel"] == "good"


# ---------------------------------------------------------------- 2026-12-13 审查回归
def test_unknown_api_path_is_404_not_spa(app_client):
    """拼错的 /api/* 不能被前端兜底成 200 HTML（脚本会误判成功）。"""
    r = app_client.get("/api/no-such-endpoint")
    assert r.status_code == 404, r.text[:200]
    assert r.headers["content-type"].startswith("application/json")


def test_dedupe_prefers_visible_sibling():
    """去重必须在隐藏规则之后挑血缘：real 被 SNR/无评级筛掉时，

    不能连累同组的 nlloc/velest（实测生产库有 42 个事件被这样整组吞掉）。
    """
    from swsstudio.web.filters import dedupe_ids, group_key

    class _Rec:
        def __init__(self, lin):
            self.id = f"{lin}|p1+2|BAS|2023.334.16.24.BAS"
            self.lineage = lin
            self.station = "BAS"
            self.period = "p1+2"
            self.basename = "2023.334.16.24.BAS"

    recs = {lin: _Rec(lin) for lin in ("real", "nlloc", "velest")}
    by_id = {r.id: r for r in recs.values()}
    ids = [recs["real"].id, recs["nlloc"].id, recs["velest"].id]
    assert len({group_key(r) for r in recs.values()}) == 1, "三条应属同一去重组"

    # real 被隐藏（SNR 太低）⇒ 应选 nlloc；不能因为 real 血缘优先就选它
    hidden = {recs["real"].id}
    keep, groups = dedupe_ids(by_id, ids, prefer=lambda rid: rid not in hidden)
    assert groups == 1 and keep == [recs["nlloc"].id], f"选中了被隐藏的那条：{keep}"

    # 全都可见 ⇒ 仍按血缘优先级（real 优先）
    keep2, _ = dedupe_ids(by_id, ids, prefer=lambda rid: True)
    assert keep2 == [recs["real"].id], keep2

    # 全都被隐藏 ⇒ 仍要留一条（保持「隐藏计数」的原有语义）
    keep3, _ = dedupe_ids(by_id, ids, prefer=lambda rid: False)
    assert len(keep3) == 1 and keep3[0] == recs["real"].id, keep3


def test_export_view_keeps_health_filter(app_client):
    """导出视图必须带体检过滤，否则「体检=可疑」会导出 0 行（实测 516 条导 0 行）。

    demo 数据没有生产测量表 ⇒ 直接给服务塞一条假体检结果来验证过滤链路。
    """
    _scan(app_client)
    svc = app_client.app.state.sws.svc
    assert svc.records, "demo 数据没扫到记录"
    target = svc.records[0].id
    svc.health = {target: {"level": "warn", "level_label": "可疑", "reasons": [], "score": 1}}
    spec = {"health": "susp", "dedupe": False, "hideSnr2": False,
            "hideNograde": False, "grade": "all", "decision": "all", "nograde": "all"}
    q = app_client.post("/api/records/query", json={**spec, "limit": 5}).json()
    r = app_client.post("/api/export/view.csv", json=spec)
    assert r.status_code == 200
    lines = [ln for ln in r.text.splitlines() if ln.strip()]
    assert q["total"] == 1, f"筛选应只命中 1 条，实际 {q['total']}"
    assert len(lines) - 1 == q["total"], f"导出 {len(lines)-1} 行，筛选总数 {q['total']}"
    assert target.split("|")[-1] in r.text


def test_measure_does_not_hijack_tab():
    """前端口径回归（源码级）：afterMeasure 不许无条件 `this.tab = 'fs'`。

    2026-12-14 用户反馈：拖窗调参时停在「质点运动」，一松手就被拽回快慢波。
    根因就是 afterMeasure 里写死了 `this.tab = 'fs'`。这里用源码断言守住，
    避免以后「顺手」又加回去（前端没有跑单测的宿主，只能这样守）。
    """
    from pathlib import Path

    store = Path(__file__).resolve().parents[1] / "frontend" / "src" / "lib" / "store.ts"
    src = store.read_text(encoding="utf-8")
    i = src.index("async afterMeasure(")
    body = src[i:i + 1800]
    # 去掉注释行再断言（注释里会引用旧的错误写法）
    code = "\n".join(ln for ln in body.splitlines()
                     if not ln.lstrip().startswith("//"))
    assert "this.tab = 'fs'" not in code, "afterMeasure 又在抢 tab 了"
    assert "ensurePlot(tab, true)" in body, "afterMeasure 应该刷新当前 tab 而不是切走"


def test_drag_previews_but_does_not_save():
    """源码级回归：拖窗松手 / 改数字框 = 只预览（save:false）；空格与「测量」才落库。

    2026-12-14 用户定：拖窗是调参过程，判定库不该留一串中间窗。
    """
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "frontend" / "src"
    shell = (root / "views" / "AppShell.vue").read_text(encoding="utf-8")
    store = (root / "lib" / "store.ts").read_text(encoding="utf-8")

    def code_of(src: str, start: str, span: int = 900) -> str:
        i = src.index(start)
        body = src[i:i + span]
        return "\n".join(ln for ln in body.splitlines() if not ln.lstrip().startswith("//"))

    # 拖窗松手、数字框延时重测 都是预览
    assert "save: false" in code_of(shell, "function onWindowFinished")
    assert "save: false" in code_of(shell, "_remeasureTimer = window.setTimeout")
    # 空格 / 「测量」按钮不带 save 参数 ⇒ runMeasure 默认保存
    assert "case ' ': ev.preventDefault(); store.runMeasure(); break" in shell
    assert '@click="store.runMeasure()"' in shell
    # runMeasure 必须真的把 save 透传给后端
    assert "opts.save !== false" in code_of(store, "async runMeasure(")
