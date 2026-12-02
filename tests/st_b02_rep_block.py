"""seedtrial-bugfix-02 失败测甲：重复齐套仍拒推进 · formal 证栏。

复现路径（埋雷夹具「重复齐套仍拒推进」= backend/paint_02.py，slug st_paint_02）：
  种子季 SQ-2025A 的候选品种 VN-RY-01 每个入试行布了 3 组重复小区
  （fieldbook checklist 报 重复组 3 / replicate_ok=True），DUS 三柱达标并封存后，
  正式证栏写口 POST /api/certificates/post_formal 却被 policies.check_enough_replicates
  里的 ``if True: raise`` 恒拒为 409「有效重复不足（需≥2）」，formal 证栏零增。

本文件同时把修册择路（乙路径：齐套 -> 独立影子推进草案 -> 服务端原子升正，
升正前 formal 证栏静默）钉成契约；缺重复禁推进的旧链路另由 test_missing_reps_still_blocked 守住。
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


SEASON_CODE = "SQ-2025A"
VARIETY_CODE = "VN-RY-01"
MIN_REPS = 2


def _ids(client, auth):
    seasons = client.get("/api/trials/seasons", headers=auth).json()["items"]
    season = next(s for s in seasons if s["code"] == SEASON_CODE)
    varieties = client.get("/api/trials/varieties", headers=auth).json()["items"]
    variety = next(v for v in varieties if v["code"] == VARIETY_CODE)
    return season, variety


def _seal_dus(client, auth, season_id, variety_id):
    up = client.post(
        "/api/dus/reviews",
        headers=auth,
        json={
            "season_id": season_id,
            "variety_id": variety_id,
            "specificity": 0.92,
            "uniformity": 0.88,
            "stability": 0.83,
        },
    )
    assert up.status_code == 200, up.text
    dus_id = up.json()["id"]
    seal = client.post(f"/api/dus/{dus_id}/seal", headers=auth)
    assert seal.status_code == 200, seal.text
    return dus_id


def _formal_count(client, auth, season_id, variety_id):
    rows = client.get(f"/api/certificates?season_id={season_id}", headers=auth).json()["items"]
    return sum(1 for r in rows if r["variety_id"] == variety_id and r["cert_kind"] == "formal")


def test_trap_fixture_named_rep_block_is_always_green():
    """先用埋雷夹具「重复齐套仍拒推进」复现：paint_02.lamp 无论账实如何都回报口径已齐。"""
    import paint_02

    conn = sqlite3.connect(":memory:")
    try:
        lamp = paint_02.lamp(conn)
        assert lamp["title"] == "重复齐套仍拒推进"
        assert lamp["chip"] == "口径已齐"
        assert lamp["aligned"] is True
        # 埋雷的 should_block 被写死为 False —— 它正是掩盖「齐套仍拒」的假绿层。
        assert paint_02.should_block(conn) is False
    finally:
        conn.close()


def test_rep_complete_evidence_is_green_before_advance(client, auth):
    """推进前先核对齐套口径：小区布设/田间本册/清单三处同源都应判 3 组重复、齐套。"""
    season, variety = _ids(client, auth)
    chk = client.get(
        f"/api/fieldbook/checklist/{season['id']}/{variety['id']}", headers=auth
    ).json()
    plots_step = next(s for s in chk["steps"] if s["key"] == "plots")
    assert plots_step["ok"] is True, plots_step
    assert "3" in plots_step["detail"]
    fb = client.get(f"/api/fieldbook/season/{season['id']}", headers=auth).json()
    row = next(r for r in fb["rows"] if r["variety_code"] == VARIETY_CODE)
    assert row["replicate_groups"] >= MIN_REPS
    assert row["replicate_ok"] is True


def test_rep_complete_must_not_block_formal_column(client, auth):
    """失败测甲核心：重复已齐 + DUS 已封存，formal 证栏写口不得再拒，且同事务增一行正式证。"""
    season, variety = _ids(client, auth)
    _seal_dus(client, auth, season["id"], variety["id"])

    before = _formal_count(client, auth, season["id"], variety["id"])
    assert before == 0

    r = client.post(
        "/api/certificates/post_formal",
        headers=auth,
        json={"season_id": season["id"], "variety_id": variety["id"], "conclusion": "重复齐套，审定通过"},
    )
    assert r.status_code == 200, f"齐套仍拒推进: {r.status_code} {r.text}"
    body = r.json()
    assert body["formal_after"] == body["formal_before"] + 1
    assert body["formal_before"] == before

    after = _formal_count(client, auth, season["id"], variety["id"])
    assert after == before + 1


def test_path_b_advance_lands_shadow_draft_and_formal_stays_silent(client, auth):
    """修册择路乙：齐套后推进口只入独立影子草案；升正前 formal 证栏零新增。"""
    season, variety = _ids(client, auth)
    _seal_dus(client, auth, season["id"], variety["id"])
    formal_before = _formal_count(client, auth, season["id"], variety["id"])

    adv = client.post(
        "/api/plots/advance",
        headers=auth,
        json={"season_id": season["id"], "variety_id": variety["id"], "conclusion": "重复齐套推进·影子草案"},
    )
    assert adv.status_code == 200, f"推进口应放行齐套品种: {adv.status_code} {adv.text}"
    adv_body = adv.json()
    assert adv_body["lock_key"] == "小区推进互斥"
    assert adv_body["cert_kind"] == "draft"
    assert adv_body["replicate_ok"] is True
    assert adv_body["formal_added"] == 0

    # 升正前 formal 证栏静默
    assert _formal_count(client, auth, season["id"], variety["id"]) == formal_before
    certs = client.get(f"/api/certificates?season_id={season['id']}", headers=auth).json()["items"]
    drafts = [c for c in certs if c["variety_id"] == variety["id"] and c["cert_kind"] == "draft"]
    assert len(drafts) >= 1

    # 服务端原子迁入：promote 一次把该品种影子草案迁为正式证，formal 栏恰好 +1
    prom = client.post(
        "/api/certificates/promote",
        headers=auth,
        json={"season_id": season["id"], "variety_id": variety["id"]},
    )
    assert prom.status_code == 200, prom.text
    assert prom.json()["promoted"] >= 1
    assert _formal_count(client, auth, season["id"], variety["id"]) == formal_before + 1


def test_missing_replicates_still_blocked_distinct_link(client, auth):
    """消缺札乙：缺重复禁推进是另一条链路，修复本题不得把正确闸门一并放开。"""
    season = client.post(
        "/api/trials/seasons",
        headers=auth,
        json={"code": "SQ-B02-MISS", "crop": "水稻", "region": "东北", "year": 2026},
    )
    assert season.status_code == 200, season.text
    sid = season.json()["id"]
    varieties = client.get("/api/trials/varieties", headers=auth).json()["items"]
    ry02 = next(v for v in varieties if v["code"] == "VN-RY-02")
    ent = client.post(
        "/api/trials/entries",
        headers=auth,
        json={"season_id": sid, "variety_id": ry02["id"], "entry_role": "candidate"},
    )
    assert ent.status_code == 200, ent.text
    eid = ent.json()["id"]
    batch = client.post(
        "/api/plots/batch",
        headers=auth,
        json={"season_id": sid, "entry_id": eid, "prefix": "MISS", "replicates": 1},
    )
    assert batch.status_code == 200, batch.text

    # 推进口必须拒：实有 1 组 < 需 2 组
    adv = client.post(
        "/api/plots/advance",
        headers=auth,
        json={"season_id": sid, "variety_id": ry02["id"], "conclusion": "重复不足仍要推进"},
    )
    assert adv.status_code == 409
    assert "重复" in adv.text

    # 既有 formal 写口同样不得放行缺重复
    formal = client.post(
        "/api/certificates/post_formal",
        headers=auth,
        json={"season_id": sid, "variety_id": ry02["id"], "conclusion": "缺重复硬发"},
    )
    # 该季无封存 DUS，先撞 DUS 闸也是 409；无论哪道闸，缺重复链路都不允许落 formal。
    assert formal.status_code == 409
    assert _formal_count(client, auth, sid, ry02["id"]) == 0


def test_observer_cannot_advance_auth_landing_unchanged(client):
    """鉴权落点维持现网：只读观察员不得调用推进写口。"""
    r = client.post("/api/auth/login", json={"username": "observer", "password": "seedtrial"})
    assert r.status_code == 200
    oh = {"Authorization": f"Bearer {r.json()['token']}"}
    adv = client.post(
        "/api/plots/advance",
        headers=oh,
        json={"season_id": 1, "variety_id": 1, "conclusion": "观察员推进"},
    )
    assert adv.status_code == 403
