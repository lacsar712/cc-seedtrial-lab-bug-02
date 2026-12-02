"""试验季业务规则：入试门槛、小区重复、性状齐套与发证前置。"""
from __future__ import annotations

from fastapi import HTTPException

from models import TRAIT_CODES


MIN_REPLICATES = 2
MIN_CANDIDATE_ENTRIES = 1
MIN_PHENO_ROWS_FOR_SEAL = 5
MIN_TRAIT_KINDS_FOR_SEAL = 3


def assert_can_add_entry(season_status: str, existing_count: int, role: str) -> None:
    if season_status != "open":
        raise HTTPException(409, "试验季非开放态，禁止入试")
    if role not in ("candidate", "check", "border"):
        raise HTTPException(400, "入试角色非法")
    if existing_count > 80:
        raise HTTPException(409, "单季入试品种过多")


def assert_plot_layout(replicate_no: int, area_m2: float, plot_role: str) -> None:
    if replicate_no < 1 or replicate_no > 12:
        raise HTTPException(400, "重复号超出范围")
    if area_m2 <= 0 or area_m2 > 500:
        raise HTTPException(400, "小区面积不合理")
    if plot_role not in ("candidate", "check", "border"):
        raise HTTPException(400, "小区角色非法")


def assert_ready_for_dus_seal(pheno_count: int, trait_kinds: int, replicate_groups: int) -> None:
    if pheno_count < MIN_PHENO_ROWS_FOR_SEAL:
        raise HTTPException(409, "性状记载行数不足，禁止封存 DUS")
    if trait_kinds < MIN_TRAIT_KINDS_FOR_SEAL:
        raise HTTPException(409, "性状种类不足，禁止封存 DUS")
    if replicate_groups < MIN_REPLICATES:
        raise HTTPException(409, "有效重复不足，禁止封存 DUS")


def missing_core_traits(present: set[str]) -> list[str]:
    return [c for c in TRAIT_CODES if c not in present]


def season_health(entry_n: int, plot_n: int, pheno_n: int, sealed_dus: int, formal_certs: int) -> dict:
    score = 0
    notes = []
    if entry_n >= MIN_CANDIDATE_ENTRIES:
        score += 20
    else:
        notes.append("入试偏少")
    if plot_n >= entry_n * MIN_REPLICATES:
        score += 20
    else:
        notes.append("小区重复不足")
    if pheno_n >= plot_n:
        score += 20
    else:
        notes.append("性状覆盖偏稀")
    if sealed_dus:
        score += 20
    else:
        notes.append("尚无封存 DUS")
    if formal_certs:
        score += 20
    else:
        notes.append("尚无正式证")
    grade = "优" if score >= 80 else ("中" if score >= 50 else "弱")
    return {"score": score, "grade": grade, "notes": notes}


def cert_precheck(has_sealed_dus: bool, has_open_lock: bool, holder: str | None, actor: str) -> None:
    if not has_sealed_dus:
        raise HTTPException(409, "未封存 DUS，禁止正式发证")
    if has_open_lock and holder and holder != actor:
        raise HTTPException(409, "发证锁被他人持有")


def recommend_next_actions(health: dict, missing_traits: list[str]) -> list[str]:
    acts = []
    for n in health.get("notes") or []:
        if "入试" in n:
            acts.append("补充候选品种入试")
        elif "小区" in n:
            acts.append("按重复补齐小区布设")
        elif "性状" in n:
            acts.append("补记核心性状")
        elif "DUS" in n:
            acts.append("完成并封存 DUS")
        elif "正式证" in n:
            acts.append("在 DUS 封存后正式发证")
    if missing_traits:
        acts.append("补齐性状: " + ",".join(missing_traits[:5]))
    return acts or ["维持现网观察"]


def crop_region_whitelist() -> dict[str, list[str]]:
    return {
        "水稻": ["长江中游", "华南", "东北"],
        "玉米": ["黄淮海", "东北", "西南"],
        "小麦": ["黄淮", "长江中下游"],
        "大豆": ["东北", "黄淮"],
    }


