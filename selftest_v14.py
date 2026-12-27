#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SH WEBLAB — V14 SELFTEST (offline, no network needed)
======================================================
Verifies the new failure-reporting chain end to end, without touching Garena:

  1. guest_generator.note_error / last_error_text   (reason is captured + deduped)
  2. scheduler.note_last_error / recent_errors      (timeout reason survives)
  3. bypass_engine.ProxyPool.lease                  (all-dead lanes fall back,
                                                     SH_PROXY_REQUIRED raises)
  4. sh_weblab._gen_reason                          (panel/order.error text)
  5. api_server route                               (GET /api/v1/admin/gen/diag)
  6. diag_gen                                       (stage list + DNS fail path)

Run:  python3 selftest_v14.py
"""
import os
import sys

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS  %-52s %s" % (name, detail))
    else:
        FAIL += 1
        print("  FAIL  %-52s %s" % (name, detail))


# ---------------------------------------------------------------- 1) generator
def test_generator_errors():
    print("\n[1] guest_generator error recording")
    import guest_generator as gg

    before = len(gg.GEN_ERRORS)
    gg.note_error("register: 429 error_too_many_requests (lane=BD-1 gop=x)")
    gg.note_error("register: 429 error_too_many_requests (lane=BD-1 gop=x)")
    gg.note_error("MajorLogin: HTTP 403 (lane=BD-2)")
    check("note_error appends", len(gg.GEN_ERRORS) == before + 3, "size=%d" % len(gg.GEN_ERRORS))
    check("last_errors returns newest", "403" in (gg.last_errors(2)[-1] or ""))
    digest = gg.last_error_text(3)
    check("last_error_text dedupes", digest.count("429 error_too_many_requests") == 1, digest[:90])
    check("digest is short", len(digest) <= 260, "len=%d" % len(digest))


# ---------------------------------------------------------------- 2) scheduler
def test_scheduler_errors():
    print("\n[2] scheduler error ring")
    import scheduler as sch

    sch.note_last_error("generate timeout 120s (BD)")
    sch.note_last_error("RuntimeError: no usable proxy lanes (all dead/banned)")
    recent = sch.recent_errors(2)
    check("recent_errors keeps order", recent[-1].endswith("no usable proxy lanes (all dead/banned)"), recent[-1][:70])
    sch.SCHEDULER.last_error = "generate timeout 120s (BD)"
    snap = sch.SCHEDULER.snapshot()
    check("snapshot exposes recent_errors", "recent_errors" in snap and len(snap["recent_errors"]) > 0)


# ---------------------------------------------------------------- 3) proxies
def test_proxy_lease():
    print("\n[3] proxy lease with dead lanes")
    import bypass_engine as byp

    pool = byp.ProxyPool()
    lane = byp.ProxyLane("socks5://127.0.0.1:1", "BD")
    lane.alive = False
    pool._lanes = [lane]
    pool._loaded_once = True
    old_req = os.environ.get("SH_PROXY_REQUIRED")
    os.environ["SH_PROXY_REQUIRED"] = "0"
    got = pool.lease("BD")
    check("all dead -> direct fallback", got.id == "direct", "lane=%s err=%s" % (got.id, pool.last_lease_error))
    check("lease records the reason", "dead" in pool.last_lease_error)
    pool.release(got)

    os.environ["SH_PROXY_REQUIRED"] = "1"
    raised = False
    try:
        pool.lease("BD")
    except RuntimeError as e:
        raised = "dead" in str(e)
    check("SH_PROXY_REQUIRED raises", raised)
    if old_req is None:
        os.environ.pop("SH_PROXY_REQUIRED", None)
    else:
        os.environ["SH_PROXY_REQUIRED"] = old_req
    check("snapshot has last_lease_error", "last_lease_error" in pool.snapshot())


# ---------------------------------------------------------------- 4) reason txt
def test_gen_reason():
    print("\n[4] panel reason (sh_weblab._gen_reason)")
    import guest_generator as gg
    import scheduler as sch
    import sh_weblab as core

    gg.note_error("register: HTTP 403 Forbidden (lane=BD-3 gop=https://ffmconnect)")
    sch.SCHEDULER.last_error = "generate timeout 120s (BD)"
    reason = core._gen_reason()
    check("reason non-empty", bool(reason), reason[:110])
    check("reason has a real step", "register" in reason or "timeout" in reason)
    check("reason fits in order.error", len(reason) <= 300, "len=%d" % len(reason))


# ---------------------------------------------------------------- 5) api route
def test_api_route():
    print("\n[5] admin diag route")
    try:
        import api_server
    except Exception as e:
        check("api_server import", False, str(e)[:120])
        return
    app = api_server.build_app()
    paths = {r.get_info().get("path") for r in app.router.resources()}
    check("GET /api/v1/admin/gen/diag registered", "/api/v1/admin/gen/diag" in paths)
    check("version bumped", api_server.VERSION >= "3.3.0", api_server.VERSION)
    check("health has gen_errors helper", callable(getattr(api_server, "_gen_errors_safe", None)))


# ---------------------------------------------------------------- 6) doctor
def test_diag_gen():
    print("\n[6] diag_gen stages")
    import diag_gen
    check("stage list defined", len(diag_gen.HOSTS) == 4)
    bad = diag_gen._tcp_tls("host.invalid", 443, timeout=2)
    check("DNS failure is reported", bad["tcp"] is False and bool(bad["error"]), bad["error"][:70])
    check("report structure", "checks" in diag_gen.REPORT and "ok" in diag_gen.REPORT)


def main():
    print("=" * 66)
    print("  SH WEBLAB · V14 SELFTEST")
    print("=" * 66)
    test_generator_errors()
    test_scheduler_errors()
    test_proxy_lease()
    test_gen_reason()
    test_api_route()
    test_diag_gen()
    print("\n" + "=" * 66)
    print("  PASS %d   FAIL %d" % (PASS, FAIL))
    print("=" * 66)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
