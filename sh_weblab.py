# -*- coding: utf-8 -*-
# ==============================================================================
#  SH WEBLAB — Terminal Glory Control System
#  Free Fire Guild Glory · Terminal Based Order Engine
# ==============================================================================
#  Usage:  python sh_weblab.py   (or: python app.py)
#
#  Terminal flow:
#    1) Select Region  (1 / 2 / 3 ...)
#    2) Enter Guild ID
#    3) Select Mode    (Squad / Solo / Duo)
#    4) ENTER -> everything runs automatically
#
#  Features:
#    - Bot names: SH-GLORY-1, SH-GLORY-2, SH-GLORY-3 ...
#    - 400 order slots (many orders can run at the same time)
#    - 100% FREE — no credits / no login / no web dashboard
#    - Fills the guild with as many members as possible (guild full)
#    - Live terminal dashboard: glory gained, playing, joined, uptime
# ==============================================================================

import asyncio
import json
import os
import random
import re
import sys
import time
from collections import deque
from typing import Any, Dict, List, Optional

import app
import br_engine
import realtime
import bot_stock as BOT_STOCK
import pairing as PAIRING
from guest_generator import AccountGenerator
import scheduler as sched
from scheduler import (
    SCHEDULER,
    POOL,
    REG_GATE,
    BOT_CAPACITY,
    MAX_LIVE_BOTS,
    GEN_WORKERS,
    JOIN_CONCURRENCY,
    LOGIN_CONCURRENCY,
    scheduler_snapshot,
)

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
ORDERS_FILE = os.path.join(CURRENT_DIR, "shweblab_orders.json")
COUNTER_FILE = os.path.join(CURRENT_DIR, "shweblab_counter.json")
CLAN_STATE_FILE = br_engine.CLAN_STATE_FILE

# ------------------------- CONFIG -------------------------
MAX_ORDER_SLOTS = max(100, int(os.environ.get("SH_MAX_ORDER_SLOTS", 5000) or 5000))  # 5000 guilds at once
MAX_BOTS_PER_ORDER = 55      # max bots (guild capacity) per order
BOT_PREFIX = "SH-GLORY"      # bot names -> SH-GLORY-1, SH-GLORY-2, ...
AUTO_FILL_GUILD = True       # fill the guild up to its capacity
REFRESH_EVERY = 20.0         # seconds — live guild info refresh


def _env_f(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except Exception:
        return default


def _env_i(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except Exception:
        return default


# When SH_MAX_LIVE_BOTS is reached, the oldest IDLE order is rotated out
# (its bots leave the game — guild membership stays) so new orders still get in.
ROTATE_AFTER = max(30.0, _env_f("SH_ROTATE_AFTER", 1800.0))
GUILD_REFRESH_CONCURRENCY = max(1, _env_i("SH_GUILD_REFRESH_CONCURRENCY", 24))
GUILD_REFRESH_BATCH = max(1, _env_i("SH_GUILD_REFRESH_BATCH", 150))
SQUAD_REPAIR_GRACE = max(30.0, _env_f("SH_SQUAD_REPAIR_GRACE", 90.0))     # dead bot worker -> relaunch/replace
STALL_RESTART_SECONDS = max(120.0, _env_f("SH_STALL_RESTART", 1200.0))    # running guild, no match for 20 min -> reconnect
RELAUNCH_MAX_FAILS = max(1, _env_i("SH_RELAUNCH_MAX_FAILS", 3))
ORDERS_SAVE_INTERVAL = max(0.5, _env_f("SH_ORDERS_SAVE_INTERVAL", 2.0))

REGIONS = [
    ("BD", "Bangladesh"),
    ("IND", "India"),
    ("ID", "Indonesia"),
    ("ME", "Middle East"),
    ("PK", "Pakistan"),
    ("VN", "Vietnam"),
    ("TH", "Thailand"),
    ("BR", "Brazil"),
    ("NA", "North America"),
    ("SG", "Singapore"),
    ("LK", "Sri Lanka"),
    ("TW", "Taiwan"),
    ("US", "USA"),
    ("SAC", "South America"),
    ("EUROPE", "Europe"),
    ("CIS", "CIS"),
    ("RU", "Russia"),
]

MODES = {
    "1": ("SQUAD", 4),
    "2": ("SOLO", 1),
    "3": ("DUO", 2),
}

# ------------------------- ANSI COLORS -------------------------
_C = {
    "reset": "\033[0m",
    "bold": "\033[1m",
    "dim": "\033[2m",
    "cyan": "\033[96m",
    "green": "\033[92m",
    "yellow": "\033[93m",
    "red": "\033[91m",
    "mag": "\033[95m",
    "blue": "\033[94m",
    "gray": "\033[90m",
    "white": "\033[97m",
}


def _clr(text: Any, color: str) -> str:
    return f"{_C.get(color, '')}{text}{_C['reset']}"


def _clear() -> None:
    try:
        sys.stdout.write("\033[2J\033[H")
        sys.stdout.flush()
    except Exception:
        pass


# ------------------------- STATE -------------------------
_STATE: Dict[str, Any] = {
    "orders": [],
    "next_id": 1,
    "started_at": time.time(),
    "log": deque(maxlen=300),
    "guild_matches": {},
}
_NAME_LOCK: Optional[asyncio.Lock] = None


def _log(msg: str) -> None:
    ts = time.strftime("%H:%M:%S")
    _STATE["log"].append(f"[{ts}] {msg}")


# ------------------------- REAL-TIME EVENTS -------------------------
def _emit(topic: str, owners=None, **data) -> None:
    """Push a real-time event to every connected API client (owner-scoped)."""
    try:
        realtime.publish(topic, owners=owners, **data)
    except Exception:
        pass


def _owners_of_guild(guild_id: Any) -> List[str]:
    """Usernames that have an active order on this guild."""
    out: List[str] = []
    for o in _guild_orders(guild_id):
        if o.get("status") in ("queued", "starting", "running"):
            ow = str(o.get("owner") or "")
            if ow and ow not in out:
                out.append(ow)
    return out


def _active_orders_for_guild(guild_id: Any, exclude_id: Any = None) -> List[dict]:
    out = []
    for o in _guild_orders(guild_id):
        if o.get("status") not in ("queued", "starting", "running"):
            continue
        if exclude_id is not None and str(o.get("id")) == str(exclude_id):
            continue
        out.append(o)
    return out


def _active_order_for_guild(guild_id: Any) -> Optional[dict]:
    lst = _active_orders_for_guild(guild_id)
    return lst[0] if lst else None


_LIVE_GUILD_CACHE = {"ts": 0.0, "map": {}}


def _live_accounts_for_guild(gid: str) -> List[tuple]:
    """Live bot_state accounts of one guild (cached 5s — no full 20k scan per call)."""
    now = time.time()
    if now - _LIVE_GUILD_CACHE["ts"] > 5.0:
        m: Dict[str, List[tuple]] = {}
        try:
            for uid, acc in list(app.bot_state.accounts.items()):
                c = str(acc.get("clan_id") or "")
                if c:
                    m.setdefault(c, []).append((uid, acc))
        except Exception:
            pass
        _LIVE_GUILD_CACHE["map"] = m
        _LIVE_GUILD_CACHE["ts"] = now
    return _LIVE_GUILD_CACHE["map"].get(str(gid), [])


def _saved_guild_bots(guild_id: Any) -> List[tuple]:
    """Bots that already belong to this guild (saved team files first, then live bot_state)."""
    gid = str(guild_id or "")
    out: List[tuple] = []
    seen = set()
    try:
        teams = app.team_files_for_clan(gid)
    except Exception:
        teams = []
    for t in teams:
        if str(t.get("clan_id") or "") != gid:
            continue
        tgid = str(t.get("group_id") or gid)
        for a in t.get("accounts") or []:
            uid = str(a.get("uid") or "")
            if not uid or uid in seen:
                continue
            seen.add(uid)
            out.append((a, tgid))
    try:
        for uid, acc in _live_accounts_for_guild(gid):
            if uid in seen:
                continue
            seen.add(uid)
            out.append(({
                "uid": uid,
                "account_id": str(acc.get("account_id") or uid),
                "nickname": str(acc.get("nickname") or ""),
                "region": str(acc.get("region") or "BD"),
                "jwt_token": str(acc.get("token") or ""),
                "group_id": str(acc.get("group_id") or gid),
            }, str(acc.get("group_id") or gid)))
    except Exception:
        pass
    return out


def _append_account(order: dict, rec: dict) -> None:
    accs = order.setdefault("accounts", [])
    if not any(str(x.get("uid")) == str(rec.get("uid")) for x in accs if isinstance(x, dict)):
        accs.append(rec)
    order["bots"] = len(accs)


def _guild_bots_summary(guild_id: Any) -> dict:
    """How many bots this guild already has (live + saved)."""
    gid = str(guild_id or "")
    live = 0
    saved = _saved_guild_bots(gid)
    for a, _g in saved:
        uid = str(a.get("uid") or "")
        w = app.bot_state.account_workers.get(uid)
        if w and not w.done():
            live += 1
    active = _active_orders_for_guild(gid)
    return {
        "has_bots": bool(saved) or bool(active),
        "saved_bots": len(saved),
        "live_bots": live,
        "active_orders": len(active),
    }


# ------------------------- PERSISTENCE -------------------------
# V10: orders.json is flushed by a background task at most every 2 seconds
# instead of being rewritten on EVERY bot commit (with 5000 guilds that meant
# serialising the whole file thousands of times per minute -> constant stalls).
_ORDERS_DIRTY = False
_ORDERS_INDEX: Dict[str, List[dict]] = {}
_ORDERS_INDEX_LOCK = None


def _index_order(o: dict) -> None:
    gid = str(o.get("guild_id") or "")
    lst = _ORDERS_INDEX.get(gid)
    if lst is None:
        lst = []
        _ORDERS_INDEX[gid] = lst
    if not any(x is o for x in lst):
        lst.append(o)


def _guild_orders(gid: Any) -> List[dict]:
    return _ORDERS_INDEX.get(str(gid or ""), [])


def _rebuild_orders_index() -> None:
    _ORDERS_INDEX.clear()
    for o in _STATE["orders"]:
        _index_order(o)


def _orders_snapshot_list() -> List[dict]:
    data = []
    for o in _STATE["orders"]:
        data.append({
            "id": o.get("id"),
            "region": o.get("region"),
            "guild_id": o.get("guild_id"),
            "mode": o.get("mode"),
            "team_size": o.get("team_size"),
            "status": o.get("status"),
            "created_at": o.get("created_at"),
            "started_at": o.get("started_at"),
            "last_match_at": o.get("last_match_at"),
            "matches": o.get("matches", 0),
            "restarts": o.get("restarts", 0),
            "target_bots": o.get("target_bots", 0),
            "requested_bots": o.get("requested_bots"),
            "auto_fill": o.get("auto_fill"),
            "client_id": o.get("client_id", ""),
            "owner": o.get("owner", ""),
            "reused": bool(o.get("reused")),
            "revived": bool(o.get("revived")),
            "shared_from": o.get("shared_from"),
            "group_ids": o.get("group_ids", []),
            "accounts": o.get("accounts", []),
            "error": o.get("error", ""),
            "stop_reason": o.get("stop_reason", ""),
        })
    return data


def _save_orders_now() -> None:
    global _ORDERS_DIRTY
    try:
        data = _orders_snapshot_list()
        tmp = ORDERS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({
                "next_id": _STATE["next_id"],
                "orders": data,
                "guild_matches": _STATE.get("guild_matches") or {},
            }, f, separators=(",", ":"))
        os.replace(tmp, ORDERS_FILE)
        _ORDERS_DIRTY = False
    except Exception:
        pass


def _save_orders() -> None:
    """Mark orders dirty. Flushed by _orders_flush_loop (or immediately if no loop)."""
    global _ORDERS_DIRTY
    _ORDERS_DIRTY = True
    try:
        asyncio.get_running_loop()
        return  # a loop is running -> background flusher will persist it
    except RuntimeError:
        pass
    _save_orders_now()


async def _orders_flush_loop() -> None:
    while True:
        try:
            await asyncio.sleep(ORDERS_SAVE_INTERVAL)
            if _ORDERS_DIRTY:
                _save_orders_now()
        except asyncio.CancelledError:
            break
        except Exception:
            pass


def _load_orders() -> None:
    if os.path.exists(ORDERS_FILE):
        try:
            with open(ORDERS_FILE, "r", encoding="utf-8") as f:
                d = json.load(f)
            orders = d.get("orders") or []
            if isinstance(orders, list):
                _STATE["orders"] = [o for o in orders if isinstance(o, dict)]
            _STATE["next_id"] = int(d.get("next_id") or (max([int(o.get("id", 0) or 0) for o in _STATE["orders"]] or [0]) + 1))
            gm = d.get("guild_matches")
            if isinstance(gm, dict):
                _STATE["guild_matches"] = {str(k): int(v or 0) for k, v in gm.items()}
        except Exception:
            pass
    for o in _STATE["orders"]:
        o.setdefault("matches", 0)
        o.setdefault("restarts", 0)
        o.setdefault("last_match_at", o.get("created_at") or 0)
    _rebuild_orders_index()


def _load_counter() -> int:
    if os.path.exists(COUNTER_FILE):
        try:
            with open(COUNTER_FILE, "r", encoding="utf-8") as f:
                return max(1, int(json.load(f).get("next", 1)))
        except Exception:
            pass
    # Scan existing team files / accounts for SH-GLORY-N, continue after the max
    mx = 0
    pat = re.compile(re.escape(BOT_PREFIX) + r"-(\d+)", re.I)
    for t in app.load_all_team_files():
        for a in t.get("accounts", []):
            m = pat.fullmatch(str(a.get("nickname") or "").strip())
            if m:
                mx = max(mx, int(m.group(1)))
    try:
        acc_list = br_engine.load_accounts() if hasattr(br_engine, "load_accounts") else []
    except Exception:
        acc_list = []
    for a in acc_list:
        m = pat.fullmatch(str(a.get("name") or a.get("nickname") or "").strip())
        if m:
            mx = max(mx, int(m.group(1)))
    return mx + 1


def _save_counter(next_idx: int) -> None:
    try:
        tmp = COUNTER_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"next": int(next_idx)}, f)
        os.replace(tmp, COUNTER_FILE)
    except Exception:
        pass


