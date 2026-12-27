#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V18 self-test — direct-IP 429 breaker (no network needed).

Run:  python3 selftest_v18.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bypass_engine as byp

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS  %-46s %s" % (name, detail))
    else:
        FAIL += 1
        print("  FAIL  %-46s %s" % (name, detail))


def section(t):
    print("\n[%s]" % t)


def fresh_pool():
    p = byp.ProxyPool()
    p.load(force=True)          # no proxies.txt in the repo -> 0 lanes
    return p


section("direct lane label")
p = fresh_pool()
lane = p.lease("BD")
check("no proxies -> direct lane", lane.id == "direct")
check("label is 'direct' (was 'http://?:')", lane.label == "direct", lane.label)
p.release(lane)

section("429 on the direct lane trips the IP breaker")
p = fresh_pool()
lane = p.direct
p.report(lane, False, status=429, retry_after=18)
left = p.direct_cooldown_left()
check("cooldown is set", left > 0, "%.1fs left" % left)
check("429 counter incremented", p.direct_limited == 1 and p.direct_consec == 1)
try:
    p.lease("BD")
    check("lease refuses while blocked", False, "no exception")
except byp.IpCooldown as e:
    check("lease raises IpCooldown", e.left > 0, str(e))
except Exception as e:
    check("lease raises IpCooldown", False, "%s: %s" % (type(e).__name__, e))

section("backoff doubles, then is capped")
p = fresh_pool()
waits = []
for _ in range(6):
    waits.append(p.note_direct_429())
check("backoff grows", waits[1] > waits[0] and waits[2] > waits[1], str([round(w) for w in waits]))
check("backoff capped at SH_DIRECT_COOLDOWN_MAX", max(waits) <= 300.0, str(max(waits)))

section("a successful register clears the streak")
p = fresh_pool()
p.note_direct_429()
p.note_direct_429()
p.report(p.direct, True, status=200)
check("consecutive counter reset", p.direct_consec == 0)
check("cooldown still ticking (already set)", p.direct_cooldown_left() > 0)
p.direct_blocked_until = 0.0
ln = p.lease("BD")
check("lease works again once the cooldown ends", ln.id == "direct")
p.release(ln)

section("snapshot exposes the breaker")
snap = p.snapshot()
check("snapshot has direct_cooldown", "direct_cooldown" in snap, str(snap.get("direct_cooldown")))
check("snapshot has direct_limited", snap.get("direct_limited", 0) >= 2, str(snap.get("direct_limited")))

section("proxy lanes are unaffected")
p = byp.ProxyPool()
p.load(extra_lines=["BD|http://127.0.0.1:9"], force=True)
p.note_direct_429()
ln = p.lease("BD")
check("with a proxy lane, lease still returns the lane", ln.id != "direct", ln.label)
p.release(ln)

print("\n" + "=" * 66)
print("  PASS %d   FAIL %d" % (PASS, FAIL))
print("=" * 66)
sys.exit(1 if FAIL else 0)
