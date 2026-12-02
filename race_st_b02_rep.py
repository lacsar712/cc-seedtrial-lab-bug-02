#!/usr/bin/env python3
"""seedtrial-bugfix-02 并发双请求脚本：race_st_b02_rep

两路会话同抢占位键「小区推进互斥」(POST /api/plots/advance)：
  * 落败方只留审计争用痕（action=推进争用失败, target=小区推进互斥），不写证栏；
  * 胜方落独立影子草案（cert_kind=draft），formal 证栏零增；
  * P6 压迫段：6 路并发 × 21 次 = 126 个请求，目标 handled > 110，且无 5xx/断连。

用法：
  python race_st_b02_rep.py                 # 自建临时库 + 进程内 uvicorn（默认）
  python race_st_b02_rep.py --rounds 12
  python race_st_b02_rep.py --base-url http://127.0.0.1:12720   # 打现网服务
退出码 0 = 全部不变量成立；非 0 = 失败（供 pytest/评测直接判定）。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

LOCK_KEY = "小区推进互斥"
SEASON_ID = 1  # 种子 SQ-2025A
VARIETY_ID = 1  # 种子 VN-RY-01（3 组重复，齐套）
P6_WORKERS = 6
P6_PER_WORKER = 21  # 6 * 21 = 126 > 110
P6_TARGET = 110


def _login(base_url: str) -> str:
    import httpx

    r = httpx.post(
        f"{base_url}/api/auth/login",
        json={"username": "dispatcher", "password": "seedtrial"},
        timeout=15,
    )
    r.raise_for_status()
    return r.json()["token"]


def _advance(base_url: str, token: str, conclusion: str = "race"):
    import httpx

    headers = {"Authorization": f"Bearer {token}"}
    t0 = time.time()
    try:
        r = httpx.post(
            f"{base_url}/api/plots/advance",
            headers=headers,
            json={
                "season_id": SEASON_ID,
                "variety_id": VARIETY_ID,
                "conclusion": f"race_st_b02_rep::{conclusion}",
            },
            timeout=30,
        )
        return r.status_code, r.text, time.time() - t0
    except Exception as e:  # noqa: BLE001
        return -1, repr(e), time.time() - t0


def _start_inprocess_server():
    db_dir = Path(tempfile.mkdtemp(prefix="race_b02_"))
    db_path = db_dir / "race.db"
    os.environ["SEEDTRIAL_DB"] = str(db_path)
    os.environ["SEEDTRIAL_STATIC"] = str(ROOT / "frontend")

    import db as dbmod

    dbmod.DB_PATH = db_path
    dbmod.init_db(force=True)

    import uvicorn
    import app as appmod

    config = uvicorn.Config(appmod.app, host="127.0.0.1", port=0, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="race-b02-uvicorn", daemon=True)
    thread.start()
    for _ in range(200):
        if getattr(server, "started", False):
            break
        time.sleep(0.05)
    if not getattr(server, "started", False):
        raise RuntimeError("进程内 uvicorn 启动超时")
    port = server.servers[0].sockets[0].getsockname()[1]
    return f"http://127.0.0.1:{port}", server, thread, db_path


def _audit_traces(base_url: str, token: str) -> int:
    import httpx

    r = httpx.get(
        f"{base_url}/api/audit/logs",
        params={"action": "推进争用失败", "limit": 300},
        headers={"Authorization": f"Bearer {token}"},
        timeout=15,
    )
    r.raise_for_status()
    return len([t for t in r.json()["items"] if t.get("target") == LOCK_KEY])


def _ledger(base_url: str, token: str):
    import httpx

    r = httpx.get(
        f"{base_url}/api/certificates?season_id={SEASON_ID}",
        headers={"Authorization": f"Bearer {token}"},
        timeout=15,
    )
    r.raise_for_status()
    rows = [c for c in r.json()["items"] if c["variety_id"] == VARIETY_ID]
    kinds: dict[str, int] = {}
    for c in rows:
        kinds[c["cert_kind"]] = kinds.get(c["cert_kind"], 0) + 1
    return len(rows), kinds


def run_dual_rounds(base_url: str, tokens: list[str], rounds: int):
    """并发双请求：每轮 barrier 后两路同发，记录胜/败。"""
    round_records = []
    total_wins = 0
    total_losses = 0
    for i in range(rounds):
        barrier = threading.Barrier(2)
        outcomes = []
        olock = threading.Lock()

        def hit(idx: int):
            barrier.wait(timeout=10)
            status, text, _dt = _advance(base_url, tokens[idx % len(tokens)], f"dual-{i}-{idx}")
            with olock:
                outcomes.append((status, text))

        ts = [threading.Thread(target=hit, args=(j,)) for j in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(timeout=40)
        statuses = sorted(s for s, _ in outcomes)
        wins = sum(1 for s, _ in outcomes if s == 200)
        losses = sum(1 for s, _ in outcomes if s == 409)
        total_wins += wins
        total_losses += losses
        round_records.append({"round": i, "statuses": statuses, "wins": wins, "losses": losses})
        print(f"[dual] round {i:02d} statuses={statuses} wins={wins} losses={losses}")
        for s, text in outcomes:
            if s not in (200, 409):
                print(f"[dual] UNEXPECTED status={s} body={text[:300]}")
            if s == 409 and LOCK_KEY not in text:
                print(f"[dual] 409 非互斥争用: {text[:300]}")
    return round_records, total_wins, total_losses


def run_p6(base_url: str, token: str):
    """P6 压迫：6 路并发，每路 21 次，合计 126（目标 >110）。"""
    total = P6_WORKERS * P6_PER_WORKER
    barrier = threading.Barrier(P6_WORKERS)
    statuses: list[int] = []
    errors: list[str] = []
    lock = threading.Lock()

    def worker(wid: int):
        barrier.wait(timeout=15)
        for i in range(P6_PER_WORKER):
            status, text, _dt = _advance(base_url, token, f"P6-w{wid}-{i}")
            with lock:
                statuses.append(status)
                if status == -1:
                    errors.append(text)
                elif status not in (200, 409):
                    errors.append(f"status={status} body={text[:200]}")

    t0 = time.time()
    threads = [threading.Thread(target=worker, args=(w,), name=f"p6-{w}") for w in range(P6_WORKERS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    elapsed = time.time() - t0
    handled = len(statuses)
    wins = statuses.count(200)
    losses = statuses.count(409)
    server_errors = sum(1 for s in statuses if isinstance(s, int) and 500 <= s < 600)
    return {
        "workers": P6_WORKERS,
        "per_worker": P6_PER_WORKER,
        "total": total,
        "handled": handled,
        "winners": wins,
        "contention_losses": losses,
        "server_5xx": server_errors,
        "transport_errors": len(errors),
        "elapsed_s": round(elapsed, 2),
        "errors_sample": errors[:3],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="", help="已运行服务地址；缺省自建进程内服务")
    ap.add_argument("--rounds", type=int, default=8)
    args = ap.parse_args()

    server = None
    thread = None
    db_path = None
    if args.base_url:
        base_url = args.base_url.rstrip("/")
        print(f"[race] targeting live server {base_url}")
    else:
        base_url, server, thread, db_path = _start_inprocess_server()
        print(f"[race] in-process server {base_url} db={db_path}")

    failures: list[str] = []
    try:
        token = _login(base_url)
        token2 = _login(base_url)
        print("[race] two dispatcher sessions logged in")

        rounds, d_wins, d_losses = run_dual_rounds(base_url, [token, token2], args.rounds)
        contention_rounds = sum(1 for r in rounds if r["losses"] > 0)
        print(f"[dual] rounds={len(rounds)} contention_rounds={contention_rounds} "
              f"wins={d_wins} losses={d_losses}")

        p6 = run_p6(base_url, token)
        print("[P6] " + json.dumps(p6, ensure_ascii=False))

        traces = _audit_traces(base_url, token)
        ledger_n, kinds = _ledger(base_url, token)
        print(f"[ledger] variety={VARIETY_ID} cert_rows={ledger_n} kinds={kinds} "
              f"contention_traces={traces}")

        # ---- 不变量判定 ----
        if p6["handled"] <= P6_TARGET:
            failures.append(f"P6 handled={p6['handled']} 未大于目标 {P6_TARGET}")
        if p6["handled"] != p6["total"]:
            failures.append(f"P6 handled={p6['handled']} != total={p6['total']}")
        if p6["server_5xx"] or p6["transport_errors"]:
            failures.append(f"P6 出现 5xx/断连: {p6['server_5xx']} {p6['errors_sample']}")
        if not args.base_url:
            expected_drafts = d_wins + p6["winners"]
            if kinds.get("formal", 0) != 0:
                failures.append(f"乙路径升正前 formal 栏必须零增，实际 formal={kinds.get('formal')}")
            if ledger_n != expected_drafts or kinds.get("draft", 0) != expected_drafts:
                failures.append(
                    f"证栏草案数 {ledger_n}/{kinds} 与胜方总数 {expected_drafts} 不一致（败阵落栏？）"
                )
            if traces < d_losses + p6["contention_losses"]:
                failures.append(
                    f"争用痕 {traces} 少于败阵总数 {d_losses + p6['contention_losses']}"
                )
        if contention_rounds == 0 and d_losses + p6["contention_losses"] == 0:
            failures.append("全程未观测到任何「小区推进互斥」争用败阵，互斥段未被压到")

        verdict = "PASS" if not failures else "FAIL"
        print(f"\n=== race_st_b02_rep verdict: {verdict} ===")
        print(f"P6_PRESSURE target_gt={P6_TARGET} handled={p6['handled']} "
              f"winners={p6['winners']} contention={p6['contention_losses']} "
              f"traces={traces} ledger_kinds={kinds}")
        for f in failures:
            print("FAIL:", f)
        return 0 if not failures else 1
    finally:
        if server is not None:
            server.should_exit = True
            if thread is not None:
                thread.join(timeout=10)
        if db_path is not None:
            try:
                sqlite3.connect(str(db_path)).close()
            except Exception:  # noqa: BLE001
                pass


if __name__ == "__main__":
    raise SystemExit(main())