# V12: custom bot-name prefix (API `name_prefix`).  The API gives a name,
# this adds a random suffix -> e.g. "Rakib" -> "Rakib7K2Q".
NAME_PREFIX_MAX = 10
NAME_SUFFIX_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_NAME_PREFIX_USED: set = set()


def clean_name_prefix(prefix: Any) -> str:
    """Only letters/digits/_/- , max 10 chars (keeps the final name inside the game limit)."""
    s = re.sub(r"[^A-Za-z0-9_-]+", "", str(prefix or "").strip())
    return s[:NAME_PREFIX_MAX]


def _random_suffix(n: int = 4) -> str:
    return "".join(random.choice(NAME_SUFFIX_CHARS) for _ in range(n))


async def _alloc_name_one(prefix: str = None) -> str:
    """Next bot name.

    * no prefix -> SH-GLORY-1, SH-GLORY-2 ... (shared counter, all orders)
    * prefix    -> <prefix><random 4 chars>   e.g. "Rakib" -> "Rakib7K2Q"
    """
    global _NAME_LOCK
    if _NAME_LOCK is None:
        _NAME_LOCK = asyncio.Lock()
    pfx = clean_name_prefix(prefix)
    async with _NAME_LOCK:
        if pfx:
            for _ in range(30):
                name = f"{pfx}{_random_suffix(4)}"
                if name in _NAME_PREFIX_USED:
                    continue
                _NAME_PREFIX_USED.add(name)
                if len(_NAME_PREFIX_USED) > 200000:
                    _NAME_PREFIX_USED.clear()
                return name
            return f"{pfx}{int(time.time() * 1000) % 10000:04d}"
        start = _load_counter()
        _save_counter(start + 1)
        return f"{BOT_PREFIX}-{start}"


async def _alloc_names(count: int, prefix: str = None) -> List[str]:
    out: List[str] = []
    for _ in range(max(0, int(count))):
        out.append(await _alloc_name_one(prefix))
    return out


# ------------------------- BOT LAUNCH -------------------------
def _normalize_region(region: str) -> str:
    try:
        return app.canonical_region(region)
    except Exception:
        return str(region or "BD").strip().upper() or "BD"


def _launch_accounts(accounts: List[dict], region: str, guild_id: str, gid: str) -> None:
    """Register accounts into bot_state + start their BR glory worker loops."""
    for a in accounts:
        uid_s = str(a["uid"])
        tok_val = a.get("jwt_token") or a.get("token")
        if not tok_val:
            continue

        ak_val = a.get("aes_ak")
        if isinstance(ak_val, str) and ak_val:
            try:
                ak_val = bytes.fromhex(ak_val)
            except Exception:
                ak_val = app.AES_KEY
        elif not isinstance(ak_val, (bytes, bytearray)):
            ak_val = app.AES_KEY

        iv_val = a.get("iv_i")
        if isinstance(iv_val, str) and iv_val:
            try:
                iv_val = bytes.fromhex(iv_val)
            except Exception:
                iv_val = app.AES_IV
        elif not isinstance(iv_val, (bytes, bytearray)):
            iv_val = app.AES_IV

        st_val = int(a.get("server_time") or time.time())
        entry = {
            "uid": uid_s,
            "password": str(a["password"]),
            "account_id": str(a.get("account_id") or uid_s),
            "nickname": str(a.get("name") or a.get("nickname") or f"{BOT_PREFIX}-{uid_s[-4:]}"),
            "region": region,
            "level": int(a.get("level", 2) or 2),
            "exp": int(a.get("exp", 48) or 48),
            "likes": 0,
            "token": tok_val,
            "server_url": app._normalize_server_url(a.get("server_url"), region),
            "functional_addrs": a.get("functional_addrs") or ("" if str(region).upper() == "IND" else "202.81.106.94:39699"),
            "informational_addrs": a.get("informational_addrs") or ("" if str(region).upper() == "IND" else "202.81.106.13:39801"),
            "access_token": a.get("access_token"),
            "auth_type": "guest",
            "auth_uid": uid_s,
            "auth_password": str(a["password"]),
            "release_version": "OB56",
            "client_version": str(a.get("client_version") or "1.135.3"),
            "client_version_code": str(a.get("client_version_code") or "2019121489"),
            "aes_ak": ak_val,
            "iv_i": iv_val,
            "server_time": st_val,
        }
        try:
            existing_c = br_engine.cache_get(uid_s) or app.cache_get(uid_s)
            if not entry.get("access_token") and isinstance(existing_c, dict) and existing_c.get("access_token"):
                entry["access_token"] = existing_c["access_token"]
            if entry.get("access_token"):
                app.cache_set(uid_s, entry)
                br_engine.cache_set(uid_s, entry)
        except Exception:
            pass

    for a in accounts:
        uid_s = str(a["uid"])
        acc_id_s = str(a.get("account_id") or uid_s)
        nickname = str(a.get("name") or a.get("nickname") or f"{BOT_PREFIX}-{uid_s[-4:]}")
        try:
            app.bot_state.register_account(
                uid=acc_id_s,
                nickname=nickname,
                region=region,
                level=int(a.get("level", 2) or 2),
                exp=int(a.get("exp", 48) or 48),
                likes=0,
                token=a.get("jwt_token") or a.get("token"),
                auth_uid=uid_s,
                group_id=gid,
                clan_id=str(guild_id),
            )
            app.bot_state.update_status(acc_id_s, "CONNECTING", 0)
        except Exception:
            pass
        try:
            task = asyncio.create_task(br_engine.account_loop_guest(
                uid_s,
                str(a["password"]),
                region_override=region,
                clan_override=str(guild_id),
                group_id=gid,
            ))
            app.bot_state.account_workers[uid_s] = task
        except Exception as e:
            _log(f"worker start failed: {e}")


_SCHEDULER_READY = False


# ------------------------- V12: ADMIN SQUAD PAIRING -------------------------
def _clean_team_account(a: dict) -> dict:
    out = dict(a or {})
    for k in ("_old_group", "group_id"):
        out.pop(k, None)
    return out


def guild_bots_for_pairing(guild_id: Any) -> List[dict]:
    """Every bot currently saved in this guild's squad files (uid + names + group)."""
    gid = str(guild_id or "").strip()
    out: List[dict] = []
    seen = set()
    try:
        files = app.team_files_for_clan(gid)
    except Exception:
        files = []
    for t in files:
        if gid and str(t.get("clan_id") or "") != gid:
            continue
        tgid = str(t.get("group_id") or gid)
        for a in (t.get("accounts") or []):
            uid = str(a.get("uid") or "")
            if not uid or uid in seen:
                continue
            seen.add(uid)
            b = dict(a)
            b["uid"] = uid
            b["name"] = str(a.get("name") or a.get("nickname") or "")
            b["group_id"] = tgid
            out.append(b)
    return out


def pairing_view(guild_id: Any) -> dict:
    """Saved pairing + current bots of a guild (for the admin API)."""
    gid = str(guild_id or "").strip()
    bots = guild_bots_for_pairing(gid)
    cfg = PAIRING.get_pairing(gid) or {}
    return {
        "guild_id": gid,
        "pairing": cfg or None,
        "bots": [
            {
                "uid": str(b.get("uid") or ""),
                "name": str(b.get("name") or b.get("nickname") or ""),
                "account_id": str(b.get("account_id") or ""),
                "group_id": str(b.get("group_id") or ""),
            }
            for b in bots
        ],
        "bot_count": len(bots),
        "group_ids": sorted({str(b.get("group_id") or "") for b in bots if b.get("group_id")}),
    }


