# -*- coding: utf-8 -*-
"""SH WEBLAB — V12 offline self-test (no network, no real bot).

Run:  python3 selftest_v12.py

Checks the pieces that do NOT need a live server:
  1. squad pairing planning (who plays with whom)
  2. name-prefix aware account stock (scheduler.AccountPool)
  3. V12 API routes are registered
  4. stock snapshot / failed bucket accounting on a temp file
"""

import asyncio
import os
import sys
import tempfile


def check(name, cond, extra=""):
    mark = "PASS" if cond else "FAIL"
    print(f"[{mark}] {name}" + (f" — {extra}" if extra else ""))
    if not cond:
        raise SystemExit(1)


def test_pairing():
    import pairing

    teams = pairing.normalize_teams([["u1", "u2"], {"name": "B", "bots": ["u3", "u4"]}])
    check("normalize_teams: 2 teams", len(teams) == 2 and teams[1]["name"] == "B")

    bots = [
        {"uid": "u1", "name": "RakibAAAA", "account_id": "a1", "group_id": "g1"},
        {"uid": "u2", "name": "RakibBBBB", "account_id": "a2", "group_id": "g1"},
        {"uid": "u3", "name": "SH-GLORY-1", "account_id": "a3", "group_id": "g1"},
        {"uid": "u4", "name": "SH-GLORY-2", "account_id": "a4", "group_id": "g1"},
        {"uid": "u5", "name": "SH-GLORY-3", "account_id": "a5", "group_id": "g1"},
    ]
    cfg = [{"name": "A", "bots": ["RakibAAAA", "u2"]}, {"name": "B", "bots": ["Rakib"]}]
    plan = pairing.plan_groups(cfg, bots, 4)
    groups = plan["groups"]
    check("plan_groups: pairing applied", groups[0]["name"] == "A" and groups[0]["bots"][0]["uid"] == "u1")
    check("plan_groups: token by nickname prefix", any(b["uid"] == "u2" for b in groups[0]["bots"]))
    check("plan_groups: every bot placed once",
          sorted(b["uid"] for g in groups for b in g["bots"]) == ["u1", "u2", "u3", "u4", "u5"],
          f"{len(plan['groups'])} groups")


def test_pool_prefix():
    import scheduler

    with tempfile.TemporaryDirectory() as td:
        pool = scheduler.AccountPool(path=os.path.join(td, "pool.json"))
        pool.put({"uid": "1", "name": "RakibAAAA", "name_prefix": "Rakib", "region": "BD"})
        pool.put({"uid": "2", "name": "SH-GLORY-9", "region": "BD"})
        got = pool.take("BD", prefix="Rakib")
        check("pool: takes matching prefix", got and got["uid"] == "1")
        check("pool: no match -> None (fresh generation)", pool.take("BD", prefix="Nope") is None)
        check("pool: normal take still works", (pool.take("BD") or {}).get("uid") == "2")


def test_routes():
    import api_server

    app = api_server.build_app()
    paths = {(r.method, getattr(r.resource, "canonical", "")) for r in app.router.routes()}
    need = [
        ("GET", "/api/v1/admin/pairing"),
        ("POST", "/api/v1/admin/pairing"),
        ("GET", "/api/v1/admin/pairing/{guild_id}"),
        ("POST", "/api/v1/admin/pairing/{guild_id}/apply"),
        ("DELETE", "/api/v1/admin/pairing/{guild_id}"),
        ("POST", "/api/v1/admin/stock/reclaim"),
        ("POST", "/api/v1/admin/stock/fill"),
    ]
    for m, p in need:
        check(f"route {m} {p}", (m, p) in paths)


def test_stock():
    import bot_stock

    with tempfile.TemporaryDirectory() as td:
        sm = bot_stock.StockManager(path=os.path.join(td, "stock.json"))
        sm.add_failed("TestBot1", "BD", "gen failed", phase="gen")
        snap = sm.snapshot()
        check("stock snapshot has 3 buckets",
              all(k in snap for k in ("available", "joined", "failed")))
        check("stock failed bucket counts the failure", snap["failed"]["count"] == 1)


def test_syntax():
    import py_compile
    here = os.path.dirname(os.path.abspath(__file__))
    bad = []
    for fn in sorted(os.listdir(here)):
        if fn.endswith(".py"):
            try:
                py_compile.compile(os.path.join(here, fn), doraise=True)
            except Exception as e:
                bad.append(f"{fn}: {e}")
    check("all modules compile", not bad, "; ".join(bad))


def main():
    test_syntax()
    test_pairing()
    test_pool_prefix()
    test_stock()
    test_routes()
    print("\nALL V12 SELF-TESTS PASSED")


if __name__ == "__main__":
    main()