def assert_region_for_crop(crop: str, region: str) -> None:
    allowed = crop_region_whitelist().get(crop)
    if allowed and region not in allowed:
        # 软提示：不硬拒，返回由调用方决定；此处提供校验布尔
        return


# ---------------------------------------------------------------------------
# seedtrial-bugfix-02：重复齐套的唯一权威口径
# 小区布设服务（推进口/状态）、报表服务（rep_readiness）、审定总览（rep_lamp）、
# 证书升正（原子迁入前复核）必须共用这里的计数，禁止各写一套导致「齐套仍拒/假红」撕裂。
# ---------------------------------------------------------------------------


def variety_replicate_groups(conn, season_id: int, variety_id: int) -> int:
    """品种在本季的有效重复组数 = DISTINCT replicate_no（跨该品种全部入试行）。"""
    row = conn.execute(
        """SELECT COUNT(DISTINCT fp.replicate_no) AS c
           FROM field_plots fp
           JOIN trial_entries te ON te.id = fp.entry_id
           WHERE fp.season_id = ? AND te.variety_id = ?""",
        (season_id, variety_id),
    ).fetchone()
    return int(row["c"]) if row else 0


def candidate_replicate_rows(conn, season_id: int) -> list[dict]:
    """本季全部候选品种的重复齐套读点（含组数、小区数、ok 判定）。"""
    rows = conn.execute(
        """SELECT te.id AS entry_id, te.variety_id, v.code AS variety_code,
                  v.name AS variety_name,
                  COUNT(fp.id) AS plot_count,
                  COUNT(DISTINCT fp.replicate_no) AS replicate_groups
           FROM trial_entries te
           JOIN varieties v ON v.id = te.variety_id
           LEFT JOIN field_plots fp ON fp.entry_id = te.id
           WHERE te.season_id = ? AND te.entry_role = 'candidate'
           GROUP BY te.id
           ORDER BY v.code""",
        (season_id,),
    ).fetchall()
    items: list[dict] = []
    for r in rows:
        groups = int(r["replicate_groups"] or 0)
        items.append(
            {
                "entry_id": r["entry_id"],
                "variety_id": r["variety_id"],
                "variety_code": r["variety_code"],
                "variety_name": r["variety_name"],
                "plot_count": int(r["plot_count"] or 0),
                "replicate_groups": groups,
                "min_replicates": MIN_REPLICATES,
                "replicate_ok": groups >= MIN_REPLICATES,
            }
        )
    return items


def replicate_lamp(conn, season_id: int) -> dict:
    """季级重复推进灯：任一候选重复不足即 red 阻塞；全部齐套才 green 可推进。"""
    items = candidate_replicate_rows(conn, season_id)
    blocked = [it["variety_code"] for it in items if not it["replicate_ok"]]
    blocked_flag = bool(blocked)
    return {
        "min_replicates": MIN_REPLICATES,
        "items": items,
        "advance_blocked": blocked_flag,
        "blocked_codes": blocked,
        "lamp": "red" if blocked_flag else "green",
        "label": "重复未齐·推进阻塞" if blocked_flag else "重复齐套·可推进",
    }


def global_replicate_lamp(conn) -> dict:
    """总览页全局灯：跨全部试验季汇总候选品种齐套情况。"""
    seasons = conn.execute("SELECT id FROM trial_seasons ORDER BY id").fetchall()
    blocked_codes: list[str] = []
    ready = 0
    total = 0
    for s in seasons:
        lamp = replicate_lamp(conn, s["id"])
        for it in lamp["items"]:
            total += 1
            if it["replicate_ok"]:
                ready += 1
            else:
                blocked_codes.append(it["variety_code"])
    return {
        "lamp": "red" if blocked_codes else "green",
        "label": "存在重复未齐品种·推进阻塞" if blocked_codes else "全部候选重复齐套·可推进",
        "advance_blocked": bool(blocked_codes),
        "blocked_codes": blocked_codes,
        "ready_candidates": ready,
        "candidate_total": total,
        "min_replicates": MIN_REPLICATES,
    }
