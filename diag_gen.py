#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SH WEBLAB — V14 GENERATION DOCTOR  (diag_gen.py)
================================================
"Bot generation failed" gives you nothing to work with. This script runs the
generation chain step by step and prints exactly where it stops:

  STAGE 1  environment      (region, workers, timeouts, proxy config)
  STAGE 2  proxy lanes      (alive? exit IP? latency? per-lane error)
  STAGE 3  DNS / TCP / TLS  (connect.garena.com, version host, loginbp host)
  STAGE 4  HTTP handshake   (guest:register endpoint answers what?)
  STAGE 5  full account     (only with --full, one real account + trace)

Usage (on your VPS, inside the project folder):

    python3 diag_gen.py                # stage 1-4, no account created
    python3 diag_gen.py --full         # + one real account with step trace
    python3 diag_gen.py --full --json  # also writes diag_report.json
    python3 diag_gen.py --no-proxy     # ignore proxies, test the direct IP
    python3 diag_gen.py --region IND   # test another region

Exit code: 0 = every check passed, 1 = something failed (read the FAIL line).
"""

import argparse
import json
import os
import socket
import ssl
import sys
import time
import traceback
from typing import Any, Dict, List

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

OK = "\033[92mPASS\033[0m"
BAD = "\033[91mFAIL\033[0m"
WARN = "\033[93mWARN\033[0m"
DIM = "\033[2m"
END = "\033[0m"

HOSTS = [
    ("gop", "100067.connect.garena.com", 443),
    ("version", "version.ggwhitehawk.com", 443),
    ("loginbp", "loginbp.ppmainecoonghj.com", 443),
    ("googleplay", "play.google.com", 443),
]

REPORT: Dict[str, Any] = {
    "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    "checks": [],
    "ok": True,
    "fatal": "",
}


def _line(status: str, name: str, detail: str = "") -> None:
    REPORT["checks"].append({"name": name, "status": status, "detail": str(detail)[:500]})
    print("  [%s] %-34s %s" % (status, name, detail))


def _fail(name: str, detail: str = "") -> None:
    REPORT["ok"] = False
    _line(BAD, name, detail)


def _pass(name: str, detail: str = "") -> None:
    _line(OK, name, detail)


def _warn(name: str, detail: str = "") -> None:
    _line(WARN, name, detail)


# ------------------------------------------------------------------ STAGE 1
def stage_env(region: str, use_proxy: bool) -> None:
    print("\n=== STAGE 1 · environment ===")
    print("  python      : %s" % sys.version.split()[0])
    print("  cwd         : %s" % CURRENT_DIR)
    print("  region      : %s" % region.upper())
    print("  proxies     : %s" % ("enabled" if use_proxy else "disabled by --no-proxy"))
    for k in ("SH_GEN_WORKERS", "SH_GEN_TIMEOUT", "SH_GEN_BUDGET", "SH_GEN_PARALLEL",
              "SH_PROXY_REQUIRED", "SH_PROXY_FILE", "SH_TRACE", "SH_MAX_LIVE_BOTS",
              "SH_LANE_MIN_GAP"):
        if os.environ.get(k) not in (None, ""):
            print("  %-12s: %s" % (k, os.environ.get(k)))
    for f in ("proxies.txt", "pool.json", "bot_stock.json", "orders.json"):
        if os.path.exists(os.path.join(CURRENT_DIR, f)):
            size = os.path.getsize(os.path.join(CURRENT_DIR, f))
            print("  %-12s: %.1f KB" % (f, size / 1024.0))

    try:
        import requests  # noqa: F401
        import httpx     # noqa: F401
        _pass("python deps (requests/httpx)")
    except Exception as e:
        _fail("python deps (requests/httpx)", e)


# ------------------------------------------------------------------ STAGE 2
def stage_proxies(use_proxy: bool) -> None:
    print("\n=== STAGE 2 · proxy lanes ===")
    if not use_proxy:
        _warn("proxy pool", "skipped (--no-proxy)")
        return
    try:
        import bypass_engine as byp
    except Exception as e:
        _fail("import bypass_engine", e)
        return

    n = byp.PROXY_POOL.load(force=True)
    if n == 0:
        _warn("proxy pool", "no lanes configured -> every request leaves from the VPS IP "
                            "(this is the #1 cause of 403/429 here)")
        # show the VPS public IP so the user can compare with what Garena sees
        try:
            import requests
            r = requests.get("https://api.ipify.org?format=json", timeout=10)
            _warn("VPS exit IP", r.json().get("ip", "?"))
        except Exception as e:
            _warn("VPS exit IP", "unreachable: %s" % e)
        return

    _pass("proxy pool loaded", "%d lane(s)" % n)
    try:
        res = byp.PROXY_POOL.check_all(timeout=8.0)
    except Exception as e:
        _fail("proxy health check", e)
        return
    alive = int(res.get("alive") or 0)
    for lane in (res.get("lanes") or []):
        tag = lane.get("id") or lane.get("label") or "?"
        if lane.get("ok"):
            _pass("lane %s" % tag, "exit %s · %.2fs" % (lane.get("exit_ip") or "?", float(lane.get("seconds") or 0)))
        else:
            _fail("lane %s" % tag, str(lane.get("error") or "no answer via proxy"))
    if alive == 0:
        _fail("proxy health", "0 of %d lanes answer -> generation cannot work" % n)
    else:
        _pass("proxy health", "%d/%d lane(s) alive" % (alive, n))


# ------------------------------------------------------------------ STAGE 3
def _tcp_tls(host: str, port: int, timeout: float = 6.0) -> Dict[str, Any]:
    out = {"host": host, "ip": "", "tcp": False, "tls": False, "seconds": 0.0, "error": ""}
    t0 = time.time()
    try:
        out["ip"] = socket.gethostbyname(host)
    except Exception as e:
        out["error"] = "DNS: %s" % e
        return out
    try:
        s = socket.create_connection((host, port), timeout=timeout)
        out["tcp"] = True
        ctx = ssl.create_default_context()
        with ctx.wrap_socket(s, server_hostname=host):
            out["tls"] = True
    except Exception as e:
        out["error"] = "%s: %s" % (type(e).__name__, e)
    out["seconds"] = round(time.time() - t0, 2)
    return out


def stage_hosts() -> None:
    print("\n=== STAGE 3 · DNS / TCP / TLS (direct) ===")
    dead = 0
    for name, host, port in HOSTS:
        r = _tcp_tls(host, port)
        if r["tcp"] and r["tls"]:
            _pass("%s %s" % (name, host), "%s · %.2fs" % (r["ip"], r["seconds"]))
        else:
            dead += 1
            _fail("%s %s" % (name, host), r["error"] or "no connect")
    if dead == len(HOSTS):
        _fail("outbound network", "nothing connects — check the VPS network / firewall first")


# ------------------------------------------------------------------ STAGE 4
def stage_http(region: str, use_proxy: bool) -> None:
    print("\n=== STAGE 4 · HTTP handshake (non-destructive) ===")
    try:
        import requests
    except Exception as e:
        _fail("import requests", e)
        return

    proxies = None
    lane_label = "direct"
    if use_proxy:
        try:
            import bypass_engine as byp
            lane = byp.PROXY_POOL.lease(region.upper())
            if getattr(lane, "url", ""):
                proxies = {"http": lane.url, "https": lane.url}
                lane_label = lane.label
            byp.PROXY_POOL.release(lane)
        except Exception as e:
            _warn("lease proxy lane", e)

    # 4a: version config (this decides gop_url / login_url for everything else)
    try:
        import guest_generator as gg
        t0 = time.time()
        s = requests.Session()
        if proxies:
            s.trust_env = False
            s.proxies.update(proxies)
        rel, gv, login_url, gop_url, app_ver = gg.fetch_version_config(region.upper(), s)
        dt = time.time() - t0
        _pass("version config", "rel=%s login=%s gop=%s (%.2fs via %s)" % (rel, login_url, gop_url, dt, lane_label))
    except Exception as e:
        _fail("version config", e)
        rel, gv, login_url, gop_url, app_ver = ("OB56", "1.135.3", "https://loginbp.ppmainecoonghj.com", "https://ffmconnect.ppmainecoonghj.com", "1.135.3")

    # 4b: guest endpoint answers? empty body -> expected 4xx, proves reachability
    url = "https://100067.connect.garena.com/api/v2/oauth/guest:register"
    try:
        t0 = time.time()
        r = requests.post(url, data="", timeout=12, verify=False,
                          proxies=proxies or {},
                          headers={"User-Agent": "GarenaMSDK/4.0.44(samsung SM-E135F;Android 14;en;BD;app 1.135.3 2019121489;)"})
        dt = time.time() - t0
        body = (r.text or "")[:160].replace("\n", " ")
        if r.status_code in (200, 400, 401, 403, 422):
            _pass("guest:register reachable", "HTTP %s in %.2fs · %s" % (r.status_code, dt, body))
            if r.status_code == 403:
                _warn("guest:register 403", "this exit IP is refused by Garena -> use a good 4G lane")
            if r.status_code == 429:
                _fail("guest:register 429", "this exit IP is rate-limited right now")
        elif r.status_code == 429:
            _fail("guest:register 429", "rate-limited: %s" % body)
        else:
            _warn("guest:register", "HTTP %s · %s" % (r.status_code, body))
    except Exception as e:
        _fail("guest:register request", "%s: %s" % (type(e).__name__, e))

    # 4c: MajorLogin host reachable through the same exit
    try:
        t0 = time.time()
        r = requests.post(login_url.rstrip("/") + "/MajorLogin", data=b"", timeout=12,
                          verify=False, proxies=proxies or {})
        _pass("MajorLogin reachable", "HTTP %s in %.2fs" % (r.status_code, time.time() - t0))
    except Exception as e:
        _fail("MajorLogin request", "%s: %s" % (type(e).__name__, e))

    # 4d: V18 — signed guest:register probe. The empty-body probe above always
    # answers 400, so it never showed the 429 that actually breaks generation.
    try:
        import hashlib
        import hmac
        import json as _json
        import random as _random
        import string as _string
        import guest_generator as _gg
        _pw = "Sh" + "".join(_random.choices(_string.ascii_letters + _string.digits, k=10))
        _body = {"app_id": _gg.Config.APP_ID, "client_type": 2, "password": _pw, "source": 2}
        _ds = _json.dumps(_body, separators=(",", ":"))
        _sig = hmac.new(_gg.Config.API_SECRET_KEY.encode(), _ds.encode(), hashlib.sha256).hexdigest()
        _hdr = {
            "Host": "100067.connect.garena.com",
            "Accept": "application/json",
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "GarenaMSDK/4.0.44(samsung SM-E135F;Android 14;en;BD;app 1.135.3 2019121489;)",
            "Authorization": "Signature " + _sig,
        }
        t0 = time.time()
        r = requests.post("https://100067.connect.garena.com/api/v2/oauth/guest:register",
                          headers=_hdr, data=_ds, timeout=15, verify=False,
                          proxies=proxies or {})
        dt = time.time() - t0
        _short = (r.text or "")[:120].replace("\n", " ")
        if r.status_code == 200:
            _pass("signed guest:register", "HTTP 200 in %.2fs · %s" % (dt, _short))
        elif r.status_code == 429:
            _fail("signed guest:register 429",
                  "this exit IP is rate-limited now — add proxies or wait")
        else:
            _warn("signed guest:register", "HTTP %s · %s" % (r.status_code, _short))
    except Exception as e:
        _warn("signed guest:register", "%s: %s" % (type(e).__name__, e))

    # 4e: V18 — is the direct-IP breaker currently holding requests?
    try:
        import bypass_engine as _byp
        _left = _byp.PROXY_POOL.direct_cooldown_left()
        if _left > 0:
            _warn("direct IP breaker", "blocked for another %.0fs (429 seen %d time(s))"
                  % (_left, _byp.PROXY_POOL.direct_limited))
        else:
            _pass("direct IP breaker", "open (429 seen %d time(s))" % _byp.PROXY_POOL.direct_limited)
    except Exception as e:
        _warn("direct IP breaker", e)


# ------------------------------------------------------------------ STAGE 5
def stage_full(region: str) -> None:
    print("\n=== STAGE 5 · one real account (trace on) ===")
    os.environ["SH_TRACE"] = "1"
    try:
        import guest_generator as gg
    except Exception as e:
        _fail("import guest_generator", e)
        return

    msgs: List[str] = []

    def cb(m):
        msgs.append(str(m))
        print("    %s %s" % (DIM + time.strftime("%H:%M:%S") + END, m))

    t0 = time.time()
    try:
        acc = gg.AccountGenerator.create_one(region=region.upper(), prefix="SH", callback=cb)
    except Exception as e:
        _fail("create_one raised", "%s: %s" % (type(e).__name__, e))
        traceback.print_exc()
        return
    dt = time.time() - t0
    if acc:
        _pass("account created", "name=%s uid=%s in %.1fs" % (acc.get("name"), acc.get("uid"), dt))
        print("\n  generation chain works end to end.")
    else:
        _fail("account NOT created", "%.1fs — reason below" % dt)
        for line in gg.last_errors(6):
            print("      %s" % line)
        try:
            import bypass_engine as byp
            snap = byp.PROXY_POOL.snapshot()
            print("      proxies: %s alive / %s total · last_lease_error=%s"
                  % (snap.get("alive"), snap.get("proxy_count"), snap.get("last_lease_error") or "-"))
        except Exception:
            pass


# ------------------------------------------------------------------ main
def main() -> int:
    ap = argparse.ArgumentParser(description="SH WEBLAB generation doctor")
    ap.add_argument("--region", default=os.environ.get("SH_REGION", "BD"))
    ap.add_argument("--full", action="store_true", help="also create ONE real account (with trace)")
    ap.add_argument("--no-proxy", action="store_true", help="ignore proxy lanes, use the direct IP")
    ap.add_argument("--json", action="store_true", help="write diag_report.json")
    args = ap.parse_args()

    print("=" * 66)
    print("  SH WEBLAB · V14 GENERATION DOCTOR")
    print("=" * 66)

    stage_env(args.region, not args.no_proxy)
    stage_proxies(not args.no_proxy)
    stage_hosts()
    stage_http(args.region, not args.no_proxy)
    if args.full:
        stage_full(args.region)

    print("\n=== SUMMARY ===")
    failed = [c for c in REPORT["checks"] if c["status"] == BAD]
    print("  checks: %d · failed: %d" % (len(REPORT["checks"]), len(failed)))
    if failed:
        print("  first failure: %s — %s" % (failed[0]["name"], failed[0]["detail"]))
        print("\n  what to do:")
        print("   · proxy lanes dead / none      -> put working 4G SOCKS5 lanes in proxies.txt")
        print("   · guest:register 403/429       -> that exit IP is burned, rotate the lane")
        print("   · DNS/TCP fails on every host  -> VPS network / firewall / DNS is the problem")
        print("   · everything PASS but --full    -> still fails: send this whole output")
        print("                                      (the reason line names the exact step)")
    else:
        print("  everything passed.")
    REPORT["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    if args.json:
        path = os.path.join(CURRENT_DIR, "diag_report.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(REPORT, f, ensure_ascii=False, indent=2)
        print("\n  report written: %s" % path)
    return 0 if REPORT["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
