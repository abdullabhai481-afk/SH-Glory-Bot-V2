"""Downloads the engine of one exact commit and runs it on this phone only (127.0.0.1)."""
import io
import json
import os
import secrets
import shutil
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import zipfile

PORT = 18080
_lock = threading.Lock()
_thread = None
_error = ""


def _fetch(home, repo, sha):
    marker = os.path.join(home, ".sha")
    if os.path.isfile(marker) and open(marker).read() == sha:
        return
    url = "https://codeload.github.com/%s/zip/%s" % (repo, sha)
    data = urllib.request.urlopen(url, timeout=60).read()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            parts = info.filename.split("/")
            # only the top-level .py files; the bots' data files next to them are kept
            if len(parts) == 2 and parts[1].endswith(".py"):
                with z.open(info) as src, open(os.path.join(home, parts[1]), "wb") as dst:
                    shutil.copyfileobj(src, dst)
    with open(marker, "w") as f:
        f.write(sha)


def _api_key(home):
    path = os.path.join(home, "api_key.txt")
    if not os.path.isfile(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    return open(path).read().strip()


def _serve(home):
    global _error
    try:
        import api_server
        api_server.main()
    except BaseException:
        _error = traceback.format_exc()[-1500:]


def start(files_dir, repo, sha):
    global _thread, _error, _home
    with _lock:
        if _thread is None or not _thread.is_alive():
            _error = ""
            home = os.path.join(files_dir, "engine")
            os.makedirs(home, exist_ok=True)
            _fetch(home, repo, sha)
            os.environ.update({
                "SH_API_HOST": "127.0.0.1",
                "SH_API_PORT": str(PORT),
                "SH_API_KEY": _api_key(home),
                "SH_API_REQUIRE_KEY": "1",
                "SH_API_OPEN_REGISTER": "0",
                "SH_API_USERNAME_AUTH": "0",
                # no background account generation before the user places an order
                "SH_STOCK_ENABLED": "0",
                "SH_STOCK_RETRY": "0",
            })
            os.chdir(home)
            if home not in sys.path:
                sys.path.insert(0, home)
            _thread = threading.Thread(target=_serve, args=(home,), daemon=True)
            _thread.start()
            _home = home
            threading.Thread(target=_expire_loop, daemon=True).start()
    for _ in range(60):
        if _error:
            return "ERROR\n" + _error
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/api/v1/health" % PORT, timeout=2).read()
            return "OK"
        except Exception:
            time.sleep(1)
    return "ERROR\nengine did not answer in 60 seconds"


# ---------------- orders: everything below talks only to the engine on this phone ----------------
ACTIVE = ("queued", "starting", "running")
_home = ""


def _call(method, path, body=None):
    req = urllib.request.Request(
        "http://127.0.0.1:%d/api/v1%s" % (PORT, path),
        data=None if body is None else json.dumps(body).encode(),
        method=method,
        headers={"X-API-Key": os.environ["SH_API_KEY"], "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read() or b'{"ok":false}')


def _until():
    try:
        with open(os.path.join(_home, "app_expiry.json")) as f:
            return json.load(f)
    except Exception:
        return {}


def _orders():
    return _call("GET", "/orders?status=all&limit=100").get("orders", [])


def active():
    return json.dumps([o["guild_id"] for o in _orders() if o.get("status") in ACTIVE])


def dashboard():
    stats = {"joined": 0, "online": 0, "playing": 0, "uptime_seconds": 0, "guilds": {}}
    until = _until()
    out, counted = [], set()
    for o in _orders():
        guild = o.get("guild") or {}
        stats["guilds"][o["guild_id"]] = guild
        if o.get("status") == "error":
            continue
        o.update(info=None, bots_detail=[], logs=[])
        if o.get("status") in ACTIVE:
            one = _call("GET", "/orders/%s" % o["id"]).get("order", {})
            for b in one.get("bots_detail", []):
                st = str(b.get("status", "")).upper()
                if b.get("uid") not in counted:
                    counted.add(b.get("uid"))
                    stats["online"] += any(x in st for x in ("ONLINE", "IN_MATCH", "SEARCHING", "IN_TEAM", "JOINING", "CONNECTING"))
                    stats["playing"] += st in ("IN_MATCH", "SEARCHING")
                    stats["joined"] += bool(b.get("in_guild"))
                o["bots_detail"].append(b)
            o["logs"] = one.get("logs", [])[-8:]
            stats["uptime_seconds"] = max(stats["uptime_seconds"], o.get("age_seconds", 0))
        o["daily"] = {"gained": guild.get("glory_gained", 0), "limit": 0, "done": False}
        o["until"] = until.get(str(o["id"]), 0)
        out.append(o)
    now = int(time.time())
    series = [{"t": now - (23 - i) * 1800, "v": 0} for i in range(24)]
    return json.dumps({"ok": True, "time": now, "stats": stats, "orders": out, "series": series})


def create(order_json):
    o = json.loads(order_json)
    res = _call("POST", "/orders", {k: o[k] for k in ("guild_id", "region", "mode", "bots")})
    if res.get("ok"):
        until = _until()
        until[str(res["order"]["id"])] = int(time.time()) + int(o["hours"]) * 3600
        with open(os.path.join(_home, "app_expiry.json"), "w") as f:
            json.dump(until, f)
    return json.dumps({"ok": bool(res.get("ok")), "message": res.get("message", "")})


def stop(order_id):
    res = _call("POST", "/orders/%d/stop" % int(order_id), {})
    return json.dumps({"ok": bool(res.get("ok")), "message": res.get("message", "")})


def _expire_loop():
    while True:
        time.sleep(30)
        try:
            until = _until()
            for o in _orders():
                if o.get("status") in ACTIVE and 0 < until.get(str(o["id"]), 0) <= time.time():
                    stop(o["id"])
        except Exception:
            traceback.print_exc()
