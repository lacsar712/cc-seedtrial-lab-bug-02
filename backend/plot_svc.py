"""田间小区布设。

seedtrial-bugfix-02 修复要点：
  * 重复齐套口径统一取自 season_rules（DISTINCT replicate_no），不再有
    「齐套仍拒」的恒拒雷；
  * 新增唯一 canonical 推进口 POST /api/plots/advance（修包锁死推进口，禁旁岔）：
    择路乙 —— 齐套后只写独立影子推进草案（cert_kind='draft'），formal 证栏
    保持静默，由 certificate_svc.promote_draft 在同事务复核齐套后原子升正；
  * 并发段以进程内 ``advance_mutex`` + 持久化占位锁行键「小区推进互斥」协调，
    落败会话非阻塞抢锁失败，仅落一条「推进争用失败」审计痕，绝不写证栏。
"""
from __future__ import annotations

import threading

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from auth import AuthHeader, require_dispatcher, require_user
from db import connect, now_iso, write_audit
from season_rules import MIN_REPLICATES, replicate_lamp, variety_replicate_groups

router = APIRouter(tags=["plot"])

# 并发修段占位互斥键：进程内协调器与 row_locks 持久化占位行同名同键。
ADVANCE_LOCK_KEY = "小区推进互斥"
advance_mutex = threading.Lock()

# SQLite 单写者串行化加固：推进口内所有写事务（含落败方争用痕、胜方草案事务）
# 经此锁在进程内排队，杜绝 P6 高压下写-写撞锁导致的 database is locked。
# 注意它只是存储层加固；会话争用语义仍由 advance_mutex / ADVANCE_LOCK_KEY 承担。
db_write_lock = threading.Lock()


class PlotIn(BaseModel):
    season_id: int
    entry_id: int
    plot_code: str = Field(min_length=2, max_length=24)
    replicate_no: int = Field(ge=1, le=12)
    plot_role: str = "candidate"
    area_m2: float = Field(gt=0, le=500)


class PlotBatchIn(BaseModel):
    season_id: int
    entry_id: int
    prefix: str
    replicates: int = Field(ge=1, le=6)
    plot_role: str = "candidate"
    area_m2: float = 20.0


class AdvanceIn(BaseModel):
    season_id: int
    variety_id: int
    conclusion: str = Field(min_length=2, max_length=200)


