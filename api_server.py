# -*- coding: utf-8 -*-
# ==============================================================================
#  SH WEBLAB — HTTP API SERVER (multi-user · realtime · guild-reuse)
# ==============================================================================
#  Run:   python api_server.py
#  Env:   SH_API_HOST (default 0.0.0.0)  SH_API_PORT (default 8080)
#         SH_API_KEY  (admin key, or put it in api_key.txt next to this file)
#         SH_API_REQUIRE_KEY=1  -> every call needs a key (register first)
#         SH_API_OPEN_REGISTER=0 -> disable public /users/register
#
#  Identity:  X-API-Key / Authorization: Bearer <key>  -> registered user
#             or username (X-Username / ?username= / body.username)
#             or the admin key (sees every user's data)
#
#  Every user only ever sees their OWN orders / bots / stats / logs.
# ==============================================================================

import asyncio
import hmac
import json
import os
import time
from typing import Any, Dict, List, Optional

from aiohttp import web

import app
import br_engine
import sh_weblab as core
import user_store
import realtime
import bot_stock as BOT_STOCK
import store

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
VERSION = "3.5.0"   # V18
SERVICE = "SH WEBLAB API"

DEFAULT_HOST = os.environ.get("SH_API_HOST", "0.0.0.0")
DEFAULT_PORT = int(os.environ.get("SH_API_PORT") or os.environ.get("PORT") or 8080)

REGION_CODES = [code for code, _ in core.REGIONS]
REGION_NAMES = {str(name).strip().upper(): code for code, name in core.REGIONS}


def _env_flag(name: str, default: str = "0") -> bool:
    return str(os.environ.get(name, default)).strip().lower() in ("1", "true", "yes", "on")


REQUIRE_KEY = _env_flag("SH_API_REQUIRE_KEY", "0")
OPEN_REGISTER = _env_flag("SH_API_OPEN_REGISTER", "1")


def _load_api_key() -> str:
    key = (os.environ.get("SH_API_KEY") or "").strip()
    if key:
        return key
    p = os.path.join(CURRENT_DIR, "api_key.txt")
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                return f.read().strip()
        except Exception:
            pass
    return ""


API_KEY = _load_api_key()

PUBLIC_PATHS = {
    "/",
    "/api/v1/health",
    "/api/v1/regions",
    "/api/v1/users/register",
    "/api/v1/users/login",
}


# ------------------------- HELPERS -------------------------
def _dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def _json(data: Any, status: int = 200) -> web.Response:
    return web.json_response(data, status=status, dumps=_dumps)


def _cors() -> Dict[str, str]:
    return {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type, X-API-Key, Authorization, X-Username",
        "Access-Control-Max-Age": "86400",
    }


def _num(v: Any, default: int = 0) -> int:
    try:
        return int(v)
    except Exception:
        return default


def _normalize_region_or_none(region: Any) -> Optional[str]:
    code = str(region or "").strip().upper()
    if not code:
        return None
    if code == "EU":
        code = "EUROPE"
    if code in REGION_CODES:
        return code
    if code in REGION_NAMES:
        return REGION_NAMES[code]
    return None


async def _read_body(request: web.Request) -> Dict[str, Any]:
    if request.method == "GET":
        return dict(request.query)
    try:
        data = await request.json()
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    try:
        post = await request.post()
        if post:
            return dict(post)
    except Exception:
        pass
    return {}