async def apply_pairing(guild_id: Any, teams: Any = None, region: Optional[str] = None,
                        team_size: Any = None, restart: bool = True) -> dict:
    """V12 — put the pairing (which bot plays with whom) into action for a guild.

    * `teams` sent  -> saved to pairing.json first
    * `teams` None  -> the already saved pairing of this guild is used
    * bots not listed in any team -> fill gaps first, then normal teams (never dropped)
    Every pairing team becomes ONE squad group (same group files rewritten),
    then the bots are relaunched on their new group so squads start right away.
    """
    gid = str(guild_id or "").strip()
    if not gid:
        return {"ok": False, "error": "invalid_guild_id", "message": "guild_id is required"}
    cfg = PAIRING.get_pairing(gid) or {}
    if teams is not None:
        try:
            cfg = PAIRING.set_pairing(
                gid, teams,
                region=region or cfg.get("region"),
                team_size=(team_size if team_size not in (None, "") else cfg.get("team_size")),
            )
        except ValueError as e:
            return {"ok": False, "error": "invalid_teams", "message": str(e)}
    if not cfg or not cfg.get("teams"):
        return {"ok": False, "error": "no_pairing",
                "message": f"No pairing saved for guild {gid} — send teams first"}

    bots = guild_bots_for_pairing(gid)
    if not bots:
        return {"ok": False, "error": "no_bots",
                "message": f"Guild {gid} has no bots yet (create an order first)", "pairing": cfg}

    try:
        files = [f for f in app.team_files_for_clan(gid) if str(f.get("clan_id") or "") == gid]
    except Exception:
        files = []
    old_gids = [str(f.get("group_id") or "") for f in files if f.get("group_id")]
    cfg_region = str(cfg.get("region") or "").strip().upper()
    file_region = ""
    for f in files:
        if f.get("region"):
            file_region = _normalize_region(f.get("region"))
            break
    order_region = ""
    for o in _guild_orders(gid):
        if o.get("status") in ("stopped", "error"):
            continue
        order_region = _normalize_region(o.get("region"))
        break
    reg = _normalize_region(region or cfg_region or file_region or order_region or "BD")

    try:
        ts = int(team_size if team_size not in (None, "") else (cfg.get("team_size") or 4))
    except Exception:
        ts = 4
    ts = max(1, min(4, ts))

    plan = PAIRING.plan_groups(cfg.get("teams") or [], bots, ts)
    groups = plan.get("groups") or []
    if not groups:
        return {"ok": False, "error": "no_groups", "message": "Pairing produced no team"}

    owner = ""
    for f in files:
        if f.get("owner"):
            owner = str(f.get("owner"))
            break

    new_group_ids: List[str] = []
    members_by_gid: Dict[str, List[dict]] = {}
    for i, g in enumerate(groups):
        accs = [_clean_team_account(b) for b in (g.get("bots") or [])]
        gid_new = old_gids[i] if i < len(old_gids) else None
        try:
            saved_gid = app.save_team_file(gid, reg, accs, group_id=gid_new, owner=owner)
        except Exception as e:
            return {"ok": False, "error": "save_failed", "message": str(e)}
        new_group_ids.append(saved_gid)
        members_by_gid[saved_gid] = accs
        try:
            BOT_STOCK.mark_joined(accs, gid, None, saved_gid)
        except Exception:
            pass
    # squad files that no longer have a team -> switch off
    for og in old_gids[len(groups):]:
        try:
            app.set_team_file_active(og, False)
        except Exception:
            pass

    # keep the guild's active orders in sync (accounts + group_ids)
    touched_orders = 0
    try:
        for o in list(_STATE.get("orders") or []):
            if str(o.get("guild_id") or "") != gid:
                continue
            if o.get("status") in ("stopped", "error"):
                continue
            all_accs = []
            for gid_new in new_group_ids:
                for a in members_by_gid.get(gid_new) or []:
                    all_accs.append({
                        "uid": str(a.get("uid")),
                        "account_id": str(a.get("account_id") or a.get("uid")),
                        "nickname": str(a.get("nickname") or a.get("name") or ""),
                        "group_id": gid_new,
                    })
            o["group_ids"] = list(new_group_ids)
            o["accounts"] = all_accs
            o["bots"] = len(all_accs)
            touched_orders += 1
        if touched_orders:
            _save_orders()
    except Exception:
        pass

    restarted = 0
    if restart:
        # 1) stop the old workers of these bots
        for b in bots:
            uid = str(b.get("uid") or "")
            if not uid:
                continue
            w = app.bot_state.account_workers.pop(uid, None)
            if w is not None:
                try:
                    w.cancel()
                except Exception:
                    pass
            try:
                br_engine.cancel_matches_for_uid(uid, force=True)
            except Exception:
                pass
        # 2) clear old squad state (peers / search / epoch)
        for og in set([x for x in old_gids if x] + new_group_ids):
            try:
                ts_ = br_engine._get_team_state(og)
                await br_engine._trigger_squad_restart(ts_, 'pairing applied', rotate_leader=False)
            except Exception:
                pass
        await asyncio.sleep(0.2)
        # 3) relaunch each bot on its new group
        for gid_new in new_group_ids:
            accs = members_by_gid.get(gid_new) or []
            if not accs:
                continue
            try:
                br_engine.set_group_expected_bots(gid_new, len(accs))
            except Exception:
                pass
            try:
                _launch_accounts(accs, reg, gid, gid_new)
                restarted += len(accs)
            except Exception as e:
                _log(f"pairing relaunch failed for {gid_new}: {e}")

    out_groups = []
    for i, gid_new in enumerate(new_group_ids):
        accs = members_by_gid.get(gid_new) or []
        out_groups.append({
            "group_id": gid_new,
            "name": str(groups[i].get("name") or "") if i < len(groups) else "",
            "from_pairing": bool(groups[i].get("pairing")) if i < len(groups) else False,
            "count": len(accs),
            "bots": [
                {
                    "uid": str(a.get("uid") or ""),
                    "name": str(a.get("name") or a.get("nickname") or ""),
                    "account_id": str(a.get("account_id") or ""),
                }
                for a in accs
            ],
        })
    _log(f"pairing applied on guild {gid}: {len(out_groups)} teams / {plan.get('bots_used', len(bots))} bots"
         + (f" (restarted {restarted})" if restart else ""))
    return {
        "ok": True,
        "guild_id": gid,
        "region": reg,
        "team_size": ts,
        "groups": out_groups,
        "unmatched": plan.get("unmatched") or [],
        "bots_total": int(plan.get("bots_total", len(bots)) or 0),
        "bots_used": int(plan.get("bots_used", len(bots)) or 0),
        "orders_updated": touched_orders,
        "restarted": restarted,
        "pairing": {
            "guild_id": gid,
            "region": cfg.get("region") or "",
            "team_size": ts,
            "teams": cfg.get("teams") or [],
            "updated_at": cfg.get("updated_at"),
        },
    }


async def _auto_apply_pairing(order: dict) -> dict:
    """V12 — a guild with a saved pairing: put the order's bots into those teams
    automatically the moment they are in, so the match starts right away.

    Called by `_order_worker` when bots finished arriving and by `_revive_order_worker`.
    Safe to call repeatedly: `order['pairing_bots']` remembers the bot count it
    was last applied for, so the same bots are never restarted twice.
    """
    if not isinstance(order, dict):
        return {}
    if not order.get("auto_pair", True):
        return {}
    if order.get("status") in ("stopped", "error"):
        return {}
    gid = str(order.get("guild_id") or "").strip()
    if not gid:
        return {}
    try:
        cfg = PAIRING.get_pairing(gid)
    except Exception:
        cfg = None
    if not cfg or not cfg.get("teams"):
        return {}
    bots_now = int(order.get("bots") or 0)
    if bots_now <= 0:
        return {}
    if int(order.get("pairing_bots") or 0) == bots_now:
        return {}
    try:
        res = await apply_pairing(
            gid, teams=None, region=order.get("region"),
            team_size=cfg.get("team_size") or order.get("team_size"), restart=True,
        )
    except Exception as e:
        _log(f"#{order.get('id')} auto-pairing failed: {e}")
        return {}
    if res.get("ok"):
        order["pairing_bots"] = bots_now
        order["pairing_applied_at"] = time.time()
        _log(f"#{order.get('id')} auto-pairing: {len(res.get('groups') or [])} teams / {bots_now} bots"
             + (f" (restarted {res.get('restarted', 0)})" if res.get("restarted") else ""))
    else:
        _log(f"#{order.get('id')} auto-pairing skipped — {res.get('message') or res.get('error')}")
    return res


def _generate_one_blocking(name: str, region: str) -> Optional[dict]:
    """Blocking single-account generation — runs inside the scheduler's worker pool."""
    def _cb(msg: Any) -> None:
        m = str(msg)
        if any(m.startswith(p) for p in ("[ERR]", "[WARN]", "[READY]", "[TEAM", "[429")):
            _log(f"[GEN] {m[:140]}")

    try:
        return AccountGenerator.create_one(
            region=region,
            prefix=BOT_PREFIX,
            active_mode=True,
            callback=_cb,
            custom_name=name,
        )
    except Exception as e:
        _log(f"[GEN] {name} failed: {e}")
        return None


async def _ensure_scheduler() -> None:
    """Start the ONE shared generator pool (SH_GEN_WORKERS) + pool refiller."""
    global _SCHEDULER_READY
    if _SCHEDULER_READY:
        return
    try:
        # asyncio.to_thread() uses the default executor (min(32, cpu+4) threads).
        # With 24+ generator workers the default is too small -> give it room.
        loop = asyncio.get_running_loop()
        if getattr(loop, "_default_executor", None) is None:
            import concurrent.futures as _cf
            loop.set_default_executor(_cf.ThreadPoolExecutor(
                max_workers=max(32, int(GEN_WORKERS) * 2), thread_name_prefix="sh-gen"
            ))
    except Exception:
        pass
    SCHEDULER.configure(_alloc_name_one, _generate_one_blocking)
    # V11: stock accounting hooks + stock filler wiring
    SCHEDULER.on_taken = BOT_STOCK.record_taken
    SCHEDULER.on_generated = BOT_STOCK.record_generated
    BOT_STOCK.configure(
        alloc_name=_alloc_name_one,
        generate=_generate_one_blocking,
        region_provider=_stock_region,
        login_probe=_stock_login_probe,
    )
    SCHEDULER.start()
    _SCHEDULER_READY = True


def _stock_region() -> str:
    """Region for stock pre-generation: whatever region active orders use most."""
    try:
        counts: Dict[str, int] = {}
        for o in active_orders():
            r = _normalize_region(o.get("region"))
            counts[r] = counts.get(r, 0) + 1
        if counts:
            return max(counts.items(), key=lambda kv: kv[1])[0]
    except Exception:
        pass
    return str(getattr(BOT_STOCK, "DEFAULT_REGION", "BD") or "BD")


async def _stock_login_probe(acc: dict, region: str) -> bool:
    """Retry a failed bot: can this account still log in? True -> back into stock."""
    uid = str(acc.get("uid") or "")
    pw = str(acc.get("password") or "")
    if not uid or not pw:
        return False
    ad = None
    try:
        ad = await asyncio.wait_for(
            br_engine.process_account_uid_pass(uid, pw, region_hint=region), timeout=45.0
        )
    except Exception:
        ad = None
    ok = bool(ad) and ad != "BANNED"
    # a probe must not leave a "ghost bot" in the live dashboard
    try:
        aid = str(ad.get("account_id")) if isinstance(ad, dict) and ad.get("account_id") else str(acc.get("account_id") or uid)
        for k in {uid, aid}:
            if not k:
                continue
            app.bot_state.accounts.pop(k, None)
            app.bot_state.account_credentials.pop(k, None)
        app.bot_state.auth_to_game_id.pop(uid, None)
        app.bot_state.game_to_auth_id.pop(aid, None)
    except Exception:
        pass
    return ok


_STOCK_TASKS: Dict[str, asyncio.Task] = {}


def _ensure_stock_tasks() -> None:
    """Start the stock filler + failed-retry loops once (both entrypoints use this)."""
    if not BOT_STOCK.STOCK_ENABLED and not BOT_STOCK.RETRY_ENABLED:
        return
    try:
        loop = asyncio.get_running_loop()
    except Exception:
        return
    for key, coro in (("stock_filler", BOT_STOCK.filler_loop), ("stock_retry", BOT_STOCK.retry_loop)):
        t = _STOCK_TASKS.get(key)
        try:
            if t is not None and not t.done():
                continue
        except Exception:
            pass
        try:
            _STOCK_TASKS[key] = loop.create_task(coro())
        except Exception:
            pass


async def _wait_bot_capacity(order: dict, poll: float = 1.0) -> bool:
    """Block until a live-bot slot frees up (keeps the VPS alive under heavy load).

    When the VPS is at its live-bot ceiling the OLDEST other order is rotated out
    (its bots leave the game — guild membership stays), so newer orders never
    wait forever behind bots that already finished their job.
    """
    while True:
        if BOT_CAPACITY.available() > 0:
            return True
        if order.get("status") in ("stopped", "error"):
            return False
        # ---- rotate out the oldest order that still holds live bots ----
        try:
            my_id = int(order.get("id") or 0)
            now = time.time()
            victims = []
            for o in active_orders():
                if int(o.get("id") or 0) == my_id:
                    continue
                if int(o.get("bots") or 0) <= 0 or str(o.get("status")) != "running":
                    continue
                # V10: only rotate out orders that have been IDLE for ROTATE_AFTER seconds
                # (old logic killed orders that were actively playing matches)
                last_act = max(
                    float(o.get("created_at") or 0),
                    float(o.get("last_match_at") or 0),
                    float(o.get("started_at") or 0),
                )
                if (now - last_act) < ROTATE_AFTER:
                    continue
                busy = False
                for _a in (o.get("accounts") or []):
                    _rec = app.bot_state.get_account(str(_a.get("uid") or "")) or {}
                    if int(_rec.get("active_matches", 0) or 0) > 0:
                        busy = True
                        break
                if busy:
                    continue
                victims.append(o)
            if victims:
                victims.sort(key=lambda o: float(o.get("created_at") or 0))
                v = victims[0]
                order["queue_reason"] = f"live bot limit {MAX_LIVE_BOTS} — rotating out order #{v.get('id')}"
                _log(f"#{order.get('id')} live bot limit {MAX_LIVE_BOTS} reached — rotating out order #{v.get('id')}")
                try:
                    await _stop_order(v, reason=f"rotated out (live bot limit {MAX_LIVE_BOTS})")
                except Exception as e:
                    _log(f"#{v.get('id')} rotate-out failed: {e}")
                    v["status"] = "stopped"
                v["auto_rotated"] = True
                _save_orders()
                await asyncio.sleep(0.2)
                continue
        except Exception:
            pass
        try:
            order["queue_reason"] = "live bot limit reached — waiting for a free slot"
        except Exception:
            pass
        await asyncio.sleep(poll)


def order_queue_info(order_id: Any) -> dict:
    try:
        oid = int(order_id)
    except Exception:
        return {"ahead": 0, "pending_bots": 0, "per_min": 0}
    return {
        "ahead": int(SCHEDULER.queue_position(oid)),
        "pending_bots": int(SCHEDULER.pending_count()),
        "per_min": round(SCHEDULER.throughput_per_min(), 1),
    }


def scheduler_stats() -> dict:
    return scheduler_snapshot()