@router.get("/api/plots")
def list_plots(authorization: AuthHeader, season_id: int | None = None):
    require_user(authorization)
    with connect() as conn:
        if season_id:
            rows = conn.execute(
                """SELECT fp.*, v.code AS variety_code, v.name AS variety_name, te.entry_role
                   FROM field_plots fp
                   JOIN trial_entries te ON te.id=fp.entry_id
                   JOIN varieties v ON v.id=te.variety_id
                   WHERE fp.season_id=? ORDER BY fp.plot_code""",
                (season_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT fp.*, v.code AS variety_code, v.name AS variety_name, te.entry_role
                   FROM field_plots fp
                   JOIN trial_entries te ON te.id=fp.entry_id
                   JOIN varieties v ON v.id=te.variety_id
                   ORDER BY fp.season_id, fp.plot_code LIMIT 300"""
            ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.post("/api/plots")
def create_plot(body: PlotIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    with connect() as conn:
        entry = conn.execute("SELECT * FROM trial_entries WHERE id=?", (body.entry_id,)).fetchone()
        if not entry or entry["season_id"] != body.season_id:
            raise HTTPException(400, "入试行与试验季不匹配")
        season = conn.execute("SELECT status FROM trial_seasons WHERE id=?", (body.season_id,)).fetchone()
        if not season or season["status"] != "open":
            raise HTTPException(409, "试验季不可布设小区")
        try:
            cur = conn.execute(
                """INSERT INTO field_plots(season_id,entry_id,plot_code,replicate_no,plot_role,area_m2)
                   VALUES (?,?,?,?,?,?)""",
                (body.season_id, body.entry_id, body.plot_code, body.replicate_no, body.plot_role, body.area_m2),
            )
        except Exception as e:
            raise HTTPException(409, "小区编号冲突") from e
        write_audit(conn, user, "布设小区", body.plot_code, {"rep": body.replicate_no, "ok": True})
        conn.commit()
    return {"id": cur.lastrowid, "plot_code": body.plot_code}


@router.post("/api/plots/batch")
def batch_plots(body: PlotBatchIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    created = []
    with connect() as conn:
        entry = conn.execute("SELECT * FROM trial_entries WHERE id=?", (body.entry_id,)).fetchone()
        if not entry or entry["season_id"] != body.season_id:
            raise HTTPException(400, "入试行与试验季不匹配")
        for i in range(1, body.replicates + 1):
            code = f"{body.prefix}-{i:02d}"
            cur = conn.execute(
                """INSERT INTO field_plots(season_id,entry_id,plot_code,replicate_no,plot_role,area_m2)
                   VALUES (?,?,?,?,?,?)""",
                (body.season_id, body.entry_id, code, i, body.plot_role, body.area_m2),
            )
            created.append({"id": cur.lastrowid, "plot_code": code})
        write_audit(conn, user, "批量布设小区", body.prefix, {"n": len(created)})
        conn.commit()
    return {"created": created}


@router.get("/api/plots/replicate_status/{season_id}")
def replicate_status(season_id: int, authorization: AuthHeader):
    """小区布设页重复齐套读点：与报表 rep_readiness、总览 rep_lamp 同口径。"""
    require_user(authorization)
    with connect() as conn:
        season = conn.execute(
            "SELECT id, code, crop, region, year, status FROM trial_seasons WHERE id=?",
            (season_id,),
        ).fetchone()
        if not season:
            raise HTTPException(404, "试验季不存在")
        lamp = replicate_lamp(conn, season_id)
    return {"season": dict(season), "season_id": season_id, **lamp}


@router.post("/api/plots/advance")
def advance_plot(body: AdvanceIn, authorization: AuthHeader):
    """唯一 canonical 推进口（锁死推进口，无旁岔端点）。

    流程：鉴权（仅调度员）-> 非阻塞抢「小区推进互斥」进程锁 -> 核对季状态与
    重复齐套口径 -> 同一事务登记占位锁行 + 写独立影子草案 + 审计 -> 提交释放。
    落败会话只写争用痕并 409；缺重复走另一条拒绝链路，不写证栏。
    """
    user = require_dispatcher(authorization)

    if not advance_mutex.acquire(blocking=False):
        # 落败会话：仅留「推进争用失败」痕；此分支不打开 certificates 写入。
        trace_conn = connect()
        try:
            with db_write_lock:
                write_audit(
                    trace_conn,
                    user,
                    "推进争用失败",
                    ADVANCE_LOCK_KEY,
                    {
                        "reason": "mutex_held",
                        "mutex": "plot_svc.advance_mutex",
                        "season_id": body.season_id,
                        "variety_id": body.variety_id,
                    },
                )
                trace_conn.commit()
        finally:
            trace_conn.close()
        raise HTTPException(
            409,
            f"小区推进互斥：{ADVANCE_LOCK_KEY} 正被其他推进会话占用，"
            "落败会话仅留争用痕，未写入正式证栏",
        )

    draft_id: int | None = None
    groups = 0
    try:
        with db_write_lock:
            conn = connect()
            try:
                season = conn.execute(
                    "SELECT * FROM trial_seasons WHERE id=?", (body.season_id,)
                ).fetchone()
                if not season:
                    raise HTTPException(404, "试验季不存在")
                if season["status"] != "open":
                    raise HTTPException(409, "试验季已关闭，禁止推进")

                groups = variety_replicate_groups(conn, body.season_id, body.variety_id)
                if groups < MIN_REPLICATES:
                    # 消缺札乙：缺重复禁推进是独立链路，修复本题不得放开这道正确闸门。
                    write_audit(
                        conn,
                        user,
                        "推进拒绝·重复未齐",
                        f"plot-advance:{body.season_id}:{body.variety_id}",
                        {"replicate_groups": groups, "min_replicates": MIN_REPLICATES},
                    )
                    conn.commit()
                    raise HTTPException(
                        409,
                        f"有效重复不足（需≥{MIN_REPLICATES}组，实有{groups}组），禁止推进",
                    )

                # 同一落库段：占位互斥锁行 + 影子推进草案 + 审计；任一失败整体回滚。
                conn.execute(
                    """INSERT INTO row_locks(lock_key,holder,acquired_at,ttl_seconds)
                       VALUES (?,?,?,?)
                       ON CONFLICT(lock_key) DO UPDATE SET holder=excluded.holder,
                         acquired_at=excluded.acquired_at, ttl_seconds=excluded.ttl_seconds""",
                    (ADVANCE_LOCK_KEY, user, now_iso(), 300),
                )
                cur = conn.execute(
                    """INSERT INTO certificates(season_id,variety_id,dus_id,cert_no,cert_kind,
                                                conclusion,created_at,created_by)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (
                        body.season_id,
                        body.variety_id,
                        None,
                        None,
                        "draft",
                        body.conclusion,
                        now_iso(),
                        user,
                    ),
                )
                draft_id = cur.lastrowid
                write_audit(
                    conn,
                    user,
                    "小区推进草案",
                    f"plot-advance:{body.season_id}:{body.variety_id}",
                    {
                        "path": "shadow_b",
                        "draft_id": draft_id,
                        "lock_key": ADVANCE_LOCK_KEY,
                        "replicate_groups": groups,
                        "min_replicates": MIN_REPLICATES,
                        "formal_added": 0,
                    },
                )
                conn.commit()
            finally:
                conn.close()
    finally:
        advance_mutex.release()

    return {
        "ok": True,
        "path": "shadow_b",
        "lock_key": ADVANCE_LOCK_KEY,
        "draft_id": draft_id,
        "cert_kind": "draft",
        "replicate_groups": groups,
        "min_replicates": MIN_REPLICATES,
        "replicate_ok": True,
        "formal_added": 0,
    }


@router.get("/api/plots/{plot_id}/summary")
def plot_summary(plot_id: int, authorization: AuthHeader):
    require_user(authorization)
    with connect() as conn:
        plot = conn.execute(
            """SELECT fp.*, v.code AS variety_code, v.name AS variety_name
               FROM field_plots fp
               JOIN trial_entries te ON te.id=fp.entry_id
               JOIN varieties v ON v.id=te.variety_id
               WHERE fp.id=?""",
            (plot_id,),
        ).fetchone()
        if not plot:
            raise HTTPException(404, "小区不存在")
        pheno = conn.execute(
            """SELECT trait_code, AVG(value_num) avg_v, COUNT(*) n
               FROM phenotype_records WHERE plot_id=? GROUP BY trait_code""",
            (plot_id,),
        ).fetchall()
    return {"plot": dict(plot), "traits": [dict(r) for r in pheno]}
