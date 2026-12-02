"""seedtrial-bugfix-02 失败测乙：审定总览页把「重复齐套」仍映成阻塞假红（mirage）。

盯三处同源：
  1. 报表服务 /api/reports/season/{id}/rep_readiness 给出重复齐套的权威灯口径；
  2. 审定总览看板 /api/dashboard/season/{id} 的 rep_lamp 必须与报表同口径；
  3. 前端「审定总览页」overview_view.js 必须绑定真实 rep_lamp（而不是 paint_overlay
     硬编码的 window.ST_PAINT_02 / paint_chip「口径已齐」假绿，也不是写死的阻塞红）。

反例：新建只有 1 组重复的品种季，灯必须真红（advance_blocked=True），
证明灯是数据驱动——齐套→绿、缺重复→红，而不是任何一端写死颜色。
"""
from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRONTEND_VIEWS = ROOT / "frontend" / "js" / "views"


def _seeded_rice_ids(client, auth):
    seasons = client.get("/api/trials/seasons", headers=auth).json()["items"]
    season = next(s for s in seasons if s["code"] == "SQ-2025A")
    varieties = client.get("/api/trials/varieties", headers=auth).json()["items"]
    ry01 = next(v for v in varieties if v["code"] == "VN-RY-01")
    return season, ry01


def test_report_rep_readiness_green_when_reps_complete(client, auth):
    """齐套季的报表推进拒口径必须是放行（不阻塞），而不是假红。"""
    season, _ = _seeded_rice_ids(client, auth)
    r = client.get(f"/api/reports/season/{season['id']}/rep_readiness", headers=auth)
    assert r.status_code == 200, f"报表重复齐套口径缺失: {r.status_code} {r.text}"
    body = r.json()
    assert body["min_replicates"] == 2
    assert body["advance_blocked"] is False
    assert body["lamp"] == "green"
    by_code = {it["variety_code"]: it for it in body["items"]}
    assert by_code["VN-RY-01"]["replicate_groups"] >= 2
    assert by_code["VN-RY-01"]["replicate_ok"] is True
    assert by_code["VN-RY-02"]["replicate_ok"] is True


def test_overview_board_rep_lamp_matches_report(client, auth):
    """审定总览看板的 rep_lamp 必须与报表同口径：齐套映绿，不得映成阻塞假红。"""
    season, _ = _seeded_rice_ids(client, auth)
    board = client.get(f"/api/dashboard/season/{season['id']}", headers=auth)
    assert board.status_code == 200, board.text
    lamp = board.json()["rep_lamp"]
    assert lamp["lamp"] == "green"
    assert lamp["advance_blocked"] is False
    assert lamp["blocked_codes"] == []

    overview = client.get("/api/dashboard/overview", headers=auth)
    assert overview.status_code == 200
    ov_lamp = overview.json()["rep_lamp"]
    assert ov_lamp["lamp"] == "green"
    assert ov_lamp["advance_blocked"] is False


def test_overview_page_binds_real_rep_lamp_not_paint_chip():
    """盯审定总览页源码：必须渲染真实 rep_lamp，且不再把 paint_chip 恒绿涂装当灯。"""
    overview_js = (FRONTEND_VIEWS / "overview_view.js").read_text(encoding="utf-8")
    assert "重复推进灯" in overview_js
    assert "rep_lamp" in overview_js
    assert "seasonBoard.rep_lamp" in overview_js
    # 埋雷涂装卡不得再作为总览灯绑定
    assert "paint_chip" not in overview_js
    assert "paint_title" not in overview_js

    plot_js = (FRONTEND_VIEWS / "plot_view.js").read_text(encoding="utf-8")
    assert "plotReadiness" in plot_js
    assert "advancePlot" in plot_js
    assert "小区推进" in plot_js

    app_js = (ROOT / "frontend" / "js" / "app.js").read_text(encoding="utf-8")
    assert "async function loadPlotReadiness" in app_js
    assert "async function advancePlot" in app_js


def test_incomplete_reps_turns_lamp_red_in_both_services(client, auth):
    """反例联检：仅 1 组重复时，报表与总览都必须真红（旧链路：缺重复禁推进）。"""
    season = client.post(
        "/api/trials/seasons",
        headers=auth,
        json={"code": "SQ-B02-MIR", "crop": "水稻", "region": "华南", "year": 2026},
    ).json()
    sid = season["id"]
    varieties = client.get("/api/trials/varieties", headers=auth).json()["items"]
    ry02 = next(v for v in varieties if v["code"] == "VN-RY-02")
    ent = client.post(
        "/api/trials/entries",
        headers=auth,
        json={"season_id": sid, "variety_id": ry02["id"], "entry_role": "candidate"},
    ).json()
    client.post(
        "/api/plots/batch",
        headers=auth,
        json={"season_id": sid, "entry_id": ent["id"], "prefix": "MIR", "replicates": 1},
    )

    rep = client.get(f"/api/reports/season/{sid}/rep_readiness", headers=auth).json()
    assert rep["advance_blocked"] is True
    assert rep["lamp"] == "red"
    item = next(i for i in rep["items"] if i["variety_id"] == ry02["id"]) if False else \
        next(i for i in rep["items"] if i["variety_code"] == "VN-RY-02")
    assert item["replicate_groups"] == 1
    assert item["replicate_ok"] is False

    board = client.get(f"/api/dashboard/season/{sid}", headers=auth).json()
    assert board["rep_lamp"]["advance_blocked"] is True
    assert board["rep_lamp"]["lamp"] == "red"
    assert "VN-RY-02" in board["rep_lamp"]["blocked_codes"]


def test_paint_fixture_remains_a_trap_not_the_authority(client, auth):
    """埋雷夹具自身恒绿是被复现的病灶；真实总览灯由落库计数驱动，不读 paint_02。"""
    import inspect

    import dashboard_svc

    src = inspect.getsource(dashboard_svc)
    assert "paint_02" not in src, "总览服务不得再接线 paint_02 恒绿涂装"
    r = client.get("/api/dashboard/overview", headers=auth)
    body = r.json()
    assert "rep_lamp" in body
    assert body["rep_lamp"]["lamp"] in ("green", "red")