async def _spawn_wave(order: dict, count: int) -> int:
    """Request `count` bots through the ONE shared scheduler and launch them as they arrive.

    Every order shares a fixed generator pool (SH_GEN_WORKERS) + an account pool,
    so 300 orders never spawn 300 x 4 threads and never trigger a 429 storm.
    """
    if count <= 0:
        return 0
    # V18 — never fire a wave while the direct IP is still in a 429 cooldown.
    _left = _ip_cooldown_left()
    if _left > 0:
        try:
            _cap = float(os.environ.get("SH_WAVE_WAIT_MAX", "300") or 300)
        except Exception:
            _cap = 300.0
        _log(f"#{order.get('id')} IP rate-limited (429) — wave waits {min(_left, _cap):.0f}s")
        await asyncio.sleep(min(_left, _cap))
    await _ensure_scheduler()
    region = _normalize_region(order["region"])
    guild_id = str(order["guild_id"])

    # ---- VPS protection: reserve live-bot slots atomically (never overshoot) ----
    slots = BOT_CAPACITY.try_acquire(count)
    if slots <= 0:
        if not await _wait_bot_capacity(order):
            return 0
        slots = BOT_CAPACITY.try_acquire(count)
    if slots <= 0:
        return 0
    count = slots

    team_size = max(1, int(order.get("team_size") or 4))
    _npfx = clean_name_prefix(order.get("name_prefix")) or None
    futs = [asyncio.create_task(SCHEDULER.request(int(order["id"]), region, prefix=_npfx)) for _ in range(count)]
    pending = set(futs)
    batch: List[dict] = []
    total = 0
    try:
        while pending:
            done, pending = await asyncio.wait(
                pending, timeout=3.0, return_when=asyncio.FIRST_COMPLETED
            )
            for t in done:
                try:
                    acc = t.result()
                except Exception:
                    acc = None
                if acc:
                    batch.append(acc)
            if len(batch) >= team_size or (not pending and batch):
                if order.get("status") in ("stopped", "error"):
                    batch = []
                else:
                    total += _commit_accounts(order, batch, region, guild_id)
                    batch = []
            if pending and order.get("status") in ("stopped", "error"):
                for t in pending:
                    t.cancel()
                break
    finally:
        for t in futs:
            if not t.done():
                t.cancel()
        if batch and order.get("status") not in ("stopped", "error"):
            total += _commit_accounts(order, batch, region, guild_id)
        if total < count:
            # hand back slots we reserved but could not fill
            try:
                BOT_CAPACITY.release(count - total)
            except Exception:
                pass
    return total


def _commit_accounts(order: dict, accounts: List[dict], region: str, guild_id: str) -> int:
    """Save a squad group for `accounts`, launch their workers and update the order."""
    if not accounts:
        return 0
    _owner = str(order.get("owner") or "")
    team_accounts = [
        {
            "uid": str(a["uid"]),
            "password": str(a["password"]),
            "account_id": str(a.get("account_id", "")),
            "nickname": str(a.get("name", "")),
            "jwt_token": str(a.get("jwt_token") or a.get("token") or ""),
            "server_url": app._normalize_server_url(a.get("server_url"), region),
            "functional_addrs": str(a.get("functional_addrs") or ""),
            "informational_addrs": str(a.get("informational_addrs") or ""),
            "server_time": int(a.get("server_time") or time.time()),
            "aes_ak": a.get("aes_ak", ""),
            "iv_i": a.get("iv_i", ""),
            "release_version": "OB56",
            "client_version": str(a.get("client_version") or "1.135.3"),
            "client_version_code": str(a.get("client_version_code") or "2019121489"),
            "owner": _owner,
        }
        for a in accounts
    ]

    try:
        gid = app.save_team_file(
            guild_id, region, team_accounts,
            owner=_owner,
        )
    except Exception as e:
        _log(f"#{order['id']} team save failed: {e}")
        return 0

    br_engine.set_group_expected_bots(gid, len(accounts))
    try:
        BOT_STOCK.mark_joined(accounts, guild_id, order.get("id"), gid)
    except Exception:
        pass
    _launch_accounts(accounts, region, guild_id, gid)

    # every active order serving this guild shares the same bot pool
    recs = [{
        "uid": str(a["uid"]),
        "account_id": str(a.get("account_id") or a["uid"]),
        "nickname": str(a.get("name") or ""),
        "group_id": gid,
        "owner": _owner,
    } for a in accounts]
    targets = [o for o in _guild_orders(guild_id)
               if o.get("status") in ("queued", "starting", "running")]
    if order not in targets:
        targets.append(order)
    for o in targets:
        if gid not in o.setdefault("group_ids", []):
            o.setdefault("group_ids", []).append(gid)
        for rec in recs:
            _append_account(o, rec)
    _save_orders()
    _log(f"#{order['id']} +{len(accounts)} bots live ({order.get('bots', 0)} total)")
    _emit(
        "bots.added",
        owners=_owners_of_guild(guild_id) or ([order.get("owner")] if order.get("owner") else None),
        guild_id=str(guild_id),
        order_id=order.get("id"),
        added=len(accounts),
        bots=[dict(r) for r in recs],
        total_bots=int(order.get("bots", 0)),
    )
    return len(accounts)


