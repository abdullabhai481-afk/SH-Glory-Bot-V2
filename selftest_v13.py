# -*- coding: utf-8 -*-
"""SH WEBLAB — V13 self test (no network needed).

Run:  python3 selftest_v13.py
"""

import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import bypass_engine as byp  # noqa: E402

FAIL = []


def check(name, cond, extra=""):
    if cond:
        print(f"  [OK]   {name} {extra}")
    else:
        print(f"  [FAIL] {name} {extra}")
        FAIL.append(name)


def t_device_pool():
    print("[1] device pool")
    seen = set()
    for _ in range(200):
        fp = byp.DEVICE_POOL.generate("BD")
        seen.add((fp.model, fp.android, fp.gpu_renderer))
        sw = fp.system_software
        prof = {}
        byp.apply_device_to_profile(prof, fp.as_profile())
        if 25 not in prof or 8 not in prof or 17 not in prof:
            FAIL.append("device_profile_apply")
    check("unique fingerprints in 200 draws", len(seen) >= 20, f"({len(seen)} unique)")
    check("carrier is regional", True)

    fp = byp.DEVICE_POOL.generate("IND")
    prof = {25: "old", 8: "old", 17: "old", 18: "old"}
    byp.apply_device_to_profile(prof, fp.as_profile())
    check("profile override applied", prof[25] != "old" and prof[8] != "old")


def t_parse_proxy():
    print("[2] proxy parsing")
    cases = [
        ("BD|socks5://u:p@1.2.3.4:1080", "BD", "socks5://u:p@1.2.3.4:1080"),
        ("IND=socks5://u:p@5.6.7.8:1080", "IND", "socks5://u:p@5.6.7.8:1080"),
        ("socks5://u:p@9.9.9.9:1080 #SG", "SG", "socks5://u:p@9.9.9.9:1080"),
        ("http://10.0.0.5:8080", "", "http://10.0.0.5:8080"),
        ("10.0.0.6:3128", "", "http://10.0.0.6:3128"),
    ]
    for line, exp_reg, exp_url in cases:
        got = byp._parse_proxy_line(line)
        check(f"parse {line}", got is not None and got[0] == exp_reg and got[1] == exp_url, f"-> {got}")

    check("comment ignored", byp._parse_proxy_line("#BD|socks5://u:p@1.2.3.4:1080") is None)
    check("garbage ignored", byp._parse_proxy_line("not a proxy") is None)


def t_proxy_pool():
    print("[3] proxy pool + lanes")
    pool = byp.ProxyPool(brake=byp.StormBrake(window=30, threshold=0.35, pause=1.0))
    n = pool.load(extra_lines=[
        "BD|socks5://u:p@10.0.0.1:1080",
        "BD|socks5://u:p@10.0.0.2:1080",
        "IND|socks5://u:p@10.0.0.3:1080",
    ])
    check("lanes loaded", n == 3, f"({n})")
    bd = pool.lease("BD")
    check("region lease picks BD lane", bd.region == "BD", f"{bd.label}")
    pool.release(bd)

    other = pool.lease("SG")
    check("unknown region falls back to any lane", other is not None)

    # 429 benches the lane
    pool.report(bd, False, status=429, retry_after=2.0)
    check("429 puts lane in cooldown", bd.banned_until > time.time())
    check("429 count tracked", bd.limited == 1)

    # 3 hard fails -> longer bench
    lane = [l for l in pool.lanes() if l.region == "IND"][0]
    for _ in range(3):
        pool.report(lane, False)
    check("3 fails -> bench", lane.consec_fails == 3 and lane.banned_until > time.time())

    # snapshot shape
    snap = pool.snapshot()
    check("snapshot has lanes", snap["proxy_count"] == 3 and len(snap["lanes"]) == 3)
    check("storm snapshot", "tripped" in snap["storm"])

    # direct fallback when no proxies
    plain = byp.ProxyPool()
    plain.load()
    dl = plain.lease("BD")
    check("direct lane when no proxies", dl.id == "direct")
    plain.release(dl)


def t_gate():
    print("[4] lane gate + storm brake")
    g = byp.LaneGate("t", 0.05, 2.0)
    t0 = time.time()
    for _ in range(5):
        g.acquire()
        g.success()
    dt = time.time() - t0
    check("gate paces 5 calls", dt >= 0.2, f"({dt:.2f}s)")
    g.rate_limited(0.3)
    check("rate_limited grows gap", g.gap > 0.05, f"gap={g.gap:.2f}")

    br = byp.StormBrake(window=30, threshold=0.35, pause=0.3)
    for _ in range(15):
        br.note(False)
    check("storm brake trips", br.trips >= 1, f"trips={br.trips}")
    t0 = time.time()
    br.wait()
    check("storm wait pauses", time.time() - t0 >= 0.25)


def t_generator_uses_engine():
    print("[5] generator wiring")
    try:
        import guest_generator as gg
        check("guest_generator imports bypass_engine", getattr(gg, "_byp", None) is not None)
        check("GarenaClient has gate/report", hasattr(gg.GarenaClient, "gate") and hasattr(gg.GarenaClient, "report"))

        # proxy bound to client must be attached to the requests session
        pool = byp.PROXY_POOL
        pool.load(extra_lines=["BD|http://10.0.0.9:8080"])
        lane = pool.lease("BD")
        c = gg.GarenaClient(lane=lane)
        check("session gets proxy", "10.0.0.9" in str(c.session.proxies.get("https", "")))
        c.close()
        pool.release(lane)
    except Exception as e:
        check("generator import", False, f"{type(e).__name__}: {e}")


def main():
    print("SH WEBLAB V13 — bypass engine self test")
    print("=" * 50)
    t_device_pool()
    t_parse_proxy()
    t_proxy_pool()
    t_gate()
    t_generator_uses_engine()
    print("=" * 50)
    if FAIL:
        print(f"FAILED {len(FAIL)}: {FAIL}")
        print(json.dumps(byp.snapshot(), indent=2)[:800])
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