def _extract_key(request: web.Request) -> str:
    got = (request.headers.get("X-API-Key") or "").strip()
    if not got:
        auth = (request.headers.get("Authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            got = auth[7:].strip()
    if not got:
        got = (request.query.get("key") or "").strip()
    return got


def _extract_username(request: web.Request, body: Optional[dict] = None) -> str:
    u = (request.headers.get("X-Username") or "").strip()
    if not u:
        u = str(request.query.get("username") or "").strip()
    if not u and isinstance(body, dict):
        u = str(body.get("username") or body.get("user") or "").strip()
    return u


ALLOW_USERNAME_AUTH = _env_flag("SH_API_USERNAME_AUTH", "1")


def _username_auth_ok(rec: Optional[dict]) -> bool:
    """Username-only auth is a convenience for open-mode accounts.

    An admin account that has a password set can NEVER be entered by username
    alone (that would hand admin rights to anyone who knows the name).
    """
    if not rec:
        return False
    if rec.get("active", True) is False:
        return False
    if user_store.is_admin(rec) and rec.get("password_hash"):
        return False
    if rec.get("password_hash") and not ALLOW_USERNAME_AUTH:
        return False
    return True


def _ident_from_rec(rec: dict) -> Dict[str, Any]:
    is_adm = user_store.is_admin(rec)
    return {"username": rec["username"], "admin": is_adm, "role": "admin" if is_adm else "user"}


def _resolve_ident(request: web.Request, body: Optional[dict] = None) -> Optional[Dict[str, Any]]:
    key = _extract_key(request)
    if key:
        if API_KEY and hmac.compare_digest(key, API_KEY):
            return {"username": "admin", "admin": True, "role": "admin", "master": True}
        rec = user_store.by_key(key)
        if rec:
            user_store.touch(rec["username"])
            return _ident_from_rec(rec)
        return None
    uname = _extract_username(request, body)
    if uname:
        rec = user_store.get(uname) or user_store.ensure(uname)
        if _username_auth_ok(rec):
            return _ident_from_rec(rec)
        return None
    if not API_KEY and not REQUIRE_KEY:
        return {"username": "public", "admin": False, "role": "user"}
    return None


def _ident(request: web.Request, body: Optional[dict] = None) -> Optional[Dict[str, Any]]:
    ident = request.get("ident")
    if ident:
        return ident
    ident = _resolve_ident(request, body)
    if ident:
        request["ident"] = ident
    return ident


def _unauth() -> web.Response:
    return _json({
        "ok": False,
        "error": "unauthorized",
        "message": "Send X-API-Key: <key> (register at POST /api/v1/users/register) "
                   "or X-Username / username",
    }, 401)


# ------------------------- VIEW BUILDERS -------------------------
def _guild_stats_safe(guild_id: str) -> dict:
    try:
        gs = core._guild_stats(guild_id)
    except Exception:
        gs = {}
    cap = _num(gs.get("capacity"), 55)
    mem = _num(gs.get("members"))
    return {
        "members": mem,
        "capacity": cap,
        "free_slots": max(0, cap - mem),
        "total_glory": _num(gs.get("total")),
        "glory_gained": _num(gs.get("gained")),
    }


def _bots_view(order: dict) -> List[dict]:
    try:
        clan_state = core._read_clan_state()
    except Exception:
        clan_state = set()
    try:
        hist = app._load_clan_history()
    except Exception:
        hist = {}
    cid = str(order.get("guild_id") or "")
    mg = ((hist.get(cid, {}) or {}).get("member_glory", {}) or {})
    rows: List[dict] = []
    for a in order.get("accounts") or []:
        if not isinstance(a, dict):
            continue
        uid = str(a.get("uid") or "")
        aid = str(a.get("account_id") or uid)
        rec = {}
        try:
            rec = app.bot_state.get_account(uid) or app.bot_state.get_account(aid) or {}
        except Exception:
            rec = {}
        rows.append({
            "uid": uid,
            "account_id": aid,
            "nickname": str(a.get("nickname") or rec.get("nickname") or ""),
            "status": str(rec.get("status") or "UNKNOWN"),
            "matches": _num(rec.get("matches")),
            "in_guild": bool(uid in clan_state or aid in clan_state or uid in mg or aid in mg),
        })
    return rows


def _order_queue(order: dict) -> dict:
    """Queue info for an order: bots ahead + pending + generation rate."""
    try:
        q = core.order_queue_info(order.get("id"))
    except Exception:
        q = {"ahead": 0, "pending_bots": 0, "per_min": 0}
    q["reason"] = order.get("queue_reason", "") or ""
    return q


def _order_view(order: dict, detail: bool = False) -> dict:
    accounts = order.get("accounts") or []
    gid = str(order.get("guild_id") or "")
    out: Dict[str, Any] = {
        "id": order.get("id"),
        "owner": order.get("owner", "") or "",
        "region": order.get("region"),
        "guild_id": gid,
        "mode": order.get("mode"),
        "team_size": order.get("team_size"),
        "requested_bots": order.get("requested_bots"),
        "auto_fill": bool(order.get("auto_fill")),
        "bots": _num(order.get("bots"), len(accounts)),
        "target_bots": _num(order.get("target_bots")),
        "status": order.get("status"),
        "client_id": order.get("client_id", "") or "",
        "reused": bool(order.get("reused")),
        "revived": bool(order.get("revived")),
        "shared_from": order.get("shared_from"),
        "created_at": order.get("created_at"),
        "started_at": order.get("started_at"),
        "last_match_at": order.get("last_match_at"),
        "matches": _num(order.get("matches")),
        "restarts": _num(order.get("restarts")),
        "age_seconds": max(0, int(time.time() - float(order.get("created_at") or time.time()))),
        "error": order.get("error", "") or "",
        "queue": _order_queue(order),
        "guild": _guild_stats_safe(gid) if gid else {},
    }
    if detail:
        out["bots_detail"] = _bots_view(order)
        try:
            oid_tag = f"#{order.get('id')} "
            out["logs"] = [ln for ln in list(core._STATE["log"]) if oid_tag in ln][-15:]
        except Exception:
            out["logs"] = []
    return out


def _guild_exists(info: dict, cid: str) -> bool:
    if not isinstance(info, dict) or not info:
        return False
    if not info.get("sync_ok"):
        return False
    if _num(info.get("member_count")) > 0:
        return True
    name = str(info.get("clan_name") or "").strip()
    return bool(name) and name != f"Guild {cid}"


def _guild_view(info: dict, guild_id: str, region: str) -> Dict[str, Any]:
    cap = _num(info.get("capacity"), 55)
    mem = _num(info.get("member_count"))
    return {
        "guild_id": str(info.get("clan_id") or guild_id),
        "name": str(info.get("clan_name") or f"Guild {guild_id}"),
        "region": str(info.get("region") or region),
        "level": _num(info.get("level"), 1),
        "members": mem,
        "capacity": cap,
        "free_slots": max(0, cap - mem),
        "total_glory": _num(info.get("total_glory")),
        "weekly_glory": _num(info.get("weekly_glory")),
        "captain_uid": _num(info.get("captain_uid")),
        "slogan": str(info.get("slogan") or ""),
        "honor_points": _num(info.get("honor_points")),
    }


async def _guild_check_payload(guild_id: str, region: str, refresh: bool = False) -> Dict[str, Any]:
    code = _normalize_region_or_none(region) or core._normalize_region(region)
    info = await app.fetch_clan_info_live(guild_id, region=code, force=bool(refresh))
    exists = _guild_exists(info, guild_id)
    out: Dict[str, Any] = {
        "ok": True,
        "guild_id": guild_id,
        "region": code,
        "exists": bool(exists),
        "checked_at": int(time.time()),
    }
    out["guild"] = _guild_view(info, guild_id, code) if exists else None
    try:
        out["bots"] = core._guild_bots_summary(guild_id)
    except Exception:
        out["bots"] = {"has_bots": False, "saved_bots": 0, "live_bots": 0, "active_orders": 0}
    return out


# ------------------------- USER SCOPING -------------------------
def _owns(ident: Dict[str, Any], order: dict) -> bool:
    if ident.get("admin"):
        return True
    owner = str(order.get("owner") or "")
    uname = str(ident.get("username") or "")
    if owner:
        return owner == uname
    return uname == "public"


def _user_orders(ident: Dict[str, Any]) -> List[dict]:
    return [o for o in core._STATE["orders"] if _owns(ident, o)]


def _unique_uids(orders: List[dict]) -> List[str]:
    seen, out = set(), []
    for o in orders:
        for a in (o.get("accounts") or []):
            if not isinstance(a, dict):
                continue
            uid = str(a.get("uid") or "")
            if uid and uid not in seen:
                seen.add(uid)
                out.append(uid)
    return out


def _bot_rows(uids: List[str], limit: Optional[int] = None) -> List[dict]:
    rows: List[dict] = []
    src = uids if limit is None else uids[:max(0, int(limit))]
    for uid in src:
        rec = app.bot_state.get_account(uid) or {}
        st = str(rec.get("status") or "UNKNOWN")
        rows.append({
            "uid": uid,
            "account_id": str(rec.get("account_id") or uid),
            "nickname": str(rec.get("nickname") or ""),
            "group_id": str(rec.get("group_id") or ""),
            "guild_id": str(rec.get("clan_id") or ""),
            "region": str(rec.get("region") or ""),
            "status": st,
            "online": st not in ("OFFLINE", "ERROR", "PAUSED", "UNKNOWN"),
            "playing": int(rec.get("active_matches", 0) or 0) > 0 or st in ("IN_MATCH", "SEARCHING"),
            "matches": _num(rec.get("matches")),
            "active_matches": _num(rec.get("active_matches")),
            "last_match_time": str(rec.get("last_match_time") or ""),
            "level": _num(rec.get("level"), 1),
        })
    return rows


def _guild_summary(gid: str) -> dict:
    """Guild info from the local cache (never blocks on a live fetch)."""
    try:
        gs = core._guild_stats(gid)
    except Exception:
        gs = {}
    cap = _num(gs.get("capacity"), 55)
    mem = _num(gs.get("members"))
    return {
        "guild_id": str(gid),
        "name": str(gs.get("name") or f"Guild {gid}"),
        "level": _num(gs.get("level"), 1),
        "members": mem,
        "capacity": cap,
        "free_slots": max(0, cap - mem),
        "total_glory": _num(gs.get("total")),
        "weekly_glory": _num(gs.get("weekly_glory")),
        "glory_gained": _num(gs.get("gained")),
        "matches": _num(gs.get("matches")),
        "sync_ok": bool(gs.get("sync_ok")),
        "updated_at": _num(gs.get("updated_at")),
    }


def _user_guilds(ident: Dict[str, Any], active_only: bool = False) -> Dict[str, dict]:
    """Every guild this identity has ever ordered on, deduplicated & summed."""
    guilds: Dict[str, dict] = {}
    for o in _user_orders(ident):
        gid = str(o.get("guild_id") or "")
        if not gid:
            continue
        rec = guilds.get(gid)
        if rec is None:
            rec = {"guild_id": gid, "region": o.get("region") or "BD", "owners": [],
                   "orders": [], "active_orders": 0, "bots": 0}
            guilds[gid] = rec
        if o.get("status") in ("queued", "starting", "running"):
            rec["active_orders"] += 1
        ow = str(o.get("owner") or "")
        if ow and ow not in rec["owners"]:
            rec["owners"].append(ow)
        rec["orders"].append(o)
    out: Dict[str, dict] = {}
    for gid, rec in guilds.items():
        if active_only and rec["active_orders"] <= 0:
            continue
        uids = _unique_uids(rec["orders"])
        info = _guild_summary(gid)
        info.update({
            "region": rec["region"],
            "owners": rec["owners"],
            "bots": len(uids),
            "live_bots": sum(
                1 for u in uids
                if (app.bot_state.account_workers.get(u) is not None
                    and not app.bot_state.account_workers.get(u).done())
            ),
            "orders_total": len(rec["orders"]),
            "active_orders": rec["active_orders"],
            "last_order_id": max((_num(o.get("id")) for o in rec["orders"]), default=0),
            "created_at": min((float(o.get("created_at") or 0) for o in rec["orders"]), default=0),
        })
        out[gid] = info
    return out


def _user_stats(ident: Dict[str, Any]) -> Dict[str, Any]:
    orders = _user_orders(ident)
    active = [o for o in orders if o.get("status") in ("queued", "starting", "running")]
    guilds = _user_guilds(ident)
    uids = _unique_uids(orders)
    online = 0
    playing = 0
    acct_matches = 0
    for uid in uids:
        rec = app.bot_state.get_account(uid) or {}
        if not rec:
            continue
        st = str(rec.get("status", "")).upper()
        if not rec.get("is_paused") and any(k in st for k in ("ONLINE", "IN_MATCH", "SEARCHING", "IN_TEAM", "JOINING", "CONNECTING")):
            online += 1
        if int(rec.get("active_matches", 0) or 0) > 0 or st in ("IN_MATCH", "SEARCHING"):
            playing += 1
        acct_matches += _num(rec.get("matches"))
    order_matches = sum(_num(o.get("matches")) for o in orders)
    return {
        "username": ident.get("username"),
        "role": ident.get("role", "admin" if ident.get("admin") else "user"),
        "admin": bool(ident.get("admin")),
        "orders_total": len(orders),
        "active_orders": len(active),
        "guilds_total": len(guilds),
        "guilds_active": sum(1 for g in guilds.values() if g.get("active_orders", 0) > 0),
        "bots": len(uids),
        "online": online,
        "playing": playing,
        "matches": order_matches if order_matches else acct_matches,
        "matches_orders": order_matches,
        "matches_bots": acct_matches,
        "glory_gained": sum(g.get("glory_gained", 0) for g in guilds.values()),
        "guild_total_glory": sum(g.get("total_glory", 0) for g in guilds.values()),
        # full list: GET /api/v1/guilds (paginated).  Snapshot stays small.
        "guilds": dict(list(guilds.items())[:200]),
        "guilds_truncated": len(guilds) > 200,
        "order_slots": {"used": len(core.active_orders()), "total": core.MAX_ORDER_SLOTS,
                        "mine": len(active)},
    }


def _snapshot(ident: Dict[str, Any]) -> Dict[str, Any]:
    orders = _user_orders(ident)
    orders.sort(key=lambda o: _num(o.get("id")), reverse=True)
    return {
        "ok": True,
        "username": ident.get("username"),
        "role": ident.get("role", "admin" if ident.get("admin") else "user"),
        "admin": bool(ident.get("admin")),
        "time": int(time.time()),
        "stats": _user_stats(ident),
        "guilds": list(_user_guilds(ident).values())[:200],
        "orders": [_order_view(o) for o in orders[:100]],
        "stock": _stock_safe(),
        "realtime": realtime.BUS.stats(),
    }


# ------------------------- MIDDLEWARE -------------------------
@web.middleware
async def _middleware(request: web.Request, handler):
    if request.method == "OPTIONS":
        return web.Response(status=204, headers=_cors())

    if request.path.startswith("/api/"):
        request["ident"] = _resolve_ident(request)
        if request.path not in PUBLIC_PATHS and request["ident"] is None and REQUIRE_KEY:
            resp = _unauth()
            for k, v in _cors().items():
                resp.headers[k] = v
            return resp

    try:
        resp = await handler(request)
    except web.HTTPException:
        raise
    except Exception as e:
        return _json({"ok": False, "error": "server_error", "message": str(e)}, 500)

    if isinstance(resp, web.Response):
        for k, v in _cors().items():
            resp.headers[k] = v
    return resp


# ------------------------- HANDLERS -------------------------
async def api_root(request: web.Request) -> web.Response:
    return _json({
        "ok": True,
        "service": SERVICE,
        "version": VERSION,
        "docs": "API_DOCS.md",
        "endpoints": [
            "POST /api/v1/users/register",
            "POST /api/v1/users/login",
            "GET  /api/v1/me",
            "POST /api/v1/me/key",
            "GET  /api/v1/snapshot",
            "GET  /api/v1/health",
            "GET  /api/v1/regions",
            "POST /api/v1/orders",
            "GET  /api/v1/orders",
            "GET  /api/v1/orders/{id}",
            "POST /api/v1/orders/{id}/stop",
            "GET  /api/v1/orders/{id}/wait",
            "GET  /api/v1/guild/{guild_id}?region=BD",
            "POST /api/v1/guild/check",
            "GET  /api/v1/guilds   (my guilds)",
            "GET  /api/v1/guilds/{guild_id}  (guild detail: info + bots + orders)",
            "GET  /api/v1/accounting (per-user accurate accounting)",
            "GET  /api/v1/stock   (bot stock: available/joined/failed + names)",
            "GET  /api/v1/admin/stock  (admin: full stock snapshot)",
            "GET  /api/v1/stats",
            "GET  /api/v1/logs",
            "GET  /api/v1/stream   (SSE realtime)",
            "GET  /api/v1/ws       (WebSocket realtime)",
            "GET  /api/v1/admin/overview   (admin)",
            "GET  /api/v1/admin/users      (admin)",
            "POST /api/v1/admin/users      (admin: create user with role)",
            "GET  /api/v1/admin/users/{username}  (admin: full user data)",
            "POST /api/v1/admin/users/{username}  (admin: active/role/password/key)",
            "DELETE /api/v1/admin/users/{username} (admin)",
            "GET  /api/v1/admin/orders     (admin)",
            "GET  /api/v1/admin/guilds     (admin)",
            "GET  /api/v1/admin/pairing            (admin: saved squad pairings)",
            "POST /api/v1/admin/pairing            (admin: who plays with whom + apply)",
            "GET  /api/v1/admin/pairing/{guild_id} (admin: pairing + bots)",
            "POST /api/v1/admin/pairing/{guild_id}/apply (admin: re-apply saved pairing)",
            "DELETE /api/v1/admin/pairing/{guild_id}     (admin: forget pairing)",
            "POST /api/v1/admin/stock/reclaim      (admin: unassigned bots -> stock)",
            "POST /api/v1/admin/stock/fill         (admin: build N stock bots now)",
        ],
    })


async def api_health(request: web.Request) -> web.Response:
    active = len(core.active_orders())
    return _json({
        "ok": True,
        "service": SERVICE,
        "version": VERSION,
        "uptime_seconds": max(1, int(time.time() - core._STATE["started_at"])),
        "time": int(time.time()),
        "auth_required": bool(API_KEY) or REQUIRE_KEY,
        "users": len(user_store.list_users()),
        "realtime": realtime.BUS.stats(),
        "order_slots": {"used": active, "total": core.MAX_ORDER_SLOTS},
        "scheduler": _scheduler_safe(),
        "bypass": _bypass_brief(),
        "gen_errors": _gen_errors_safe(),
    })


async def api_regions(request: web.Request) -> web.Response:
    modes = [{"name": name, "team_size": size} for name, size in core.MODES.values()]
    return _json({
        "ok": True,
        "regions": [{"code": code, "name": name} for code, name in core.REGIONS],
        "modes": modes,
        "limits": {
            "max_bots_per_order": core.MAX_BOTS_PER_ORDER,
            "max_order_slots": core.MAX_ORDER_SLOTS,
        },
    })


# ---- users ----
async def api_user_register(request: web.Request) -> web.Response:
    if not OPEN_REGISTER and not (request.get("ident") or {}).get("admin"):
        return _json({"ok": False, "error": "register_disabled", "message": "Registration is disabled"}, 403)
    body = await _read_body(request)
    username = str(body.get("username") or body.get("user") or "").strip()
    password = str(body.get("password") or body.get("pass") or "")
    if not username:
        return _json({"ok": False, "error": "invalid_username", "message": "username is required"}, 400)
    try:
        rec = user_store.register(username, password)
    except ValueError as e:
        return _json({"ok": False, "error": "username_taken", "message": str(e)}, 409)
    return _json({
        "ok": True,
        "username": rec["username"],
        "role": rec.get("role", "user"),
        "api_key": rec["api_key"],
        "message": "Save this api_key — use it in X-API-Key for every call",
    }, 201)


async def api_user_login(request: web.Request) -> web.Response:
    body = await _read_body(request)
    username = str(body.get("username") or body.get("user") or "").strip()
    password = str(body.get("password") or body.get("pass") or "")
    rec = user_store.verify(username, password)
    if not rec:
        return _json({"ok": False, "error": "invalid_credentials", "message": "Wrong username or password"}, 401)
    return _json({
        "ok": True,
        "username": rec["username"],
        "role": "admin" if user_store.is_admin(rec) else "user",
        "admin": user_store.is_admin(rec),
        "api_key": rec["api_key"],
    })


async def api_me(request: web.Request) -> web.Response:
    ident = _ident(request)
    if not ident:
        return _unauth()
    rec = user_store.get(ident["username"]) or {}
    return _json({
        "ok": True,
        "username": ident["username"],
        "role": ident.get("role", "admin" if ident.get("admin") else "user"),
        "admin": bool(ident.get("admin")),
        "has_password": bool(rec.get("password_hash")),
        "created_at": rec.get("created_at"),
        "stats": _user_stats(ident),
    })


async def api_me_rotate_key(request: web.Request) -> web.Response:
    ident = _ident(request)
    if not ident:
        return _unauth()
    if ident.get("admin"):
        return _json({"ok": False, "error": "admin_key", "message": "Admin key cannot be rotated here"}, 400)
    rec = user_store.rotate_key(ident["username"])
    if not rec:
        return _json({"ok": False, "error": "not_found", "message": "User not found"}, 404)
    return _json({"ok": True, "username": rec["username"], "api_key": rec["api_key"]})


def _require_admin(request: web.Request) -> Optional[web.Response]:
    ident = _ident(request)
    if not ident or not ident.get("admin"):
        return _json({"ok": False, "error": "forbidden", "message": "Admin role required"}, 403)
    return None


async def api_admin_users(request: web.Request) -> web.Response:
    _deny = _require_admin(request)
    if _deny is not None:
        return _deny
    users = user_store.list_users_full()
    return _json({"ok": True, "count": len(users), "users": users})


async def api_admin_create_user(request: web.Request) -> web.Response:
    """Admin: create a user with an explicit role (user / admin)."""
    _deny = _require_admin(request)
    if _deny is not None:
        return _deny
    body = await _read_body(request)
    username = str(body.get("username") or body.get("user") or "").strip()
    password = str(body.get("password") or body.get("pass") or "")
    role = str(body.get("role") or "user").strip().lower()
    if not username:
        return _json({"ok": False, "error": "invalid_username", "message": "username is required"}, 400)
    if role not in user_store.VALID_ROLES:
        return _json({"ok": False, "error": "invalid_role",
                      "message": "role must be 'user' or 'admin'"}, 400)
    try:
        rec = user_store.register(username, password, role=role)
    except ValueError as e:
        return _json({"ok": False, "error": "username_taken", "message": str(e)}, 409)
    return _json({
        "ok": True,
        "username": rec["username"],
        "role": rec.get("role", "user"),
        "api_key": rec["api_key"],
    }, 201)


async def api_admin_user_detail(request: web.Request) -> web.Response:
    """Admin: everything about one user (stats + orders + guilds + logs)."""
    _deny = _require_admin(request)
    if _deny is not None:
        return _deny
    username = user_store.clean_username(request.match_info.get("username"))
    rec = user_store.get(username)
    if not rec:
        return _json({"ok": False, "error": "not_found", "message": "User not found"}, 404)
    # admin=False so _owns() scopes strictly to this username (not to all users)
    ident = {"username": rec["username"], "admin": False,
             "role": "admin" if user_store.is_admin(rec) else "user"}
    orders = [o for o in core._STATE["orders"] if str(o.get("owner") or "") == rec["username"]]
    orders.sort(key=lambda o: _num(o.get("id")), reverse=True)
    logs = [ln for ln in list(core._STATE["log"]) if any(f"#{o.get('id')} " in ln for o in orders[:50])][-30:]
    return _json({
        "ok": True,
        "user": {
            "username": rec["username"],
            "role": rec.get("role", "user"),
            "active": bool(rec.get("active", True)),
            "created_at": rec.get("created_at"),
            "last_seen": rec.get("last_seen", 0),
            "has_password": bool(rec.get("password_hash")),
            "api_key": rec.get("api_key"),
        },
        "stats": _user_stats(ident),
        "guilds": list(_user_guilds(ident).values()),
        "orders": [_order_view(o, detail=(i < 20)) for i, o in enumerate(orders[:200])],
        "logs": logs,
    })


async def api_admin_user_action(request: web.Request) -> web.Response:
    """Admin: active on/off, role change, key rotate, password reset."""
    _deny = _require_admin(request)
    if _deny is not None:
        return _deny
    username = request.match_info.get("username")
    body = await _read_body(request)
    rec = None
    if "role" in body:
        role = str(body.get("role") or "").strip().lower()
        if role not in user_store.VALID_ROLES:
            return _json({"ok": False, "error": "invalid_role",
                          "message": "role must be 'user' or 'admin'"}, 400)
        rec = user_store.set_role(username, role)
    if "active" in body:
        rec = user_store.set_active(username, str(body.get("active")).strip().lower() in ("1", "true", "yes", "on"))
    if "password" in body:
        rec = user_store.set_password(username, str(body.get("password") or ""))
    if "rotate_key" in body and str(body.get("rotate_key")).strip().lower() in ("1", "true", "yes", "on"):
        rec = user_store.rotate_key(username)
    if rec is None and not any(k in body for k in ("role", "active", "password", "rotate_key")):
        rec = user_store.rotate_key(username)
    if not rec:
        return _json({"ok": False, "error": "not_found", "message": "User not found"}, 404)
    return _json({
        "ok": True,
        "username": rec["username"],
        "role": rec.get("role", "user"),
        "active": bool(rec.get("active", True)),
        "api_key": rec.get("api_key"),
    })


async def api_admin_delete_user(request: web.Request) -> web.Response:
    _deny = _require_admin(request)
    if _deny is not None:
        return _deny
    username = request.match_info.get("username")
    ok = user_store.delete_user(username)
    if not ok:
        return _json({"ok": False, "error": "not_found", "message": "User not found"}, 404)
    return _json({"ok": True, "deleted": user_store.clean_username(username)})


async def api_admin_orders(request: web.Request) -> web.Response:
    """Admin: every order from every user."""
    _deny = _require_admin(request)
    if _deny is not None:
        return _deny
    owner = str(request.query.get("owner") or "").strip().lower()
    status = str(request.query.get("status") or "all").strip().lower()
    limit = max(1, min(_num(request.query.get("limit"), 200), 2000))
    orders = list(core._STATE["orders"])
    if owner:
        orders = [o for o in orders if str(o.get("owner") or "").lower() == owner]
    if status in ("active", "running"):
        orders = [o for o in orders if o.get("status") in ("queued", "starting", "running")]
    elif status not in ("all", ""):
        orders = [o for o in orders if str(o.get("status")) == status]
    orders.sort(key=lambda o: _num(o.get("id")), reverse=True)
    orders = orders[:limit]
    return _json({"ok": True, "count": len(orders), "orders": [_order_view(o) for o in orders]})


async def api_admin_guilds(request: web.Request) -> web.Response:
    """Admin: every guild with owner + live numbers."""
    _deny = _require_admin(request)
    if _deny is not None:
        return _deny
    owner = str(request.query.get("owner") or "").strip().lower()
    active_only = str(request.query.get("active") or "").strip().lower() in ("1", "true", "yes")
    ident = {"username": "admin", "admin": True, "role": "admin"}
    guilds = {}
    for o in core._STATE["orders"]:
        gid = str(o.get("guild_id") or "")
        if not gid:
            continue
        ow = str(o.get("owner") or "")
        if owner and ow != owner:
            continue
        rec = guilds.get(gid)
        if rec is None:
            rec = {"guild_id": gid, "region": o.get("region") or "BD", "owners": [],
                   "orders": [], "active_orders": 0}
            guilds[gid] = rec
        if o.get("status") in ("queued", "starting", "running"):
            rec["active_orders"] += 1
        if ow and ow not in rec["owners"]:
            rec["owners"].append(ow)
        rec["orders"].append(o)
    out = []
    for gid, rec in guilds.items():
        if active_only and rec["active_orders"] <= 0:
            continue
        uids = _unique_uids(rec["orders"])
        info = _guild_summary(gid)
        info.update({
            "region": rec["region"],
            "owners": rec["owners"],
            "bots": len(uids),
            "orders_total": len(rec["orders"]),
            "active_orders": rec["active_orders"],
            "last_order_id": max((_num(o.get("id")) for o in rec["orders"]), default=0),
        })
        out.append(info)
    out.sort(key=lambda g: (g.get("active_orders", 0), g.get("matches", 0)), reverse=True)
    limit = max(1, min(_num(request.query.get("limit"), 500), 5000))
    return _json({"ok": True, "count": len(out), "guilds": out[:limit]})


async def api_admin_overview(request: web.Request) -> web.Response:
    """Admin: whole-server overview (all users, orders, guilds, bots, matches, glory)."""
    _deny = _require_admin(request)
    if _deny is not None:
        return _deny
    ident = {"username": "admin", "admin": True, "role": "admin"}
    orders = list(core._STATE["orders"])
    active = [o for o in orders if o.get("status") in ("queued", "starting", "running")]
    guild_ids = {str(o.get("guild_id")) for o in orders if o.get("guild_id")}
    active_gids = {str(o.get("guild_id")) for o in active if o.get("guild_id")}
    owners = {}
    for o in orders:
        ow = str(o.get("owner") or "") or "(none)"
        owners[ow] = owners.get(ow, 0) + 1
    try:
        st = core._collect_stats()
    except Exception:
        st = {}
    return _json({
        "ok": True,
        "time": int(time.time()),
        "uptime_seconds": max(1, int(time.time() - core._STATE["started_at"])),
        "users": len(user_store.list_users()),
        "orders_total": len(orders),
        "active_orders": len(active),
        "orders_by_owner": owners,
        "guilds_total": len(guild_ids),
        "guilds_active": len(active_gids),
        "slots": {"used": len(active), "total": core.MAX_ORDER_SLOTS},
        "bots": _num(st.get("bots")),
        "online": _num(st.get("online")),
        "playing": _num(st.get("playing")),
        "joined": _num(st.get("joined")),
        "matches": _num(st.get("matches")),
        "glory_gained": _num(st.get("gained")),
        "guild_total_glory": _num(st.get("total_glory")),
        "stats": {
            "bots": _num(st.get("bots")), "online": _num(st.get("online")),
            "playing": _num(st.get("playing")), "joined": _num(st.get("joined")),
            "matches": _num(st.get("matches")), "glory_gained": _num(st.get("gained")),
        },
        "scheduler": _scheduler_safe(),
        "stock": _stock_safe(),
        "realtime": realtime.BUS.stats(),
    })


# ---- orders ----
def _parse_bots(body: Dict[str, Any]) -> Optional[int]:
    raw = None
    for key in ("bots", "bot_count", "botCount", "bot"):
        if key in body and body.get(key) not in (None, ""):
            raw = body.get(key)
            break
    if raw is None:
        return None
    try:
        n = int(raw)
    except Exception:
        raise ValueError("bots must be a number")
    if n < 1 or n > core.MAX_BOTS_PER_ORDER:
        raise ValueError(f"bots must be between 1 and {core.MAX_BOTS_PER_ORDER}")
    return n


def _parse_mode(body: Dict[str, Any]) -> tuple:
    mode = None
    for key in ("mode", "squad", "squad_mode", "squadMode"):
        if key in body and body.get(key) not in (None, ""):
            mode = body.get(key)
            break
    team_size = None
    for key in ("team_size", "teamSize", "squad_size", "squadSize"):
        if key in body and body.get(key) not in (None, ""):
            team_size = body.get(key)
            break

    if isinstance(mode, (int, str)) and not isinstance(mode, bool) and str(mode).strip() in ("1", "2", "3", "4"):
        n = int(str(mode).strip())
        if n == 4:
            mode, team_size = "SQUAD", 4
        else:
            mode = core.MODES[str(n)][0]
    if isinstance(mode, str) and mode.strip().upper() not in ("SQUAD", "SOLO", "DUO"):
        raise ValueError("mode must be SQUAD, SOLO or DUO")
    return core.resolve_mode(mode, team_size)


async def api_create_order(request: web.Request) -> web.Response:
    body = await _read_body(request)
    ident = _ident(request, body)
    if not ident:
        return _unauth()

    region_in = body.get("region")
    region = _normalize_region_or_none(region_in)
    if not region:
        return _json({
            "ok": False,
            "error": "invalid_region",
            "message": "region is required and must be one of the supported codes",
            "supported_regions": REGION_CODES,
        }, 400)

    guild_id = str(body.get("guild_id") or body.get("guildId") or body.get("clan_id") or "").strip()
    if not guild_id.isdigit():
        return _json({
            "ok": False,
            "error": "invalid_guild_id",
            "message": "guild_id is required and must be digits only",
        }, 400)

    try:
        mode_name, team_size = _parse_mode(body)
    except ValueError as e:
        return _json({"ok": False, "error": "invalid_mode", "message": str(e)}, 400)

    try:
        bots = _parse_bots(body)
    except ValueError as e:
        return _json({"ok": False, "error": "invalid_bots", "message": str(e)}, 400)

    auto_fill = body.get("auto_fill", body.get("autoFill"))
    if auto_fill is None:
        auto_fill = (bots is None)
    else:
        auto_fill = str(auto_fill).strip().lower() in ("1", "true", "yes", "on")

    client_id = str(body.get("client_id") or body.get("clientId") or "")

    # V12: bot name prefix (name_prefix) + squad pairing (teams) can be sent with the order
    name_prefix = (body.get("name_prefix") or body.get("namePrefix")
                   or body.get("bot_prefix") or body.get("botPrefix"))
    name_prefix = core.clean_name_prefix(name_prefix) or None
    auto_pair = body.get("auto_pair", body.get("autoPair"))
    teams = body.get("teams")
    if teams is None:
        for _k in ("team", "pairs", "groups", "squads", "pairing"):
            if body.get(_k) is not None:
                teams = body.get(_k)
                break

    # ---- guild existence check (API knows whether the guild really exists) ----
    skip_check = str(body.get("skip_guild_check") or body.get("force") or "").strip().lower() in ("1", "true", "yes")
    guild_payload = None
    if not skip_check:
        try:
            guild_payload = await _guild_check_payload(guild_id, region, refresh=True)
        except Exception:
            guild_payload = None
        if guild_payload is not None and not guild_payload.get("exists"):
            return _json({
                "ok": False,
                "error": "guild_not_found",
                "message": f"Guild {guild_id} was not found in region {region}",
                "guild_id": guild_id,
                "region": region,
            }, 404)

    if len(core.active_orders()) >= core.MAX_ORDER_SLOTS:
        return _json({
            "ok": False,
            "error": "slots_full",
            "message": f"All {core.MAX_ORDER_SLOTS} order slots are busy — wait or stop an order",
        }, 503)

    owner = ident["username"]
    if ident.get("admin") and body.get("owner"):
        owner = user_store.clean_username(body.get("owner")) or owner

    # V12: teams sent with the order -> saved as the guild's pairing right away,
    # the bots are then put into those teams automatically (auto_pair) at once.
    pairing_saved = None
    if teams is not None:
        try:
            pairing_saved = core.PAIRING.set_pairing(
                guild_id, teams, region=region, team_size=team_size
            )
        except ValueError as e:
            return _json({"ok": False, "error": "invalid_teams", "message": str(e)}, 400)

    try:
        order = core.create_order(
            region=region,
            guild_id=guild_id,
            mode=mode_name,
            team_size=team_size,
            requested_bots=bots,
            auto_fill=bool(auto_fill),
            client_id=client_id,
            owner=owner,
            name_prefix=name_prefix,
            auto_pair=auto_pair,
        )
    except RuntimeError as e:
        return _json({"ok": False, "error": "slots_full", "message": str(e)}, 503)

    reused = bool(order.get("reused"))
    revived = bool(order.get("revived"))
    msg = f"Order #{order.get('id')} queued"
    if reused:
        msg = f"Order #{order.get('id')} attached — guild {guild_id} already has bots, reusing them"
    elif revived:
        msg = f"Order #{order.get('id')} revived — bringing guild {guild_id}'s existing bots back online"

    out = {
        "ok": True,
        "message": msg,
        "reused": reused,
        "revived": revived,
        "order": _order_view(order),
        "guild": (guild_payload or {}).get("guild"),
    }
    if pairing_saved is not None:
        out["pairing"] = pairing_saved
    if name_prefix:
        out["name_prefix"] = name_prefix
    return _json(out, 201)


async def api_list_orders(request: web.Request) -> web.Response:
    ident = _ident(request)
    if not ident:
        return _unauth()
    status = str(request.query.get("status") or "all").strip().lower()
    limit = _num(request.query.get("limit"), 200)
    limit = max(1, min(limit, 2000))

    orders = _user_orders(ident)
    if status in ("active", "running"):
        orders = [o for o in orders if o.get("status") in ("queued", "starting", "running")]
    elif status not in ("all", ""):
        orders = [o for o in orders if str(o.get("status")) == status]

    orders.sort(key=lambda o: _num(o.get("id")), reverse=True)
    orders = orders[:limit]
    return _json({
        "ok": True,
        "username": ident["username"],
        "count": len(orders),
        "orders": [_order_view(o) for o in orders],
    })


async def api_get_order(request: web.Request) -> web.Response:
    ident = _ident(request)
    if not ident:
        return _unauth()
    order = core.find_order(request.match_info.get("id"))
    if not order or not _owns(ident, order):
        return _json({"ok": False, "error": "not_found", "message": "Order not found"}, 404)
    return _json({"ok": True, "order": _order_view(order, detail=True)})


async def api_stop_order(request: web.Request) -> web.Response:
    ident = _ident(request)
    if not ident:
        return _unauth()
    order = core.find_order(request.match_info.get("id"))
    if not order or not _owns(ident, order):
        return _json({"ok": False, "error": "not_found", "message": "Order not found"}, 404)
    if order.get("status") not in ("queued", "starting", "running"):
        return _json({
            "ok": True,
            "message": "Order is not active",
            "order": _order_view(order),
        })
    await core._stop_order(order)
    return _json({
        "ok": True,
        "message": f"Order #{order.get('id')} stopped",
        "order": _order_view(order),
    })


async def api_wait_order(request: web.Request) -> web.Response:
    """Long-poll: return as soon as this order changes (instant, no busy loop)."""
    ident = _ident(request)
    if not ident:
        return _unauth()
    order = core.find_order(request.match_info.get("id"))
    if not order or not _owns(ident, order):
        return _json({"ok": False, "error": "not_found", "message": "Order not found"}, 404)
    timeout = _num(request.query.get("timeout"), 25)
    timeout = max(1, min(timeout, 60))
    sid, q = realtime.BUS.subscribe(owners=None if ident.get("admin") else [ident["username"]])
    deadline = time.time() + timeout
    changed = False
    try:
        while time.time() < deadline:
            try:
                ev = await asyncio.wait_for(q.get(), timeout=max(0.1, deadline - time.time()))
            except asyncio.TimeoutError:
                break
            if str(ev.get("order_id")) == str(order.get("id")) or ev.get("type") in ("stats", "guild.updated"):
                changed = True
                break
    finally:
        realtime.BUS.unsubscribe(sid)
    return _json({"ok": True, "changed": changed, "order": _order_view(order, detail=True)})


# ---- guild ----
async def api_guild_by_id(request: web.Request) -> web.Response:
    guild_id = str(request.match_info.get("guild_id") or "").strip()
    if not guild_id.isdigit():
        return _json({"ok": False, "error": "invalid_guild_id", "message": "guild_id must be digits only"}, 400)
    region = request.query.get("region") or "BD"
    refresh = str(request.query.get("refresh") or "").strip().lower() in ("1", "true", "yes")
    payload = await _guild_check_payload(guild_id, region, refresh=refresh)
    return _json(payload)


async def api_guild_check(request: web.Request) -> web.Response:
    body = await _read_body(request)
    guild_id = str(body.get("guild_id") or body.get("guildId") or body.get("clan_id") or "").strip()
    if not guild_id.isdigit():
        return _json({"ok": False, "error": "invalid_guild_id", "message": "guild_id is required and must be digits only"}, 400)
    region = body.get("region") or "BD"
    refresh = str(body.get("refresh") or "").strip().lower() in ("1", "true", "yes")
    payload = await _guild_check_payload(guild_id, region, refresh=refresh)
    return _json(payload)


async def api_my_guilds(request: web.Request) -> web.Response:
    """Every guild of this user (or all guilds for admin) with live numbers."""
    ident = _ident(request)
    if not ident:
        return _unauth()
    active_only = str(request.query.get("active") or "").strip().lower() in ("1", "true", "yes")
    refresh = str(request.query.get("refresh") or "").strip().lower() in ("1", "true", "yes")
    limit = max(1, min(_num(request.query.get("limit"), 200), 2000))
    offset = max(0, _num(request.query.get("offset"), 0))
    guilds = list(_user_guilds(ident, active_only=active_only).values())
    guilds.sort(key=lambda g: (g.get("active_orders", 0), g.get("last_order_id", 0)), reverse=True)
    total = len(guilds)
    page = guilds[offset:offset + limit]
    if refresh:
        for g in page[:20]:
            try:
                await asyncio.wait_for(
                    app.fetch_clan_info_live(g["guild_id"], region=g.get("region") or "BD", force=True),
                    timeout=15.0,
                )
                g.update(_guild_summary(g["guild_id"]))
            except Exception:
                pass
    return _json({
        "ok": True,
        "username": ident["username"],
        "count": len(page),
        "total": total,
        "offset": offset,
        "limit": limit,
        "guilds": page,
    })


async def api_my_guild_detail(request: web.Request) -> web.Response:
    """One guild: live guild info + bots + orders + accounting for this user."""
    ident = _ident(request)
    if not ident:
        return _unauth()
    gid = str(request.match_info.get("guild_id") or "").strip()
    if not gid.isdigit():
        return _json({"ok": False, "error": "invalid_guild_id", "message": "guild_id must be digits only"}, 400)
    refresh = str(request.query.get("refresh") or "").strip().lower() in ("1", "true", "yes")
    region = _normalize_region_or_none(request.query.get("region")) or "BD"
    mine = _user_guilds(ident)
    rec = mine.get(gid)
    if rec is not None:
        region = rec.get("region") or region
    if refresh:
        try:
            await asyncio.wait_for(app.fetch_clan_info_live(gid, region=region, force=True), timeout=15.0)
        except Exception:
            pass
    check = await _guild_check_payload(gid, region, refresh=False)
    orders = [o for o in core._guild_orders(gid) if _owns(ident, o)]
    if rec is None and not ident.get("admin"):
        return _json({
            "ok": True,
            "guild_id": gid,
            "region": region,
            "exists": check.get("exists"),
            "guild": check.get("guild"),
            "bots": check.get("bots"),
            "owned": False,
            "accounting": None,
            "orders": [],
        })
    orders.sort(key=lambda o: _num(o.get("id")), reverse=True)
    uids = _unique_uids(orders)
    g = _guild_summary(gid)
    return _json({
        "ok": True,
        "guild_id": gid,
        "region": region,
        "exists": check.get("exists"),
        "guild": g,
        "live": check.get("guild"),
        "bots": _bot_rows(uids),
        "orders": [_order_view(o, detail=(i < 5)) for i, o in enumerate(orders[:100])],
        "owned": True,
        "accounting": {
            "bots": len(uids),
            "bot_rows_live": sum(1 for b in _bot_rows(uids) if b.get("online")),
            "matches": g.get("matches", 0),
            "glory_gained": g.get("glory_gained", 0),
            "total_glory": g.get("total_glory", 0),
            "weekly_glory": g.get("weekly_glory", 0),
            "active_orders": sum(1 for o in orders if o.get("status") in ("queued", "starting", "running")),
            "orders_total": len(orders),
        },
    })


async def api_accounting(request: web.Request) -> web.Response:
    """Accurate per-user accounting: bots, matches, glory, per guild."""
    ident = _ident(request)
    if not ident:
        return _unauth()
    st = _user_stats(ident)
    rows = []
    for gid, g in st.get("guilds", {}).items():
        rows.append({
            "guild_id": gid,
            "name": g.get("name"),
            "region": g.get("region"),
            "owners": g.get("owners"),
            "active_orders": g.get("active_orders", 0),
            "orders_total": g.get("orders_total", 0),
            "bots": g.get("bots", 0),
            "live_bots": g.get("live_bots", 0),
            "members": g.get("members", 0),
            "capacity": g.get("capacity", 55),
            "matches": g.get("matches", 0),
            "glory_gained": g.get("glory_gained", 0),
            "total_glory": g.get("total_glory", 0),
            "weekly_glory": g.get("weekly_glory", 0),
            "updated_at": g.get("updated_at", 0),
        })
    rows.sort(key=lambda r: (r["active_orders"], r["glory_gained"], r["matches"]), reverse=True)
    return _json({
        "ok": True,
        "username": ident["username"],
        "role": st.get("role"),
        "admin": st.get("admin"),
        "totals": {
            "orders_total": st.get("orders_total", 0),
            "active_orders": st.get("active_orders", 0),
            "guilds_total": st.get("guilds_total", 0),
            "guilds_active": st.get("guilds_active", 0),
            "bots": st.get("bots", 0),
            "online": st.get("online", 0),
            "playing": st.get("playing", 0),
            "matches": st.get("matches", 0),
            "glory_gained": st.get("glory_gained", 0),
            "guild_total_glory": st.get("guild_total_glory", 0),
        },
        "guilds_total": len(rows),
        "guilds": rows[:500],
    })


# ---- V13: bypass engine status (admin) ----
def _bypass_brief() -> dict:
    """Small summary for /api/v1/health (no admin key needed)."""
    try:
        import bypass_engine as _byp
        snap = _byp.PROXY_POOL.snapshot()
        return {
            "proxy_count": snap.get("proxy_count", 0),
            "ready": snap.get("ready", 0),
            "direct_fallback": snap.get("direct_fallback", True),
            "direct_cooldown": snap.get("direct_cooldown", 0.0),
            "direct_limited": snap.get("direct_limited", 0),
            "storm_paused": snap.get("storm", {}).get("paused_for", 0.0),
        }
    except Exception:
        return {}


def _bypass_safe() -> dict:
    try:
        import bypass_engine as _byp
        return _byp.snapshot()
    except Exception as e:
        return {"error": str(e)}


async def api_admin_bypass(request: web.Request) -> web.Response:
    """GET /api/v1/admin/bypass — proxy lanes, gates, storm brake, device pool."""
    _deny = _require_admin(request)
    if _deny is not None:
        return _deny
    return _json({"ok": True, "bypass": _bypass_safe()})


async def api_admin_bypass_reload(request: web.Request) -> web.Response:
    """POST /api/v1/admin/bypass/reload — re-read proxies.txt / SH_PROXIES."""
    _deny = _require_admin(request)
    if _deny is not None:
        return _deny
    body = await _read_body(request)
    extra = body.get("proxies")
    lines = None
    if isinstance(extra, list):
        lines = [str(x) for x in extra if str(x).strip()]
    elif isinstance(extra, str) and extra.strip():
        lines = [x.strip() for x in extra.split(",") if x.strip()]
    try:
        import bypass_engine as _byp
        n = _byp.init_proxies(extra_lines=lines, start_watchdog=True)
    except Exception as e:
        return _json({"ok": False, "error": "bypass_reload_failed", "message": str(e)}, 500)
    return _json({"ok": True, "proxy_count": n, "bypass": _bypass_safe()})


async def api_admin_bypass_check(request: web.Request) -> web.Response:
    """POST /api/v1/admin/bypass/check — health-check every proxy lane now."""
    _deny = _require_admin(request)
    if _deny is not None:
        return _deny
    try:
        import bypass_engine as _byp
        res = await asyncio.to_thread(_byp.PROXY_POOL.check_all)
    except Exception as e:
        return _json({"ok": False, "error": "bypass_check_failed", "message": str(e)}, 500)
    return _json({"ok": True, "check": res, "bypass": _bypass_safe()})


def _gen_errors_safe(n: int = 3) -> dict:
    """V14 — why the last generation attempts failed (panel + health)."""
    out: dict = {"scheduler": "", "steps": []}
    try:
        out["scheduler"] = str(core.SCHEDULER.last_error or "")[:200]
    except Exception:
        pass
    try:
        import guest_generator as _gg
        out["steps"] = _gg.last_errors(n)
    except Exception:
        pass
    return out


async def api_admin_gen_diag(request: web.Request) -> web.Response:
    """GET /api/v1/admin/gen/diag — what breaks bot generation, right now.

    `?quick=1` also tests DNS/TCP/TLS to the four Garena hosts (a few seconds).
    """
    _deny = _require_admin(request)
    if _deny is not None:
        return _deny
    out: dict = {"ok": True, "gen": _gen_errors_safe(10), "scheduler": _scheduler_safe()}
    try:
        import scheduler as _sch
        out["scheduler_errors"] = _sch.recent_errors(6)
    except Exception:
        out["scheduler_errors"] = []
    out["bypass"] = _bypass_safe()
    if str(request.query.get("quick", "0")).lower() in ("1", "true", "yes", "on"):
        try:
            import diag_gen
            out["hosts"] = await asyncio.to_thread(
                lambda: [diag_gen._tcp_tls(h, p) for _n, h, p in diag_gen.HOSTS]
            )
        except Exception as e:
            out["hosts_error"] = str(e)
    return _json(out)


def _scheduler_safe() -> dict:
    try:
        return core.scheduler_stats()
    except Exception:
        return {}


def _stock_safe() -> dict:
    try:
        return BOT_STOCK.quick_counts()
    except Exception:
        return {}


async def api_stock(request: web.Request) -> web.Response:
    """Bot stock accounting: available / joined / failed (separate buckets)."""
    ident = _ident(request)
    if not ident:
        return _unauth()
    try:
        limit = int(request.query.get("limit", "300"))
    except Exception:
        limit = 300
    limit = max(1, min(limit, 2000))
    try:
        snap = BOT_STOCK.snapshot(limit=limit)
    except Exception as e:
        return _json({"ok": False, "error": "stock_error", "message": str(e)}, 500)
    if not ident.get("admin"):
        snap = {
            "available": {"count": snap["available"]["count"], "names": snap["available"]["names"]},
            "joined": {"count": snap["joined"]["count"], "names": snap["joined"]["names"]},
            "failed": {k: snap["failed"].get(k) for k in ("count", "retrying", "dead", "names", "retry_names", "dead_names")},
            "daily": snap.get("daily"),
            "totals": snap.get("totals"),
            "config": {"daily_target": snap.get("config", {}).get("daily_target"),
                       "daily_min": snap.get("config", {}).get("daily_min")},
            "updated_at": snap.get("updated_at"),
        }
    return _json({"ok": True, "stock": snap})


async def api_admin_stock(request: web.Request) -> web.Response:
    ident = _ident(request)
    if not ident:
        return _unauth()
    if not ident.get("admin"):
        return _json({"ok": False, "error": "forbidden"}, 403)
    try:
        limit = int(request.query.get("limit", "500"))
    except Exception:
        limit = 500
    limit = max(1, min(limit, 5000))
    try:
        snap = BOT_STOCK.snapshot(limit=limit)
    except Exception as e:
        return _json({"ok": False, "error": "stock_error", "message": str(e)}, 500)
    return _json({"ok": True, "stock": snap, "realtime": realtime.BUS.stats()})


# ---- V12: squad pairing (admin) + stock actions (admin) ----
def _pairing_safe() -> dict:
    try:
        return {
            "count": len(core.PAIRING.list_pairings()),
            "guilds": core.PAIRING.list_pairings(),
        }
    except Exception:
        return {"count": 0, "guilds": []}


async def api_admin_pairing_list(request: web.Request) -> web.Response:
    """GET /api/v1/admin/pairing — every saved pairing."""
    _deny = _require_admin(request)
    if _deny is not None:
        return _deny
    _qg = str(request.query.get("guild_id") or request.query.get("guildId") or "").strip()
    if _qg:
        try:
            return _json({"ok": True, **core.pairing_view(_qg)})
        except Exception as e:
            return _json({"ok": False, "error": "pairing_error", "message": str(e)}, 500)
    return _json({"ok": True, **_pairing_safe()})


async def api_admin_pairing_set(request: web.Request) -> web.Response:
    """POST /api/v1/admin/pairing — set (and optionally apply) who plays with whom.

    body:
      {"guild_id": "1234567",
       "region": "BD",              (optional)
       "team_size": 4,              (optional)
       "teams": [["uid1","uid2"], {"name":"B","bots":["Rakib7K2Q","..."]}],
       "apply": true,               (default true -> rebuild squads now)
       "restart": true}             (default true -> relaunch bots immediately)
    Every bot token may be a uid, account_id or nickname (case-insensitive).
    """
    _deny = _require_admin(request)
    if _deny is not None:
        return _deny
    body = await _read_body(request)
    gid = str(body.get("guild_id") or body.get("guildId") or body.get("clan_id") or "").strip()
    if not gid:
        return _json({"ok": False, "error": "invalid_guild_id", "message": "guild_id is required"}, 400)
    teams = body.get("teams")
    if teams is None:
        for k in ("team", "pairs", "groups", "squads"):
            if body.get(k) is not None:
                teams = body.get(k)
                break
    if teams is None:
        return _json({
            "ok": False,
            "error": "missing_teams",
            "message": "teams is required: [['uid1','uid2'], ...] or [{'name':'A','bots':[...]}]",
        }, 400)
    region = body.get("region")
    team_size = body.get("team_size", body.get("teamSize"))
    apply_now = body.get("apply", body.get("apply_now", True))
    apply_now = str(apply_now).strip().lower() not in ("0", "false", "no", "off")
    restart = body.get("restart", True)
    restart = str(restart).strip().lower() not in ("0", "false", "no", "off")

    if not apply_now:
        try:
            rec = core.PAIRING.set_pairing(gid, teams, region=region, team_size=team_size)
        except ValueError as e:
            return _json({"ok": False, "error": "invalid_teams", "message": str(e)}, 400)
        return _json({"ok": True, "saved": True, "applied": False, "pairing": rec})

    try:
        res = await core.apply_pairing(gid, teams=teams, region=region,
                                       team_size=team_size, restart=restart)
    except Exception as e:
        return _json({"ok": False, "error": "pairing_apply_failed", "message": str(e)}, 500)
    if not res.get("ok"):
        code = 404 if res.get("error") == "no_bots" else 400
        return _json(res, code)
    res["saved"] = True
    return _json(res)


async def api_admin_pairing_get(request: web.Request) -> web.Response:
    """GET /api/v1/admin/pairing/{guild_id} — pairing + current bots of the guild."""
    _deny = _require_admin(request)
    if _deny is not None:
        return _deny
    gid = str(request.match_info.get("guild_id") or "").strip()
    try:
        return _json({"ok": True, **core.pairing_view(gid)})
    except Exception as e:
        return _json({"ok": False, "error": "pairing_error", "message": str(e)}, 500)


async def api_admin_pairing_apply(request: web.Request) -> web.Response:
    """POST /api/v1/admin/pairing/{guild_id}/apply — re-apply the saved pairing."""
    _deny = _require_admin(request)
    if _deny is not None:
        return _deny
    body = await _read_body(request)
    gid = str(request.match_info.get("guild_id") or body.get("guild_id") or "").strip()
    restart = body.get("restart", True)
    restart = str(restart).strip().lower() not in ("0", "false", "no", "off")
    try:
        res = await core.apply_pairing(gid, teams=None, restart=restart)
    except Exception as e:
        return _json({"ok": False, "error": "pairing_apply_failed", "message": str(e)}, 500)
    if not res.get("ok"):
        code = 404 if res.get("error") in ("no_pairing", "no_bots") else 400
        return _json(res, code)
    return _json(res)


async def api_admin_pairing_delete(request: web.Request) -> web.Response:
    """DELETE /api/v1/admin/pairing/{guild_id} — forget the guild's pairing."""
    _deny = _require_admin(request)
    if _deny is not None:
        return _deny
    gid = str(request.match_info.get("guild_id") or "").strip()
    removed = core.PAIRING.delete_pairing(gid)
    return _json({"ok": True, "guild_id": gid, "deleted": bool(removed)})


async def api_admin_stock_reclaim(request: web.Request) -> web.Response:
    """POST /api/v1/admin/stock/reclaim — every bot that is in NO guild -> stock."""
    _deny = _require_admin(request)
    if _deny is not None:
        return _deny
    body = await _read_body(request)
    dry = str(body.get("dry_run", body.get("dryRun", "0"))).strip().lower() in ("1", "true", "yes", "on")
    limit = body.get("limit")
    try:
        res = await asyncio.to_thread(BOT_STOCK.reclaim_unassigned, None, dry, limit)
    except Exception as e:
        return _json({"ok": False, "error": "reclaim_failed", "message": str(e)}, 500)
    return _json({"ok": True, "reclaim": res, "stock": _stock_safe()})


async def api_admin_stock_fill(request: web.Request) -> web.Response:
    """POST /api/v1/admin/stock/fill — force N stock bots to be built right now."""
    _deny = _require_admin(request)
    if _deny is not None:
        return _deny
    body = await _read_body(request)
    try:
        n = int(body.get("count", body.get("n", 10)) or 10)
    except Exception:
        n = 10
    n = max(1, min(n, 500))
    try:
        started = await BOT_STOCK.fill_now(n)
    except Exception as e:
        return _json({"ok": False, "error": "fill_failed", "message": str(e)}, 500)
    return _json({"ok": True, "requested": n, "started": int(started or 0), "stock": _stock_safe()})


async def api_stats(request: web.Request) -> web.Response:
    ident = _ident(request)
    if not ident:
        return _unauth()
    st = _user_stats(ident)
    st.update({
        "uptime_seconds": max(1, int(time.time() - core._STATE["started_at"])),
        "max_bots_per_order": core.MAX_BOTS_PER_ORDER,
        "scheduler": _scheduler_safe(),
        "stock": _stock_safe(),
        "realtime": realtime.BUS.stats(),
    })
    return _json({"ok": True, "stats": st})


async def api_logs(request: web.Request) -> web.Response:
    ident = _ident(request)
    if not ident:
        return _unauth()
    limit = _num(request.query.get("limit"), 50)
    limit = max(1, min(limit, 300))
    lines = list(core._STATE["log"])
    if not ident.get("admin"):
        # only show log lines that mention this user's orders
        ids = {str(o.get("id")) for o in _user_orders(ident)}
        lines = [ln for ln in lines if any(f"#{i} " in ln for i in ids)]
    lines = lines[-limit:]
    return _json({"ok": True, "count": len(lines), "logs": lines})


async def api_snapshot(request: web.Request) -> web.Response:
    ident = _ident(request)
    if not ident:
        return _unauth()
    return _json(_snapshot(ident))


# ---- realtime ----
async def api_stream(request: web.Request) -> web.Response:
    """Server-Sent Events — every change is pushed the instant it happens."""
    ident = _ident(request)
    if not ident:
        return _unauth()
    resp = web.StreamResponse(status=200, headers={
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
        **_cors(),
    })
    await resp.prepare(request)
    sid, q = realtime.BUS.subscribe(owners=None if ident.get("admin") else [ident["username"]])
    try:
        hello = {"type": "hello", "username": ident["username"], "ts": time.time()}
        await resp.write(f"event: hello\ndata: {_dumps(hello)}\n\n".encode("utf-8"))
        snap = _snapshot(ident)
        await resp.write(f"event: snapshot\ndata: {_dumps(snap)}\n\n".encode("utf-8"))
        while True:
            if request.transport is None or request.transport.is_closing():
                break
            try:
                ev = await asyncio.wait_for(q.get(), timeout=15.0)
                await resp.write(f"data: {_dumps(ev)}\n\n".encode("utf-8"))
            except asyncio.TimeoutError:
                await resp.write(b": ping\n\n")
    except (asyncio.CancelledError, ConnectionResetError, RuntimeError):
        pass
    finally:
        realtime.BUS.unsubscribe(sid)
    return resp


async def api_ws(request: web.Request) -> web.WebSocketResponse:
    ident = _ident(request)
    if not ident:
        return _unauth()
    ws = web.WebSocketResponse(heartbeat=20.0)
    await ws.prepare(request)
    sid, q = realtime.BUS.subscribe(owners=None if ident.get("admin") else [ident["username"]])
    try:
        await ws.send_str(_dumps({"type": "hello", "username": ident["username"], "ts": time.time()}))
        await ws.send_str(_dumps(_snapshot(ident)))

        async def _sender():
            while not ws.closed:
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15.0)
                    await ws.send_str(_dumps(ev))
                except asyncio.TimeoutError:
                    await ws.send_str(_dumps({"type": "ping", "ts": time.time()}))

        async def _receiver():
            async for msg in ws:
                if msg.type == web.WSMsgType.TEXT:
                    txt = (msg.data or "").strip().lower()
                    if txt in ("ping", "hi", "hello"):
                        await ws.send_str(_dumps({"type": "pong", "ts": time.time()}))
                    elif txt in ("snapshot", "state", "refresh"):
                        await ws.send_str(_dumps(_snapshot(ident)))

        sender = asyncio.create_task(_sender())
        try:
            await _receiver()
        finally:
            sender.cancel()
    except Exception:
        pass
    finally:
        realtime.BUS.unsubscribe(sid)
    return ws


# ------------------------- APP FACTORY -------------------------
async def _proxy_audit(lane_count: int) -> None:
    """V14 — one health pass at boot so the log says if lanes are dead."""
    try:
        import bypass_engine as _byp
        await asyncio.sleep(3.0)
        res = await asyncio.to_thread(_byp.PROXY_POOL.check_all)
        alive = int(res.get("alive") or 0)
        if alive == 0:
            core._log(f"PROXY AUDIT: 0/{lane_count} lane(s) answer -> bot generation cannot work. "
                      f"Run: python3 diag_gen.py")
        else:
            core._log(f"proxy audit: {alive}/{lane_count} lane(s) alive")
    except Exception as e:
        core._log(f"proxy audit skipped: {e}")


async def _on_startup(application: web.Application) -> None:
    try:
        import bypass_engine as _byp
        n = await asyncio.to_thread(_byp.init_proxies, None, True)
        if n:
            core._log(f"bypass engine: {n} proxy lane(s) loaded")
            # V14 — tell the operator right away when every lane is unusable,
            # instead of letting every order die with "Bot generation failed".
            application["proxy_audit_task"] = asyncio.create_task(_proxy_audit(n))
        else:
            core._log("bypass engine: NO proxy lanes -> requests leave from the VPS IP "
                      "(403/429 is expected); add lanes in proxies.txt")
    except Exception as e:
        core._log(f"bypass engine init skipped: {e}")
    core._load_orders()
    try:
        await core._autoload_saved_teams()
    except Exception:
        pass
    application["refresh_task"] = asyncio.create_task(core._refresh_loop())
    application["orders_flush_task"] = asyncio.create_task(core._orders_flush_loop())
    core._log("API server started")


async def _on_cleanup(application: web.Application) -> None:
    for _k in ("refresh_task", "orders_flush_task"):
        task = application.get(_k)
        if task:
            task.cancel()
    try:
        core._save_orders_now()
    except Exception:
        pass
    try:
        store.flush_all()
    except Exception:
        pass
    try:
        br_engine.shutdown_udp_shards()
    except Exception:
        pass


def build_app() -> web.Application:
    a = web.Application(middlewares=[_middleware], client_max_size=1024 * 1024)
    r = a.router
    r.add_get("/", api_root)
    r.add_get("/api/v1/health", api_health)
    r.add_get("/api/v1/regions", api_regions)

    # users
    r.add_route("POST", "/api/v1/users/register", api_user_register)
    r.add_route("POST", "/api/v1/users/login", api_user_login)
    r.add_get("/api/v1/me", api_me)
    r.add_route("POST", "/api/v1/me/key", api_me_rotate_key)
    r.add_get("/api/v1/admin/users", api_admin_users)
    r.add_route("POST", "/api/v1/admin/users/{username}", api_admin_user_action)

    # realtime
    r.add_get("/api/v1/snapshot", api_snapshot)
    r.add_get("/api/v1/stream", api_stream)
    r.add_get("/api/v1/ws", api_ws)

    # orders
    r.add_get("/api/v1/stats", api_stats)
    r.add_get("/api/v1/logs", api_logs)
    r.add_route("POST", "/api/v1/orders", api_create_order)
    r.add_get("/api/v1/orders", api_list_orders)
    r.add_get("/api/v1/orders/{id}", api_get_order)
    r.add_get("/api/v1/orders/{id}/wait", api_wait_order)
    r.add_route("POST", "/api/v1/orders/{id}/stop", api_stop_order)
    r.add_route("DELETE", "/api/v1/orders/{id}", api_stop_order)

    # guild
    r.add_get("/api/v1/guild", api_guild_check)
    r.add_route("POST", "/api/v1/guild/check", api_guild_check)
    r.add_get("/api/v1/guild/{guild_id}", api_guild_by_id)

    # guilds of the current user + accounting (V10)
    r.add_get("/api/v1/guilds", api_my_guilds)
    r.add_get("/api/v1/guilds/{guild_id}", api_my_guild_detail)
    r.add_get("/api/v1/accounting", api_accounting)

    # admin panel (V10)
    r.add_get("/api/v1/admin/overview", api_admin_overview)
    r.add_get("/api/v1/stock", api_stock)
    r.add_get("/api/v1/admin/stock", api_admin_stock)

    # V12: squad pairing (admin) + stock actions
    r.add_get("/api/v1/admin/pairing", api_admin_pairing_list)
    r.add_route("POST", "/api/v1/admin/pairing", api_admin_pairing_set)
    r.add_get("/api/v1/admin/pairing/{guild_id}", api_admin_pairing_get)
    r.add_route("POST", "/api/v1/admin/pairing/{guild_id}/apply", api_admin_pairing_apply)
    r.add_route("DELETE", "/api/v1/admin/pairing/{guild_id}", api_admin_pairing_delete)
    r.add_route("POST", "/api/v1/admin/stock/reclaim", api_admin_stock_reclaim)
    r.add_route("POST", "/api/v1/admin/stock/fill", api_admin_stock_fill)
    r.add_get("/api/v1/admin/bypass", api_admin_bypass)
    r.add_route("POST", "/api/v1/admin/bypass/reload", api_admin_bypass_reload)
    r.add_route("POST", "/api/v1/admin/bypass/check", api_admin_bypass_check)
    r.add_get("/api/v1/admin/gen/diag", api_admin_gen_diag)

    r.add_get("/api/v1/admin/orders", api_admin_orders)
    r.add_get("/api/v1/admin/guilds", api_admin_guilds)
    r.add_route("POST", "/api/v1/admin/users", api_admin_create_user)
    r.add_get("/api/v1/admin/users/{username}", api_admin_user_detail)
    r.add_route("DELETE", "/api/v1/admin/users/{username}", api_admin_delete_user)

    a.on_startup.append(_on_startup)
    a.on_cleanup.append(_on_cleanup)
    return a


async def _serve() -> None:
    application = build_app()
    runner = web.AppRunner(application)
    await runner.setup()

    port = DEFAULT_PORT
    site = None
    last_err: Optional[Exception] = None
    for _ in range(20):
        try:
            site = web.TCPSite(runner, DEFAULT_HOST, port)
            await site.start()
            break
        except OSError as e:
            last_err = e
            port += 1
    if site is None:
        raise RuntimeError(f"Could not bind any port: {last_err}")

    print("=" * 62)
    print(f"  {SERVICE} v{VERSION}")
    print(f"  Listening : http://{DEFAULT_HOST}:{port}")
    print(f"  API key   : {'ENABLED (admin)' if API_KEY else 'DISABLED'}")
    print(f"  Users     : {len(user_store.list_users())} registered")
    print("  Docs      : API_DOCS.md")
    print("=" * 62)

    try:
        while True:
            await asyncio.sleep(3600)
    finally:
        await runner.cleanup()


def main() -> None:
    try:
        asyncio.run(_serve())
    except KeyboardInterrupt:
        print("\n  SH WEBLAB API stopped.")


if __name__ == "__main__":
    main()