async def _wait_any_authed(order: dict, timeout: float = 45.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        creds = app.bot_state.account_credentials
        for a in order.get("accounts", []):
            if str(a.get("uid") or "") in creds or str(a.get("account_id") or "") in creds:
                return True
        await asyncio.sleep(1.0)
    return False


async def _resolve_fill_target(order: dict, team_size: int) -> int:
    """Auto-fill mode: how many bots we can push until the guild is full."""
    authed = await _wait_any_authed(order, timeout=45.0)
    if not authed:
        # Could not read guild info — keep the initial squad only
        return team_size
    try:
        info = await app.fetch_clan_info_live(str(order["guild_id"]), region=order["region"], force=True)
        if info and info.get("sync_ok", False):
            cap = int(info.get("capacity") or 55)
            members = int(info.get("member_count") or 0)
            need = max(0, cap - members)
            target = min(MAX_BOTS_PER_ORDER, cap, need if need > 0 else team_size)
            _log(f"#{order['id']} Guild {order['guild_id']}: {members}/{cap} → filling {target} bots")
            return int(target)
    except Exception as e:
        _log(f"#{order['id']} guild info failed: {e}")
    return team_size


def _gen_reason() -> str:
    """V14 — the real reason a generation wave produced nothing.

    Reads the scheduler + generator error rings so the panel log / order.error
    says *why* (timeout / HTTP 403 / 429 / dead proxy / no lanes) instead of a
    bare "Bot generation failed".
    """
    parts = []
    try:
        if SCHEDULER.last_error:
            parts.append(str(SCHEDULER.last_error)[:140])
    except Exception:
        pass
    try:
        import guest_generator as _gg
        _why = _gg.last_error_text(3)
        if _why:
            parts.append(_why)
    except Exception:
        pass
    try:
        import bypass_engine as _byp
        _snap = _byp.PROXY_POOL.snapshot()
        if _snap.get("lanes") and not _snap.get("alive"):
            parts.append("all %s proxy lane(s) dead" % _snap.get("lanes"))
        # V18 — the panel now says the real cause out loud
        if not _snap.get("proxy_count") and _snap.get("direct_limited"):
            parts.append("no proxy lane: direct IP was 429-limited (add proxies.txt)")
    except Exception:
        pass
    out, seen = [], set()
    for p in parts:
        p = str(p).strip()
        if p and p not in seen:
            seen.add(p)
            out.append(p)
    return " | ".join(out)[:300]


def _ip_cooldown_left() -> float:
    """V18 — seconds left on the direct-IP 429 breaker (0 when not blocked)."""
    try:
        import bypass_engine as _byp
        return float(_byp.PROXY_POOL.direct_cooldown_left())
    except Exception:
        return 0.0


async def _wait_ip_cooldown(order: dict) -> bool:
    """V18 — the box has no proxy lanes, so a 429 blocks everything.

    Before this a failed wave was retried 1.5s later, which hit the same 429
    again and burned all 3 waves in ~40 seconds. Now we wait the block out.
    """
    left = _ip_cooldown_left()
    if left <= 0:
        return False
    try:
        cap = float(os.environ.get("SH_WAVE_WAIT_MAX", "300") or 300)
    except Exception:
        cap = 300.0
    wait = min(left, cap)
    _log(f"#{order.get('id')} IP rate-limited (429) — waiting {wait:.0f}s before the next wave")
    await asyncio.sleep(wait)
    return True


async def _order_worker(order: dict) -> None:
    try:
        await _ensure_scheduler()
        order["status"] = "starting"
        order.pop("queue_reason", None)
        order.setdefault("started_at", time.time())
        order.setdefault("last_match_at", time.time())
        order.setdefault("matches", 0)
        order.setdefault("restarts", 0)
        _save_orders()

        team_size = max(1, int(order.get("team_size") or 4))
        req_raw = order.get("requested_bots")
        try:
            requested = int(req_raw) if req_raw not in (None, "", 0) else None
        except Exception:
            requested = None
        if requested is not None:
            requested = max(1, min(requested, MAX_BOTS_PER_ORDER))

        first_count = min(team_size, requested) if requested else team_size
        order["target_bots"] = int(requested) if requested else team_size

        first = 0
        for attempt in range(1, 4):
            if order.get("status") in ("stopped", "error"):
                break
            first = await _spawn_wave(order, first_count)
            if first:
                break
            _log(f"#{order['id']} first wave failed (attempt {attempt}/3) — {_gen_reason() or 'no reason captured'}")
            if await _wait_ip_cooldown(order):
                continue
            await asyncio.sleep(1.5 * attempt)
        if not first:
            order["status"] = "error"
            order["error"] = "Bot generation failed — %s" % (_gen_reason() or "unknown")
            _save_orders()
            _log(f"#{order['id']} ERROR — bot generation failed: {_gen_reason() or 'unknown'}")
            _emit("order.updated", owners=[order.get("owner")] if order.get("owner") else _owners_of_guild(order.get("guild_id")),
                  order_id=order.get("id"), guild_id=order.get("guild_id"), status="error",
                  bots=0, target_bots=int(order.get("target_bots", 0)), error=order["error"])
            return

        order["status"] = "running"
        _save_orders()

        # ---- Resolve the target bot count ----
        #   requested_bots given   -> exact count (auto_fill=True keeps going until the guild is full)
        #   requested_bots missing -> old behaviour: fill the guild up to its capacity
        target = requested if requested else team_size
        if requested:
            if order.get("auto_fill"):
                fill = await _resolve_fill_target(order, team_size)
                target = max(target, int(fill))
        elif AUTO_FILL_GUILD:
            target = await _resolve_fill_target(order, team_size)

        order["target_bots"] = max(int(order.get("bots", 0)), int(target))
        _save_orders()

        # ---- Fill the rest in ONE streaming wave (launches bots the moment they arrive) ----
        remaining = int(order["target_bots"]) - int(order.get("bots", 0))
        fails = 0
        rounds = 0
        while remaining > 0 and rounds < 12:
            rounds += 1
            if order.get("status") in ("stopped", "error"):
                break
            got = await _spawn_wave(order, remaining)
            if got:
                fails = 0
                remaining = int(order["target_bots"]) - int(order.get("bots", 0))
                await asyncio.sleep(0.1)
            else:
                fails += 1
                if fails >= 3:
                    order["error"] = "Bot generation failed — %s" % (_gen_reason() or "unknown")
                    _log(f"#{order['id']} fill stopped — generation failed x{fails}: {_gen_reason() or 'unknown'}")
                    break
                if await _wait_ip_cooldown(order):
                    fails = 0
                    continue
                await asyncio.sleep(2.0 * fails)

        # V12: saved pairing -> the admin's teams are applied automatically so the
        # bots go straight into the match (no manual /pairing/apply step needed)
        if order.get("status") != "stopped" and order.get("bots", 0) > 0:
            try:
                await _auto_apply_pairing(order)
            except Exception as e:
                _log(f"#{order['id']} auto-pairing failed: {e}")

        if order.get("status") != "stopped":
            order["status"] = "running" if order.get("bots", 0) > 0 else "error"
        order.pop("queue_reason", None)
        _save_orders()
        _log(f"#{order['id']} READY — {order.get('bots', 0)} bots active | Guild {order['guild_id']} | {order.get('mode')}")
        _emit("order.updated", owners=[order.get("owner")] if order.get("owner") else _owners_of_guild(order.get("guild_id")),
              order_id=order.get("id"), guild_id=order.get("guild_id"), status=order.get("status"),
              bots=int(order.get("bots", 0)), target_bots=int(order.get("target_bots", 0)))
    except asyncio.CancelledError:
        raise
    except Exception as e:
        order["status"] = "error"
        order["error"] = str(e)
        _save_orders()
        _log(f"#{order['id']} failed: {e}")


# ------------------------- PROGRAMMATIC ORDER HELPER (used by api_server.py) -------------------------
MODES_BY_NAME = {name: (name, size) for name, size in MODES.values()}


def active_orders() -> List[dict]:
    return [o for o in _STATE["orders"] if o.get("status") in ("queued", "starting", "running")]


def find_order(order_id: Any) -> Optional[dict]:
    try:
        oid = int(order_id)
    except Exception:
        return None
    for o in _STATE["orders"]:
        if int(o.get("id") or 0) == oid:
            return o
    return None


def resolve_mode(mode: Any = None, team_size: Any = None) -> tuple:
    """Return (mode_name, team_size) from 'SQUAD'/'SOLO'/'DUO'/'1'/'2'/'3' or a team_size int."""
    name = None
    size = None
    if isinstance(mode, str) and mode.strip():
        key = mode.strip().upper()
        if key in MODES:
            name, size = MODES[key]
        elif key in MODES_BY_NAME:
            name, size = MODES_BY_NAME[key]
    elif isinstance(mode, int) and not isinstance(mode, bool):
        key = str(mode)
        if key in MODES:
            name, size = MODES[key]
    if team_size not in (None, ""):
        try:
            ts = int(team_size)
        except Exception:
            ts = None
        if ts and 1 <= ts <= 4:
            size = ts
            if not name:
                name = {1: "SOLO", 2: "DUO", 3: "SQUAD", 4: "SQUAD"}.get(ts, "SQUAD")
    if size is None:
        name, size = MODES_BY_NAME["SQUAD"]
    return name or "SQUAD", int(size)


def create_order(region: str, guild_id: str, mode: Any = None, team_size: Any = None,
                 requested_bots: Any = None, auto_fill: Any = None, client_id: str = "",
                 owner: str = "", name_prefix: Any = None, auto_pair: Any = None) -> dict:
    """Create an order and launch its worker. Used by the HTTP API (api_server.py).

    Guild-first reuse:
      * the guild already has an active order  -> attach to the same bot pool (no new bots)
      * the guild already has saved bots       -> bring those same bots back online
      * otherwise                              -> generate a fresh squad

    V12: `name_prefix` -> every bot of this order is named <prefix><random4>
         (e.g. "Rakib" -> "Rakib7K2Q"); empty = default SH-GLORY-N.
    """
    code = _normalize_region(region)
    gid = str(guild_id or "").strip()
    owner = str(owner or "").strip().lower()
    npx = clean_name_prefix(name_prefix) or None
    if auto_pair is None:
        _auto_pair = True
    else:
        _auto_pair = str(auto_pair).strip().lower() not in ("0", "false", "no", "off")
    if len(active_orders()) >= MAX_ORDER_SLOTS:
        raise RuntimeError(f"All {MAX_ORDER_SLOTS} order slots are busy")
    mode_name, size = resolve_mode(mode, team_size)

    rb = None
    if requested_bots not in (None, ""):
        try:
            rb = int(requested_bots)
        except Exception:
            rb = None
        if rb is not None:
            rb = max(1, min(rb, MAX_BOTS_PER_ORDER))

    oid = int(_STATE["next_id"])
    _STATE["next_id"] = oid + 1

    # ---- 1) guild already running -> share the same bots ----
    existing = _active_order_for_guild(gid)
    if existing is not None:
        order = {
            "id": oid,
            "region": code,
            "guild_id": gid,
            "mode": mode_name,
            "team_size": size,
            "status": "running" if existing.get("bots") else "queued",
            "created_at": time.time(),
            "target_bots": int(existing.get("target_bots") or (rb or size)),
            "requested_bots": rb,
            "auto_fill": (bool(auto_fill) if auto_fill is not None else (rb is None)),
            "client_id": str(client_id or "")[:64],
            "owner": owner,
            "name_prefix": npx or existing.get("name_prefix") or None,
            "auto_pair": _auto_pair,
            "reused": True,
            "shared_from": existing.get("id"),
            "group_ids": list(existing.get("group_ids") or []),
            "accounts": [dict(a) for a in (existing.get("accounts") or [])],
            "bots": len(existing.get("accounts") or []),
            "error": "",
        }
        _STATE["orders"].append(order)
        _index_order(order)
        _save_orders()
        _log(f"#{oid} order attached to guild {gid} (reusing order #{existing.get('id')} bots: {order['bots']})")
        _emit(
            "order.created",
            owners=[owner] if owner else _owners_of_guild(gid),
            order_id=oid,
            guild_id=gid,
            owner=owner,
            reused=True,
            shared_from=existing.get("id"),
            bots=order["bots"],
        )
        return order

    # ---- 2) guild has saved bots -> bring the same bots back online ----
    saved = _saved_guild_bots(gid)
    if saved:
        order = {
            "id": oid,
            "region": code,
            "guild_id": gid,
            "mode": mode_name,
            "team_size": size,
            "status": "queued",
            "created_at": time.time(),
            "target_bots": int(rb) if rb else max(size, len(saved)),
            "requested_bots": rb,
            "auto_fill": (bool(auto_fill) if auto_fill is not None else (rb is None)),
            "client_id": str(client_id or "")[:64],
            "owner": owner,
            "name_prefix": npx,
            "auto_pair": _auto_pair,
            "revived": True,
            "group_ids": [],
            "accounts": [],
            "bots": 0,
            "error": "",
        }
        _STATE["orders"].append(order)
        _index_order(order)
        _save_orders()
        _log(f"#{oid} order revived guild {gid} bots ({len(saved)} saved) — bringing them online")
        _emit("order.created", owners=[owner] if owner else _owners_of_guild(gid),
              order_id=oid, guild_id=gid, owner=owner, revived=True, bots=0)
        asyncio.create_task(_revive_order_worker(order, saved))
        return order

    # ---- 3) brand new squad ----
    order = {
        "id": oid,
        "region": code,
        "guild_id": gid,
        "mode": mode_name,
        "team_size": size,
        "status": "queued",
        "created_at": time.time(),
        "target_bots": int(rb) if rb else size,
        "requested_bots": rb,
        "auto_fill": (bool(auto_fill) if auto_fill is not None else (rb is None)),
        "client_id": str(client_id or "")[:64],
        "owner": owner,
        "name_prefix": npx,
        "auto_pair": _auto_pair,
        "group_ids": [],
        "accounts": [],
        "bots": 0,
        "error": "",
    }
    _STATE["orders"].append(order)
    _index_order(order)
    _save_orders()
    _log(f"#{oid} order created — {code} | Guild {gid} | {mode_name} | bots {rb if rb else 'auto'} | owner {owner or '-'}")
    _emit("order.created", owners=[owner] if owner else None,
          order_id=oid, guild_id=gid, owner=owner, reused=False, bots=0)
    asyncio.create_task(_order_worker(order))
    return order


async def _revive_order_worker(order: dict, saved: List[tuple]) -> None:
    """Bring bots that already belong to this guild back online (no new accounts)."""
    region = _normalize_region(order.get("region"))
    guild_id = str(order.get("guild_id") or "")
    order["status"] = "starting"
    _save_orders()
    by_group: Dict[str, List[dict]] = {}
    for a, tgid in saved:
        by_group.setdefault(str(tgid), []).append(a)

    launched = 0
    for tgid, accs in by_group.items():
        if order.get("status") in ("stopped", "error"):
            break
        to_launch: List[dict] = []
        for a in accs:
            uid = str(a.get("uid") or "")
            if not uid:
                continue
            w = app.bot_state.account_workers.get(uid)
            if w is not None and not w.done():
                # already online — just make sure the order lists it
                _append_account(order, {
                    "uid": uid,
                    "account_id": str(a.get("account_id") or uid),
                    "nickname": str(a.get("name") or a.get("nickname") or ""),
                    "group_id": tgid,
                })
                continue
            if not a.get("password"):
                continue
            if BOT_CAPACITY.try_acquire(1) <= 0:
                if not await _wait_bot_capacity(order):
                    continue
                if BOT_CAPACITY.try_acquire(1) <= 0:
                    continue
            to_launch.append(a)
        if to_launch:
            try:
                br_engine.set_group_expected_bots(tgid, len(accs))
                _launch_accounts(to_launch, region, guild_id, tgid)
                launched += len(to_launch)
            except Exception as e:
                _log(f"#{order.get('id')} revive failed: {e}")
                try:
                    BOT_CAPACITY.release(len(to_launch))
                except Exception:
                    pass
                continue
            for a in to_launch:
                _append_account(order, {
                    "uid": str(a.get("uid")),
                    "account_id": str(a.get("account_id") or a.get("uid")),
                    "nickname": str(a.get("name") or a.get("nickname") or ""),
                    "group_id": tgid,
                })
        if tgid not in order.setdefault("group_ids", []):
            order["group_ids"].append(tgid)
        try:
            app.set_team_file_active(tgid, True)
        except Exception:
            pass

    order["status"] = "running" if order.get("accounts") else "error"
    if not order.get("accounts"):
        order["error"] = "no saved bots could be revived"
    _save_orders()
    if order.get("status") == "running":
        # V12: revived guild + saved pairing -> teams applied right away
        try:
            await _auto_apply_pairing(order)
        except Exception:
            pass
    _log(f"#{order.get('id')} revived {len(order.get('accounts') or [])} bots for guild {guild_id}")
    _emit("order.updated", owners=[order.get("owner")] if order.get("owner") else _owners_of_guild(guild_id),
          order_id=order.get("id"), guild_id=guild_id, status=order.get("status"), bots=order.get("bots", 0))
    # guild still has free slots? keep filling with new bots only if asked
    if order.get("status") == "running" and order.get("requested_bots"):
        remaining = int(order.get("target_bots") or 0) - int(order.get("bots") or 0)
        if remaining > 0:
            try:
                await _spawn_wave(order, remaining)
            except Exception:
                pass


async def _retire_bot(order: dict, uid: Any, leave_clan: bool = False, reason: str = "") -> bool:
    """Stop one bot, drop it from the guild's pool and (optionally) make it leave the clan."""
    uid = str(uid)
    guild_id = str(order.get("guild_id") or "")
    region = _normalize_region(order.get("region"))
    acc = None
    for a in order.get("accounts", []):
        if str(a.get("uid")) == uid or str(a.get("account_id")) == uid:
            acc = a
            break
    aid = str((acc or {}).get("account_id") or uid)
    gid = str((acc or {}).get("group_id") or "")

    token = ""
    server_url = None
    try:
        c = app.cache_get(uid) or app.cache_get(aid) or {}
        token = str(c.get("token") or c.get("jwt_token") or "")
        region = str(c.get("region") or region)
        server_url = c.get("server_url")
    except Exception:
        pass

    # remove from the saved team file so the guild pool no longer contains it
    rec_for_retry = None
    for t in app.team_files_for_clan(guild_id):
        if str(t.get("clan_id") or "") != guild_id:
            continue
        tgid = str(t.get("group_id") or "")
        if not tgid:
            continue
        if any(str(a.get("uid")) == uid for a in (t.get("accounts") or [])):
            for _ta in (t.get("accounts") or []):
                if str(_ta.get("uid")) == uid:
                    rec_for_retry = dict(_ta)
                    break
            app.remove_team_account(tgid, uid)
            gid = gid or tgid
            try:
                left_in_group = len((app.get_team_file(tgid) or {}).get("accounts") or [])
                if left_in_group:
                    br_engine.set_group_expected_bots(tgid, left_in_group)
                br_engine.forget_group_member(tgid, uid)
            except Exception:
                pass

    keys = {uid, aid, app.bot_state.auth_to_game_id.get(uid), app.bot_state.game_to_auth_id.get(aid)}
    stopped = 0
    for k in keys:
        if not k:
            continue
        try:
            br_engine.cancel_matches_for_uid(k)
        except Exception:
            pass
        w = app.bot_state.account_workers.pop(k, None)
        if w is not None:
            stopped = 1
            try:
                w.cancel()
            except Exception:
                pass
        app.bot_state.accounts.pop(k, None)
    if stopped:
        try:
            BOT_CAPACITY.release(1)
        except Exception:
            pass

    # drop from every order that shares this guild
    for o in _guild_orders(guild_id):
        accs = [a for a in (o.get("accounts") or [])
                if str(a.get("uid")) != uid and str(a.get("account_id")) != uid]
        o["accounts"] = accs
        o["bots"] = len(accs)
    _save_orders()

    left = None
    if leave_clan and token:
        try:
            left = await br_engine.leave_clan(
                token, guild_id, region_hint=region, server_url=server_url, account_id=aid
            )
        except Exception:
            left = None
    # V11 stock accounting: no longer in a guild, and logged as a failed bot (retried later)
    try:
        BOT_STOCK.mark_left(uid)
    except Exception:
        pass
    try:
        _rs = str(reason or "").lower()
        if "ban" in _rs:
            _phase = "banned"
        elif "join" in _rs or "clan" in _rs or "guild" in _rs:
            _phase = "join"
        elif "team" in _rs:
            _phase = "team"
        else:
            _phase = "login"
        BOT_STOCK.add_failed(
            name=str((rec_for_retry or {}).get("nickname") or (rec_for_retry or {}).get("name")
                     or (acc or {}).get("nickname") or uid),
            region=region,
            reason=str(reason or ""),
            phase=_phase,
            account=rec_for_retry,
            uid=uid,
            guild_id=guild_id,
            order_id=order.get("id"),
        )
    except Exception:
        pass
    _log(f"#{order.get('id')} bot {uid} retired ({reason}) | left_clan={left}")
    _emit("bot.removed", owners=_owners_of_guild(guild_id) or None,
          guild_id=guild_id, order_id=order.get("id"), uid=uid, reason=reason, left_clan=left)
    return gid


async def _on_team_stuck(uid: Any, ts: Optional[dict] = None, reason: str = "") -> None:
    """A bot keeps failing to build a team -> leave the guild and bring a replacement in."""
    uid = str(uid)
    order = None
    for o in active_orders():
        for a in o.get("accounts", []):
            if str(a.get("uid")) == uid or str(a.get("account_id")) == uid:
                order = o
                break
        if order:
            break
    if order is None:
        return
    if order.get("status") not in ("queued", "starting", "running"):
        return
    _log(f"#{order.get('id')} bot {uid} stuck in team building ({reason}) -> leaving guild + replacement")
    gid = await _retire_bot(order, uid, leave_clan=True, reason=f"team stuck: {reason}")
    got = 0
    try:
        got = await _spawn_replacement(order, str(gid or ""), 1)
    except Exception as e:
        _log(f"#{order.get('id')} replacement spawn failed: {e}")
    if got:
        _log(f"#{order.get('id')} replacement bot joined guild {order.get('guild_id')} (+{got})")
        _emit("bot.replaced", owners=_owners_of_guild(order.get("guild_id")) or None,
              guild_id=order.get("guild_id"), order_id=order.get("id"), old_uid=uid, added=got)
    else:
        _log(f"#{order.get('id')} replacement bot could not be created right now — will retry")
        try:
            asyncio.create_task(_replacement_retry(order, str(gid or ""), 1))
        except Exception:
            pass


async def _replacement_retry(order: dict, group_id: str, count: int = 1, tries: int = 6) -> int:
    """Retry a failed replacement bot with backoff (429 storms recover on their own)."""
    for i in range(max(1, int(tries))):
        await asyncio.sleep(min(60, 5 * (i + 1)))
        if order.get("status") not in ("queued", "starting", "running"):
            return 0
        try:
            got = await _spawn_replacement(order, group_id, count)
        except Exception:
            got = 0
        if got:
            _log(f"#{order.get('id')} replacement bot joined guild {order.get('guild_id')} (+{got}) after retry {i + 1}")
            _emit("bot.replaced", owners=_owners_of_guild(order.get("guild_id")) or None,
                  guild_id=order.get("guild_id"), order_id=order.get("id"), old_uid="", added=got)
            return got
    _log(f"#{order.get('id')} replacement bot failed after {tries} retries")
    return 0


async def _spawn_replacement(order: dict, group_id: str, count: int = 1) -> int:
    """Create `count` new bots and put them into the SAME squad group (same team)."""
    if count <= 0:
        return 0
    await _ensure_scheduler()
    region = _normalize_region(order["region"])
    guild_id = str(order["guild_id"])
    slots = BOT_CAPACITY.try_acquire(count)
    if slots <= 0:
        if not await _wait_bot_capacity(order):
            return 0
        slots = BOT_CAPACITY.try_acquire(count)
    if slots <= 0:
        return 0
    count = slots

    _npfx = clean_name_prefix(order.get("name_prefix")) or None
    futs = [asyncio.create_task(SCHEDULER.request(int(order["id"]), region, prefix=_npfx)) for _ in range(count)]
    accs: List[dict] = []
    try:
        for f in futs:
            try:
                acc = await f
            except Exception:
                acc = None
            if acc:
                accs.append(acc)
    finally:
        for f in futs:
            if not f.done():
                f.cancel()
    if len(accs) < count:
        try:
            BOT_CAPACITY.release(count - len(accs))
        except Exception:
            pass
    if not accs:
        return 0

    _owner = str(order.get("owner") or "")
    team_accounts = [
        {
            "uid": str(a["uid"]),
            "password": str(a["password"]),
            "account_id": str(a.get("account_id", "")),
            "nickname": str(a.get("name", "")),
            "jwt_token": str(a.get("jwt_token") or a.get("token") or ""),
            "server_url": app._normalize_server_url(a.get("server_url"), region),
            "functional_addrs": str(a.get("functional_addrs") or ""),
            "informational_addrs": str(a.get("informational_addrs") or ""),
            "server_time": int(a.get("server_time") or time.time()),
            "aes_ak": a.get("aes_ak", ""),
            "iv_i": a.get("iv_i", ""),
            "release_version": "OB56",
            "client_version": str(a.get("client_version") or "1.135.3"),
            "client_version_code": str(a.get("client_version_code") or "2019121489"),
            "owner": _owner,
        }
        for a in accs
    ]

    gid = str(group_id or "")
    if gid:
        if app.get_team_file(gid) is None:
            try:
                gid = app.save_team_file(guild_id, region, team_accounts, group_id=gid, owner=_owner)
            except Exception as e:
                _log(f"#{order.get('id')} replacement team save failed: {e}")
                BOT_CAPACITY.release(len(accs))
                return 0
            total_in_group = len(accs)
        else:
            app.append_team_accounts(gid, team_accounts)
            try:
                team = app.get_team_file(gid)
                total_in_group = len((team or {}).get("accounts") or [])
            except Exception:
                total_in_group = len(accs)
    else:
        try:
            gid = app.save_team_file(guild_id, region, team_accounts, owner=_owner)
        except Exception as e:
            _log(f"#{order.get('id')} replacement team save failed: {e}")
            BOT_CAPACITY.release(len(accs))
            return 0
        total_in_group = len(accs)

    br_engine.set_group_expected_bots(gid, max(1, total_in_group))
    try:
        BOT_STOCK.mark_joined(accs, guild_id, order.get("id"), gid)
    except Exception:
        pass
    _launch_accounts(accs, region, guild_id, gid)

    recs = [{
        "uid": str(a["uid"]),
        "account_id": str(a.get("account_id") or a["uid"]),
        "nickname": str(a.get("name") or ""),
        "group_id": gid,
        "owner": _owner,
    } for a in accs]
    for o in _guild_orders(guild_id):
        if o.get("status") not in ("queued", "starting", "running"):
            continue
        if gid not in o.setdefault("group_ids", []):
            o.setdefault("group_ids", []).append(gid)
        for rec in recs:
            _append_account(o, rec)
    _save_orders()
    _emit("bots.added", owners=_owners_of_guild(guild_id) or None,
          guild_id=guild_id, order_id=order.get("id"), added=len(accs), bots=recs,
          total_bots=int(order.get("bots", 0)))
    return len(accs)


_DEAD_REPLACE_HITS: Dict[int, List[float]] = {}


async def _on_bot_dead(uid: Any, reason: str = "") -> None:
    """br_engine: this account id can't log in / is banned / can't join the guild.

    V11: never retry the same dead id forever — retire it, put it in the failed
    bucket and bring in a DIFFERENT account id (from stock).
    """
    uid = str(uid)
    order = None
    for o in active_orders():
        for a in (o.get("accounts") or []):
            if str(a.get("uid")) == uid or str(a.get("account_id")) == uid:
                order = o
                break
        if order is not None:
            break
    if order is None:
        return
    if order.get("status") not in ("queued", "starting", "running"):
        return
    now = time.time()
    oid_k = int(order.get("id") or 0)
    hits = [t for t in _DEAD_REPLACE_HITS.get(oid_k, []) if now - t < 600.0]
    hits.append(now)
    _DEAD_REPLACE_HITS[oid_k] = hits
    if len(hits) > 25:                      # runaway replacement -> cool down instead of hammering
        await asyncio.sleep(60.0)
        _DEAD_REPLACE_HITS[oid_k] = [time.time()]
    _log(f"#{order.get('id')} bot {uid} dead ({reason}) -> retiring + new account id")
    gid = await _retire_bot(order, uid, leave_clan=False, reason=f"dead: {reason}")
    got = 0
    try:
        got = await _spawn_replacement(order, str(gid or ""), 1)
    except Exception as e:
        _log(f"#{order.get('id')} replacement spawn failed: {e}")
    if got:
        _log(f"#{order.get('id')} replacement bot joined guild {order.get('guild_id')} (+{got})")
        _emit("bot.replaced", owners=_owners_of_guild(order.get("guild_id")) or None,
              guild_id=order.get("guild_id"), order_id=order.get("id"), old_uid=uid, added=got)
    else:
        _log(f"#{order.get('id')} replacement could not be created right now — will retry")
        try:
            asyncio.create_task(_replacement_retry(order, str(gid or ""), 1))
        except Exception:
            pass


try:
    br_engine.set_team_stuck_handler(_on_team_stuck)
except Exception:
    pass
try:
    br_engine.set_bot_dead_handler(_on_bot_dead)
except Exception:
    pass


# ------------------------- AUTOLOAD EXISTING TEAMS -------------------------
async def _autoload_saved_teams() -> None:
    teams = app.load_all_team_files()
    if not teams:
        return
    active_gids = set()
    stopped_gids = set()
    for o in _STATE["orders"]:
        for g in (o.get("group_ids") or []):
            if o.get("status") in ("queued", "starting", "running"):
                active_gids.add(str(g))
            elif o.get("status") in ("stopped", "error"):
                stopped_gids.add(str(g))
    started = 0
    for team in teams:
        gid = team.get("group_id", "default")
        reg = team.get("region", "BD")
        clan = str(team.get("clan_id", ""))
        accs = team.get("accounts", [])
        if not accs:
            continue
        if team.get("active") is False:
            continue
        if str(gid) in stopped_gids and str(gid) not in active_gids:
            continue
        try:
            br_engine.set_group_expected_bots(gid, len(accs))
        except Exception:
            pass
        for a in accs:
            uid = str(a.get("uid"))
            pwd = str(a.get("password"))
            if not uid or not pwd or uid in app.bot_state.account_workers:
                continue
            if BOT_CAPACITY.try_acquire(1) <= 0:
                _log(f"Auto-resume paused — live bot limit ({MAX_LIVE_BOTS}) reached")
                break
            try:
                acc_id = str(a.get("account_id") or uid)
                app.bot_state.register_account(
                    uid=acc_id,
                    nickname=str(a.get("nickname") or f"{BOT_PREFIX}-{uid[-4:]}"),
                    region=reg,
                    level=int(a.get("level", 2) or 2),
                    exp=int(a.get("exp", 48) or 48),
                    likes=0,
                    token=a.get("jwt_token") or a.get("token"),
                    auth_uid=uid,
                    group_id=gid,
                    clan_id=clan,
                )
                app.bot_state.update_status(acc_id, "CONNECTING", 0)
                task = asyncio.create_task(br_engine.account_loop_guest(
                    uid, pwd, region_override=reg, clan_override=clan, group_id=gid
                ))
                app.bot_state.account_workers[uid] = task
                started += 1
            except Exception:
                try:
                    BOT_CAPACITY.release(1)
                except Exception:
                    pass
        # register an order record for teams that don't have one
        known = set()
        for o in _STATE["orders"]:
            known.update(o.get("group_ids", []))
        if gid not in known:
            size = len(accs)
            mode_name = "SQUAD" if size >= 4 else ("DUO" if size == 2 else "SOLO")
            oid = int(_STATE["next_id"])
            _STATE["next_id"] = oid + 1
            _auto_order = {
                "id": oid,
                "region": reg,
                "guild_id": clan,
                "mode": mode_name,
                "team_size": size,
                "status": "running",
                "created_at": float(team.get("created_at") or time.time()),
                "target_bots": size,
                "group_ids": [gid],
                "accounts": [
                    {
                        "uid": str(a.get("uid")),
                        "account_id": str(a.get("account_id") or a.get("uid")),
                        "nickname": str(a.get("nickname") or ""),
                        "group_id": gid,
                    }
                    for a in accs
                ],
                "bots": size,
                "error": "",
            }
            _STATE["orders"].append(_auto_order)
            _index_order(_auto_order)
        if started:
            _log(f"Auto-resumed {started} saved bots")
    _save_orders()


# ------------------------- LIVE STATS -------------------------
def _read_clan_state() -> set:
    if not os.path.exists(CLAN_STATE_FILE):
        return set()
    try:
        with open(CLAN_STATE_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, list):
            return {str(x) for x in d}
        if isinstance(d, dict):
            return {str(k) for k in d.keys()}
    except Exception:
        pass
    return set()


def _guild_stats(clan_id: str) -> dict:
    cid = str(clan_id)
    hist = app._load_clan_history()
    ch = hist.get(cid, {}) or {}
    cache = app._clan_info_cache.get(cid, {}) or {}
    latest = dict(cache.get("data") or ch.get("last_info") or {})
    cur_t = int(latest.get("total_glory", 0) or 0)
    init_t = int(ch.get("initial_total_glory") or 0)
    gained = max(0, cur_t - init_t) if init_t > 0 else 0
    mg = ch.get("member_glory") or {}
    return {
        "total": cur_t,
        "gained": gained,
        "members": int(latest.get("member_count", 0) or 0),
        "capacity": int(latest.get("capacity", 55) or 55),
        "member_glory": mg,
        "matches": int((_STATE.get("guild_matches") or {}).get(cid, 0)) or sum(int(o.get("matches") or 0) for o in _guild_orders(cid)),
        "name": str(latest.get("clan_name") or ""),
        "level": int(latest.get("level", 1) or 1),
        "weekly_glory": int(latest.get("weekly_glory", 0) or 0),
        "sync_ok": bool(latest.get("sync_ok")),
        "updated_at": int(latest.get("updated_at", 0) or 0),
    }


def _collect_stats() -> dict:
    accs = list(app.bot_state.accounts.values())
    online = 0
    playing = 0
    total_matches = 0
    active_matches = 0
    for a in accs:
        st = str(a.get("status", "")).upper()
        if not a.get("is_paused") and any(k in st for k in ("ONLINE", "IN_MATCH", "SEARCHING", "IN_TEAM", "JOINING", "CONNECTING")):
            online += 1
        am = int(a.get("active_matches", 0) or 0)
        active_matches += am
        if am > 0 or st in ("IN_MATCH", "SEARCHING"):
            playing += 1
        total_matches += int(a.get("matches", 0) or 0)

    clan_state = _read_clan_state()
    hist = app._load_clan_history()
    joined = 0
    for a in accs:
        au = str(a.get("auth_uid") or "")
        gu = str(a.get("uid") or "")
        cid = str(a.get("clan_id") or "")
        mg = (hist.get(cid, {}) or {}).get("member_glory", {}) or {}
        if au in clan_state or gu in clan_state or au in mg or gu in mg:
            joined += 1

    # glory gained (unique guilds from orders)
    guilds = {}
    for o in _STATE["orders"]:
        if o.get("status") in ("running", "starting") and o.get("guild_id"):
            guilds[str(o["guild_id"])] = _guild_stats(str(o["guild_id"]))
    total_gained = sum(g.get("gained", 0) for g in guilds.values())
    total_glory = sum(g.get("total", 0) for g in guilds.values())

    active_orders = [o for o in _STATE["orders"] if o.get("status") in ("queued", "starting", "running")]
    try:
        stock_counts = BOT_STOCK.quick_counts()
    except Exception:
        stock_counts = {}
    return {
        "bots": len(accs),
        "online": online,
        "playing": playing,
        "joined": joined,
        "matches": total_matches,
        "active_matches": active_matches,
        "gained": total_gained,
        "total_glory": total_glory,
        "guilds": guilds,
        "active_orders": active_orders,
        "uptime": max(1, int(time.time() - _STATE["started_at"])),
        "stock": stock_counts,
    }


def _fmt_uptime(sec: int) -> str:
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def _render_header(title: str = "") -> None:
    w = 62
    print(_clr("╔" + "═" * w + "╗", "cyan"))
    print(_clr("║" + "  S H   W E B L A B   ·   G L O R Y   E N G I N E".ljust(w) + "║", "cyan"))
    print(_clr("╚" + "═" * w + "╝", "cyan"))
    if title:
        print(_clr(f"  {title}", "bold"))


def _render_dashboard() -> None:
    _clear()
    _render_header("TERMINAL LIVE DASHBOARD")
    st = _collect_stats()
    print()
    print(f"  {_clr('Uptime', 'gray')}: {_clr(_fmt_uptime(st['uptime']), 'green')}    "
          f"{_clr('Order Slots', 'gray')}: {_clr(str(len(st['active_orders'])) + ' / ' + str(MAX_ORDER_SLOTS), 'yellow')}")
    print(f"  {_clr('Bots', 'gray')}: {st['bots']}   "
          f"{_clr('Online', 'gray')}: {st['online']}   "
          f"{_clr('Playing', 'gray')}: {_clr(st['playing'], 'mag')}   "
          f"{_clr('Joined Guild', 'gray')}: {_clr(st['joined'], 'green')}")
    print(f"  {_clr('Glory Gained', 'gray')}: {_clr('+' + str(st['gained']), 'green')}   "
          f"{_clr('Guild Total Glory', 'gray')}: {st['total_glory']}   "
          f"{_clr('Matches', 'gray')}: {st['matches']}")
    try:
        _sch = scheduler_stats()
        print(f"  {_clr('Queue', 'gray')}: {_sch['queue']['pending_bots']}   "
              f"{_clr('Gen', 'gray')}: {_sch['queue']['generated']} ok / {_sch['queue']['failed']} fail   "
              f"{_clr('Rate', 'gray')}: {_sch['queue']['per_min']}/min   "
              f"{_clr('Pool', 'gray')}: {_sch['pool']['size']}/{_sch['pool']['target']}   "
              f"{_clr('Live Cap', 'gray')}: {_sch['capacity']['limit']}")
    except Exception:
        pass
    try:
        _sc = BOT_STOCK.quick_counts()
        print(f"  {_clr('Stock', 'gray')}: {_clr(str(_sc['available']) + ' ready', 'green')}   "
              f"{_clr('Joined', 'gray')}: {_sc['joined']}   "
              f"{_clr('Failed', 'gray')}: {_sc['failed']} (retry {_sc['failed_retrying']} / dead {_sc['failed_dead']})   "
              f"{_clr('Today', 'gray')}: {_sc['generated_today']}/{_sc['daily_target']}")
    except Exception:
        pass
    print()
    print(_clr("  ORDERS", "bold"))
    print(_clr("  " + "─" * 66, "gray"))
    if not st["active_orders"]:
        print(_clr("  (no active orders yet — press ENTER to open menu and start one)", "gray"))
    else:
        for o in st["active_orders"][-12:]:
            gid = str(o.get("guild_id"))
            gs = st["guilds"].get(gid, {})
            age = _fmt_uptime(max(0, int(time.time() - float(o.get("created_at") or time.time()))))
            status = str(o.get("status", "")).upper()
            scol = "green" if status == "RUNNING" else ("yellow" if status == "STARTING" else "red")
            print(f"  #{o.get('id')}  {_clr(str(o.get('region')), 'cyan')}  "
                  f"Guild {gid}  {_clr(str(o.get('mode')), 'yellow')}  "
                  f"Bots {o.get('bots', len(o.get('accounts', [])))}/{o.get('target_bots', 0)}  "
                  f"Joined {gs.get('members', 0)}/{gs.get('capacity', 0)}  "
                  f"Glory +{gs.get('gained', 0)}  "
                  f"{_clr(status, scol)}  {_clr(age, 'gray')}")
    print()
    print(_clr("  LIVE LOG", "bold"))
    print(_clr("  " + "─" * 66, "gray"))
    for line in list(_STATE["log"])[-8:]:
        print(_clr("  " + line, "gray"))
    print()
    print(_clr("  Press ENTER to return to menu...", "dim"))


async def _live_dashboard() -> None:
    loop = asyncio.get_running_loop()
    input_task = loop.run_in_executor(None, sys.stdin.readline)
    while True:
        _render_dashboard()
        await asyncio.sleep(2.0)
        if input_task.done():
            try:
                input_task.result()
            except Exception:
                pass
            break


# ------------------------- MENU / WIZARD -------------------------
class _InputClosed(Exception):
    """Raised when stdin is closed (EOF) — exit the terminal cleanly."""


async def _ask(prompt: str = "") -> str:
    loop = asyncio.get_running_loop()
    try:
        return (await loop.run_in_executor(None, input, prompt)).strip()
    except EOFError:
        raise _InputClosed()


async def _new_order_wizard() -> Optional[dict]:
    _clear()
    _render_header("NEW GLORY ORDER")

    print("\n  " + _clr("SELECT REGION", "bold"))
    for i, (code, name) in enumerate(REGIONS, 1):
        print(f"   {_clr(f'{i:2d}', 'cyan')}) {code:<7} {name}")
    code = ""
    while True:
        sel = await _ask("\n  Select region number: ")
        if sel.lower() in ("0", "q", "back"):
            return None
        if sel.isdigit() and 1 <= int(sel) <= len(REGIONS):
            code = REGIONS[int(sel) - 1][0]
            break
        print(_clr("  Invalid choice — try again.", "red"))

    guild_id = ""
    while not guild_id:
        guild_id = await _ask(f"  Enter Guild ID ({code}): ")
        if not guild_id.isdigit():
            print(_clr("  Guild ID must be digits only.", "red"))
            guild_id = ""

    print("\n  " + _clr("SELECT MODE", "bold"))
    for k, (name, size) in MODES.items():
        note = {"SQUAD": "4 bots per match", "SOLO": "1 bot per match", "DUO": "2 bots per match"}[name]
        print(f"   {_clr(k, 'cyan')}) {name:<6} ({note})")
    mode = None
    while mode is None:
        m = await _ask("  Select mode [1-3]: ")
        if m in MODES:
            mode = MODES[m]
        else:
            print(_clr("  Invalid choice — try again.", "red"))

    active_count = len([o for o in _STATE["orders"] if o.get("status") in ("queued", "starting", "running")])
    if active_count >= MAX_ORDER_SLOTS:
        print(_clr(f"\n  All {MAX_ORDER_SLOTS} order slots are busy. Wait for one to finish.", "red"))
        await _ask("  Press ENTER...")
        return None

    confirm = await _ask(
        f"\n  Region: {code} | Guild: {guild_id} | Mode: {mode[0]} ({mode[1]} bots)\n"
        f"  Press ENTER to launch (anything else to cancel): "
    )
    if confirm.strip():
        return None

    oid = int(_STATE["next_id"])
    _STATE["next_id"] = oid + 1
    order = {
        "id": oid,
        "region": code,
        "guild_id": str(guild_id),
        "mode": mode[0],
        "team_size": int(mode[1]),
        "status": "queued",
        "created_at": time.time(),
        "target_bots": int(mode[1]),
        "requested_bots": None,
        "auto_fill": True,
        "client_id": "terminal",
        "group_ids": [],
        "accounts": [],
        "bots": 0,
        "error": "",
    }
    _STATE["orders"].append(order)
    _index_order(order)
    _save_orders()
    _log(f"#{oid} order created — {code} | Guild {guild_id} | {mode[0]}")
    asyncio.create_task(_order_worker(order))
    print(_clr(f"\n  Order #{oid} launched! Bots: {BOT_PREFIX}-N naming | FREE | auto-fill guild.", "green"))
    await asyncio.sleep(1.2)
    await _live_dashboard()
    return order


async def _stop_order_menu() -> None:
    _clear()
    _render_header("STOP ORDER")
    active = [o for o in _STATE["orders"] if o.get("status") in ("queued", "starting", "running")]
    if not active:
        print("\n  No active orders to stop.")
        await _ask("  Press ENTER...")
        return
    print()
    for i, o in enumerate(active, 1):
        print(f"   {i}) #{o.get('id')}  {o.get('region')}  Guild {o.get('guild_id')}  "
              f"{o.get('mode')}  bots {o.get('bots', 0)}  [{o.get('status')}]")
    sel = await _ask("\n  Select order number to stop (0 = cancel): ")
    if not sel.isdigit() or not (1 <= int(sel) <= len(active)):
        return
    order = active[int(sel) - 1]
    await _stop_order(order)
    print(_clr(f"\n  Order #{order.get('id')} stopped.", "yellow"))
    await _ask("  Press ENTER...")


async def _stop_order(order: dict, reason: str = "stopped by user") -> None:
    order["status"] = "stopped"
    order["stop_reason"] = reason
    guild_id = str(order.get("guild_id") or "")
    others = [o for o in active_orders()
              if str(o.get("guild_id")) == guild_id and o is not order]
    if others:
        _save_orders()
        _log(f"#{order.get('id')} {reason} — guild still served by order #{others[0].get('id')}")
        _emit("order.stopped", owners=[order.get("owner")] if order.get("owner") else _owners_of_guild(guild_id),
              order_id=order.get("id"), guild_id=guild_id, reason=reason, bots_kept=True)
        return
    freed = 0
    for gid in order.get("group_ids", []):
        try:
            team = app.get_team_file(str(gid))
        except Exception:
            team = None
        try:
            br_engine.reset_team_search_state(str(gid))
        except Exception:
            pass
        accs = list((team or {}).get("accounts", []) or [])
        if not accs:
            accs = [a for a in order.get("accounts", []) if str(a.get("group_id")) == str(gid)]
        for a in accs:
            uid = str(a.get("uid") or "")
            aid = str(a.get("account_id") or "")
            keys = {uid, aid, app.bot_state.auth_to_game_id.get(uid), app.bot_state.game_to_auth_id.get(aid)}
            for k in keys:
                if not k:
                    continue
                try:
                    br_engine.cancel_matches_for_uid(k)
                except Exception:
                    pass
                w = app.bot_state.account_workers.pop(k, None)
                if w:
                    freed += 1
                    try:
                        w.cancel()
                    except Exception:
                        pass
                app.bot_state.accounts.pop(k, None)
        # keep the team file so the same bots can be brought back later
        try:
            app.set_team_file_active(gid, False)
        except Exception:
            pass
    try:
        app._invalidate_teams_memo()
    except Exception:
        pass
    if freed:
        try:
            BOT_CAPACITY.release(freed)
        except Exception:
            pass
    _save_orders()
    _log(f"#{order.get('id')} {reason}")
    _emit("order.stopped", owners=[order.get("owner")] if order.get("owner") else None,
          order_id=order.get("id"), guild_id=guild_id, reason=reason, bots_kept=False)


# ------------------------- V10 HEALTH: match accounting + squad watchdog -------------------------
_RELAUNCH_STATE: Dict[str, dict] = {}
_REFRESH_CURSOR = {"i": 0}


def _on_bot_match(uid: Any) -> None:
    """Called from BotState.increment_match — accurate per-order / per-guild accounting."""
    uid = str(uid or "")
    try:
        acc = app.bot_state.get_account(uid) or {}
        gid = str(acc.get("clan_id") or "")
        if not gid:
            return
        now = time.time()
        gm = _STATE.setdefault("guild_matches", {})
        gm[gid] = int(gm.get(gid, 0)) + 1
        for o in _guild_orders(gid):
            if o.get("status") not in ("queued", "starting", "running"):
                continue
            hit = any(str(a.get("uid")) == uid or str(a.get("account_id")) == uid
                      for a in (o.get("accounts") or []))
            if not hit:
                continue
            o["matches"] = int(o.get("matches") or 0) + 1
            o["last_match_at"] = now
            break  # shared guild -> the match is counted ONCE
        _save_orders()
        # V12: pull fresh guild glory right after a match so a played match
        # shows up in glory accounting immediately (not only on the 20s refresh).
        try:
            asyncio.create_task(app.fetch_clan_info_live(
                gid, region=str(acc.get("region") or "BD"), force=True
            ))
        except Exception:
            pass
    except Exception:
        pass


async def _restart_order_workers(order: dict) -> int:
    """Re-login every bot of an order (cancel worker -> invalidate session -> relaunch)."""
    guild_id = str(order.get("guild_id") or "")
    region = _normalize_region(order.get("region"))
    restarted = 0
    for a in list(order.get("accounts") or []):
        uid = str(a.get("uid") or "")
        if not uid:
            continue
        w = app.bot_state.account_workers.pop(uid, None)
        if w is not None:
            try:
                w.cancel()
            except Exception:
                pass
        try:
            br_engine.cancel_matches_for_uid(uid)
        except Exception:
            pass
        try:
            app.cache_invalidate(uid)
        except Exception:
            pass
        try:
            br_engine._clan_state_remove(uid)
        except Exception:
            pass
        rec = None
        for t in app.team_files_for_clan(guild_id):
            for _ta in (t.get("accounts") or []):
                if str(_ta.get("uid")) == uid:
                    rec = (_ta, str(t.get("group_id") or ""), len(t.get("accounts") or []))
                    break
            if rec:
                break
        if not rec or not rec[0].get("password"):
            continue
        try:
            br_engine.set_group_expected_bots(rec[1] or guild_id, max(1, int(rec[2] or 1)))
            _launch_accounts([dict(rec[0])], region, guild_id, rec[1] or guild_id)
            restarted += 1
        except Exception:
            pass
    return restarted


async def _squad_watchdog() -> None:
    """Keep squads alive: relaunch dead workers, replace repeat offenders, repair stalls.

    This is the safety net for "bot joined the guild + shows online but never
    plays a match": a dead worker or a stuck squad gets reconnected/replaced.
    """
    now = time.time()
    for order in list(active_orders()):
        if order.get("status") not in ("running", "starting"):
            continue
        guild_id = str(order.get("guild_id") or "")
        region = _normalize_region(order.get("region"))
        for a in list(order.get("accounts") or []):
            uid = str(a.get("uid") or "")
            if not uid:
                continue
            w = app.bot_state.account_workers.get(uid)
            if w is not None and not w.done():
                continue
            prev = _RELAUNCH_STATE.get(uid)
            if prev and (now - float(prev.get("last") or 0)) < SQUAD_REPAIR_GRACE:
                continue
            fails = (int(prev.get("fails") or 0) + 1) if prev else 0
            if fails >= RELAUNCH_MAX_FAILS:
                _RELAUNCH_STATE.pop(uid, None)
                _log(f"#{order.get('id')} bot {uid} worker keeps dying -> replacing")
                try:
                    await _on_team_stuck(uid, None, "worker keeps dying")
                except Exception:
                    pass
                continue
            rec = None
            for t in app.team_files_for_clan(guild_id):
                for _ta in (t.get("accounts") or []):
                    if str(_ta.get("uid")) == uid:
                        rec = (_ta, str(t.get("group_id") or ""), len(t.get("accounts") or []))
                        break
                if rec:
                    break
            if not rec or not rec[0].get("password"):
                _RELAUNCH_STATE[uid] = {"last": now, "fails": fails}
                continue
            if BOT_CAPACITY.try_acquire(1) <= 0:
                continue
            try:
                br_engine.set_group_expected_bots(rec[1] or guild_id, max(1, int(rec[2] or 1)))
                _launch_accounts([dict(rec[0])], region, guild_id, rec[1] or guild_id)
                _RELAUNCH_STATE[uid] = {"last": now, "fails": fails}
                _log(f"#{order.get('id')} bot {uid} worker was dead -> relaunched")
            except Exception as e:
                try:
                    BOT_CAPACITY.release(1)
                except Exception:
                    pass
                _RELAUNCH_STATE[uid] = {"last": now, "fails": fails}
                _log(f"#{order.get('id')} relaunch failed: {e}")

        if order.get("status") == "running" and int(order.get("bots") or 0) > 0:
            last_ok = max(
                float(order.get("last_match_at") or 0),
                float(order.get("started_at") or 0),
                float(order.get("created_at") or 0),
            )
            last_try = float(order.get("last_restart_at") or 0)
            if (now - last_ok) >= STALL_RESTART_SECONDS and (now - last_try) >= STALL_RESTART_SECONDS:
                order["last_restart_at"] = now
                order["last_match_at"] = now
                order["restarts"] = int(order.get("restarts") or 0) + 1
                _log(f"#{order.get('id')} no match for {int(STALL_RESTART_SECONDS)}s -> reconnecting squad")
                try:
                    await _restart_order_workers(order)
                except Exception:
                    pass
                _save_orders()
    # prune old relaunch records
    if len(_RELAUNCH_STATE) > 50000:
        for k in [k for k, v in _RELAUNCH_STATE.items() if now - float(v.get("last") or 0) > 3600]:
            _RELAUNCH_STATE.pop(k, None)

    if _RELAUNCH_STATE and len(_RELAUNCH_STATE) > 20000:
        _RELAUNCH_STATE.clear()


try:
    app.bot_state.on_match_counted_cb = _on_bot_match
except Exception:
    pass


async def _refresh_loop() -> None:
    sem = asyncio.Semaphore(GUILD_REFRESH_CONCURRENCY)

    async def _one(cid: str, reg: str) -> None:
        async with sem:
            try:
                await asyncio.wait_for(app.fetch_clan_info_live(cid, region=reg, force=True), timeout=20.0)
            except Exception:
                pass
            try:
                gs = _guild_stats(cid)
                _emit("guild.updated", owners=_owners_of_guild(cid) or None,
                      guild_id=cid, guild=gs)
            except Exception:
                pass

    while True:
        try:
            # V11: make sure the shared scheduler + the bot stock filler are alive
            try:
                await _ensure_scheduler()
                _ensure_stock_tasks()
            except Exception:
                pass
            # heal any leaked "playing" counter (bot no longer has a live match)
            try:
                await br_engine.reconcile_match_counters()
            except Exception:
                pass
            try:
                await _squad_watchdog()
            except Exception:
                pass
            seen = {}
            for o in _STATE["orders"]:
                if o.get("status") in ("running", "starting") and o.get("guild_id"):
                    seen[str(o["guild_id"])] = o.get("region") or "BD"
            items = list(seen.items())
            if items:
                # round-robin batches: 5000 guilds get refreshed without one-by-one waits
                n = len(items)
                batch = min(GUILD_REFRESH_BATCH, n)
                start = _REFRESH_CURSOR["i"] % n
                chosen = [items[(start + i) % n] for i in range(batch)]
                _REFRESH_CURSOR["i"] = (start + batch) % n
                await asyncio.gather(*[_one(cid, reg) for cid, reg in chosen],
                                     return_exceptions=True)
            try:
                st = _collect_stats()
                _emit("stats", owners=None, stats={
                    "bots": st.get("bots"), "online": st.get("online"),
                    "playing": st.get("playing"), "joined": st.get("joined"),
                    "matches": st.get("matches"), "glory_gained": st.get("gained"),
                    "active_orders": len(st.get("active_orders") or []),
                })
            except Exception:
                pass
        except asyncio.CancelledError:
            break
        except Exception:
            pass
        await asyncio.sleep(REFRESH_EVERY)


# ------------------------- MAIN -------------------------
async def run_terminal() -> None:
    _load_orders()
    await _autoload_saved_teams()
    refresh_task = asyncio.create_task(_refresh_loop())
    flush_task = asyncio.create_task(_orders_flush_loop())

    try:
        while True:
            _clear()
            _render_header("TERMINAL CONTROL")
            st = _collect_stats()
            print()
            print(f"  {_clr('Uptime', 'gray')}: {_fmt_uptime(st['uptime'])}   "
                  f"{_clr('Slots', 'gray')}: {len(st['active_orders'])}/{MAX_ORDER_SLOTS}   "
                  f"{_clr('Bots', 'gray')}: {st['bots']}   "
                  f"{_clr('Playing', 'gray')}: {st['playing']}   "
                  f"{_clr('Joined', 'gray')}: {st['joined']}   "
                  f"{_clr('Glory', 'gray')}: +{st['gained']}")
            print()
            print(_clr("  [1] NEW GLORY ORDER", "green"))
            print(_clr("  [2] LIVE DASHBOARD", "cyan"))
            print(_clr("  [3] STOP ORDER", "yellow"))
            print(_clr("  [4] EXIT", "red"))
            print()
            choice = await _ask("  Select [1-4]: ")

            if choice == "1":
                await _new_order_wizard()
            elif choice == "2":
                await _live_dashboard()
            elif choice == "3":
                await _stop_order_menu()
            elif choice in ("4", "q", "exit", "0"):
                break
    except _InputClosed:
        pass
    finally:
        refresh_task.cancel()
        flush_task.cancel()
        _save_orders_now()
        try:
            import store as _st
            _st.flush_all()
        except Exception:
            pass


if __name__ == "__main__":
    try:
        asyncio.run(run_terminal())
    except KeyboardInterrupt:
        print()
        print(_clr("  SH WEBLAB stopped.", "yellow"))
    finally:
        try:
            br_engine.shutdown_udp_shards()
        except Exception:
            pass
