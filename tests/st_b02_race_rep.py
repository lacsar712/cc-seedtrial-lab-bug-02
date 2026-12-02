"""seedtrial-bugfix-02 争用失败测：两路抢占位键「小区推进互斥」。

契约（并发修段，与乙路径取舍正文分离）：
  * 推进口 POST /api/plots/advance 以占位键 ``小区推进互斥`` 做进程内互斥；
  * 落败会话只允许在审计日志留一条「推进争用失败 / 小区推进互斥」争用痕，
    不得写入任何 certificates 行（尤其不得落 formal 误拒栏/重复正式证）；
  * 胜方在同一落库段内写独立影子草案（cert_kind='draft'），formal 栏零增；
  * P6 压迫（6 路并发、合计 >110 请求）下无 5xx、无传输失败、账实不变量成立。

当前缺陷快照上本文件应红：推进口与互斥协调器尚不存在（404 / 缺符号）。
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

LOCK_KEY = "小区推进互斥"
ADVANCE_PATH = "/api/plots/advance"


def _mutex():
    import plot_svc

    m = getattr(plot_svc, "advance_mutex", None)
    assert m is not None, "plot_svc.advance_mutex（小区推进互斥协调器）未落地"
    assert getattr(plot_svc, "ADVANCE_LOCK_KEY", None) == LOCK_KEY
    return m


def _advance(client, auth, season_id=1, variety_id=1, conclusion="争用推进"):
    return client.post(
        ADVANCE_PATH,
        headers=auth,
        json={"season_id": season_id, "variety_id": variety_id, "conclusion": conclusion},
    )


def _contention_traces(client, auth):
    r = client.get(
        "/api/audit/logs",
        params={"action": "推进争用失败", "limit": 300},
        headers=auth,
    )
    assert r.status_code == 200, r.text
    return r.json()["items"]


def _cert_rows(client, auth, season_id=1, variety_id=1):
    rows = client.get(f"/api/certificates?season_id={season_id}", headers=auth).json()["items"]
    return [r for r in rows if r["variety_id"] == variety_id]


def test_mutex_placeholder_key_contract():
    m = _mutex()
    # 互斥锁本身应是非阻塞可争用的 threading.Lock 语义
    assert m.acquire(blocking=False) is True
    m.release()
    assert m.acquire(blocking=False) is True
    m.release()


def test_loser_session_leaves_only_contention_trace_no_formal_row(client, auth):
    m = _mutex()
    assert m.acquire(blocking=False) is True  # 模拟胜方会话已在临界区
    try:
        loser = _advance(client, auth, conclusion="落败会话推进")
        assert loser.status_code == 409, loser.text
        assert LOCK_KEY in loser.text
    finally:
        m.release()

    # 败方只留争用痕
    traces = _contention_traces(client, auth)
    key_traces = [t for t in traces if t["target"] == LOCK_KEY]
    assert len(key_traces) >= 1, "落败会话必须留下「小区推进互斥」争用痕"

    # 正式误拒栏禁再落：败方没有写任何证栏行
    assert _cert_rows(client, auth) == []

    # 锁释放后胜方顺序推进成功：只入影子草案，formal 零增
    winner = _advance(client, auth, conclusion="胜方会话推进")
    assert winner.status_code == 200, winner.text
    wb = winner.json()
    assert wb["lock_key"] == LOCK_KEY
    assert wb["cert_kind"] == "draft"
    assert wb["formal_added"] == 0
    rows = _cert_rows(client, auth)
    assert len(rows) == 1 and rows[0]["cert_kind"] == "draft"


def test_concurrent_dual_race_respects_mutex_and_keeps_ledger(client, auth):
    barrier = threading.Barrier(2)
    outcomes = []

    def hit():
        barrier.wait(timeout=5)
        r = _advance(client, auth, conclusion="双路抢锁")
        return r.status_code, r.text

    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(hit) for _ in range(2)]
        outcomes = [f.result(timeout=30) for f in futs]

    statuses = {s for s, _ in outcomes}
    assert statuses <= {200, 409}, outcomes
    for s, text in outcomes:
        if s == 409:
            assert LOCK_KEY in text

    # 无论双路是否在临界区重叠，证栏行数必须恰好等于胜方（200）数，且全是影子草案
    winners = sum(1 for s, _ in outcomes if s == 200)
    rows = _cert_rows(client, auth)
    assert len(rows) == winners
    assert all(r["cert_kind"] == "draft" for r in rows)
    if 409 in statuses:
        assert len(_contention_traces(client, auth)) >= 1


def test_p6_pressure_six_workers_over_110_handled_invariants(client, auth):
    """P6 压迫：6 路并发合计 120（>110）次推进，全部被处理且账实不变。"""
    n_workers = 6
    per_worker = 20
    total = n_workers * per_worker  # 120 > 110
    barrier = threading.Barrier(n_workers)
    statuses: list[int] = []
    errors: list[str] = []
    lock = threading.Lock()

    def worker():
        barrier.wait(timeout=10)
        for i in range(per_worker):
            try:
                r = _advance(client, auth, conclusion=f"P6-{threading.get_ident()}-{i}")
                with lock:
                    statuses.append(r.status_code)
            except Exception as e:  # noqa: BLE001
                with lock:
                    errors.append(repr(e))

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=n_workers) as pool:
        list(pool.map(lambda _: worker(), range(n_workers)))
    elapsed = time.time() - t0

    assert not errors, errors[:3]
    assert len(statuses) == total, (len(statuses), total)
    assert len(statuses) > 110, f"P6 handled={len(statuses)} 未达 >110 目标"
    assert all(s in (200, 409) for s in statuses), set(statuses)
    assert 500 not in statuses and 502 not in statuses

    wins = statuses.count(200)
    losses = statuses.count(409)
    assert wins + losses == total

    rows = _cert_rows(client, auth)
    assert len(rows) == wins, "每个胜方恰好一条影子草案"
    assert all(r["cert_kind"] == "draft" for r in rows), "乙路径升正前 formal 栏必须零增"

    traces = _contention_traces(client, auth)
    assert len(traces) >= losses, "每个败阵都应有争用痕"
    print(f"\n[P6] total={total} handled={len(statuses)} winners={wins} "
          f"contention={losses} traces={len(traces)} elapsed={elapsed:.2f}s")
