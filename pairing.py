# -*- coding: utf-8 -*-
"""SH WEBLAB — V12 SQUAD PAIRING (admin API).

Admin decides **which bot plays together with which bot** in a guild.

Stored in `pairing.json`:

    {
      "guilds": {
        "<guild_id>": {
          "region": "BD",
          "team_size": 4,
          "teams": [
            {"name": "A", "bots": ["<uid|nickname|account_id>", ...]},
            {"name": "B", "bots": ["...", "..."]}
          ],
          "updated_at": 1700000000.0
        }
      }
    }

Every name may be a bot uid, account_id or nickname (case-insensitive).
Bots that are not listed in any team are still used: they fill the gaps of the
listed teams first, then the rest is split into normal teams of `team_size`.

This module is pure storage + planning (no network / no worker code) so it can
be imported from api_server.py, sh_weblab.py and app.py without cycles.
"""

import os
import threading
import time
from typing import Any, Dict, List, Optional

import store as _store

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
PAIRING_FILE = os.path.join(CURRENT_DIR, "pairing.json")

MAX_TEAMS = 5000
MAX_BOTS_PER_TEAM = 8

_LOCK = threading.RLock()
_STORE = _store.register(_store.DebouncedStore(
    PAIRING_FILE,
    default_factory=lambda: {"guilds": {}},
    min_interval=1.0,
))


def _norm_gid(guild_id: Any) -> str:
    return str(guild_id or "").strip()


def _clean_bot_token(tok: Any) -> str:
    return str(tok or "").strip()


def normalize_teams(raw: Any) -> List[Dict[str, Any]]:
    """Accept many shapes and return [{'name': 'A', 'bots': ['...']}, ...].

    Accepted:
      ["uid1", "uid2", ...]                       -> one team
      [["uid1","uid2"], ["uid3","uid4"]]          -> one team per list
      [{"name": "A", "bots": [...]}, ...]
      {"A": ["uid1","uid2"], "B": [...]}          -> dict of teams
      [{"team": "A", "bids": [...]}]              -> aliases
    """
    teams: List[Dict[str, Any]] = []
    if raw is None:
        return teams
    if isinstance(raw, dict):
        # {"A": [...], "B": [...]}  or  {"name": "...", "bots": [...]}
        if "bots" in raw or "uids" in raw or "team" in raw or "members" in raw:
            raw = [raw]
        else:
            raw = [{"name": str(k), "bots": v} for k, v in raw.items()]
    if not isinstance(raw, (list, tuple)):
        return teams
    # flat list of strings -> ONE team
    if raw and all(not isinstance(x, (list, tuple, dict)) for x in raw):
        raw = [list(raw)]
    for i, t in enumerate(raw):
        name = ""
        bots_raw: Any = None
        if isinstance(t, dict):
            name = str(t.get("name") or t.get("team") or t.get("id") or "").strip()
            for k in ("bots", "uids", "members", "players", "bids", "accounts"):
                if t.get(k) is not None:
                    bots_raw = t.get(k)
                    break
        elif isinstance(t, (list, tuple)):
            bots_raw = list(t)
        elif isinstance(t, str):
            bots_raw = [t]
        if bots_raw is None:
            continue
        if isinstance(bots_raw, str):
            bots_raw = [x for x in bots_raw.replace("\n", ",").split(",")]
        if not isinstance(bots_raw, (list, tuple)):
            continue
        bots = []
        for b in bots_raw:
            tok = _clean_bot_token(b)
            if tok and tok not in bots:
                bots.append(tok)
        if not bots:
            continue
        if len(bots) > MAX_BOTS_PER_TEAM:
            bots = bots[:MAX_BOTS_PER_TEAM]
        teams.append({"name": name or _team_letter(i), "bots": bots})
        if len(teams) >= MAX_TEAMS:
            break
    return teams


def _team_letter(i: int) -> str:
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    if i < 26:
        return letters[i]
    return f"T{i + 1}"


# ------------------------- storage -------------------------
def set_pairing(guild_id: Any, teams: Any, region: Optional[str] = None,
                team_size: Any = None) -> Dict[str, Any]:
    gid = _norm_gid(guild_id)
    if not gid:
        raise ValueError("guild_id is required")
    norm = normalize_teams(teams)
    if not norm:
        raise ValueError("teams is empty — send [['uid1','uid2'], ...] or [{'name':'A','bots':[...]}]")
    ts = 4
    try:
        if team_size not in (None, ""):
            ts = int(team_size)
    except Exception:
        ts = 4
    ts = max(1, min(4, ts))
    rec = {
        "region": (str(region).strip().upper() if region else ""),
        "team_size": ts,
        "teams": norm,
        "updated_at": time.time(),
    }
    with _LOCK:
        data = _STORE.data()
        if not isinstance(data, dict):
            data = {"guilds": {}}
        data.setdefault("guilds", {})[gid] = rec
        _STORE.replace(data)
        _STORE.flush(force=True)
    return {"guild_id": gid, **rec}


def get_pairing(guild_id: Any) -> Optional[Dict[str, Any]]:
    gid = _norm_gid(guild_id)
    with _LOCK:
        data = _STORE.data() or {}
        rec = (data.get("guilds") or {}).get(gid)
        return dict(rec) if rec else None


def delete_pairing(guild_id: Any) -> bool:
    gid = _norm_gid(guild_id)
    with _LOCK:
        data = _STORE.data() or {}
        g = data.get("guilds") or {}
        if gid in g:
            g.pop(gid, None)
            _STORE.replace(data)
            _STORE.flush(force=True)
            return True
    return False


def list_pairings() -> List[Dict[str, Any]]:
    with _LOCK:
        data = _STORE.data() or {}
        out = []
        for gid, rec in (data.get("guilds") or {}).items():
            r = dict(rec or {})
            r["guild_id"] = gid
            out.append(r)
        out.sort(key=lambda r: float(r.get("updated_at") or 0), reverse=True)
        return out


# ------------------------- planning -------------------------
def _bot_keys(b: Dict[str, Any]) -> List[str]:
    keys = []
    for k in ("uid", "account_id", "nickname", "name"):
        v = str(b.get(k) or "").strip().lower()
        if v and v not in keys:
            keys.append(v)
    return keys


def build_index(bots: List[Dict[str, Any]]) -> Dict[str, str]:
    """lowercase(uid|account_id|nickname|name) -> uid"""
    idx: Dict[str, str] = {}
    for b in bots:
        uid = str(b.get("uid") or "")
        if not uid:
            continue
        for k in _bot_keys(b):
            idx.setdefault(k, uid)
    return idx


def plan_groups(teams: List[Dict[str, Any]], bots: List[Dict[str, Any]],
                team_size: int = 4) -> Dict[str, Any]:
    """Turn a pairing config + the guild's bots into concrete teams.

    Returns:
      groups: [{'name': str, 'bots': [bot dict, ...], 'pairing': bool}, ...]
      unmatched: [tokens from pairing that matched no bot]   (kept for the report)
      leftover:  [bots that could not be placed]
    """
    ts = max(1, min(4, int(team_size or 4)))
    by_uid: Dict[str, Dict[str, Any]] = {}
    for b in bots or []:
        uid = str(b.get("uid") or "")
        if uid:
            by_uid[uid] = b
    idx = build_index(bots)
    used: set = set()
    groups: List[Dict[str, Any]] = []
    unmatched: List[str] = []

    for t in (teams or []):
        names = list(t.get("bots") or [])
        tname = str(t.get("name") or "")
        picked: List[Dict[str, Any]] = []
        for tok in names:
            key = str(tok or "").strip().lower()
            uid = idx.get(key)
            if not uid:
                # try a prefix match (nickname typed without the random suffix)
                if len(key) >= 3:
                    cand = [u for k, u in idx.items() if k.startswith(key) and u not in used]
                    if len(cand) == 1:
                        uid = cand[0]
                if not uid:
                    unmatched.append(str(tok))
                    continue
            if uid in used or uid not in by_uid:
                continue
            used.add(uid)
            picked.append(by_uid[uid])
        if not picked:
            continue
        # keep the admin's pairing order; split big teams in team_size chunks
        for j in range(0, len(picked), ts):
            chunk = picked[j:j + ts]
            nm = tname if j == 0 else f"{tname or _team_letter(len(groups))}+{j // ts + 1}"
            groups.append({"name": nm, "bots": chunk, "pairing": True})

    # fill incomplete pairing groups with leftover bots (keeps the pairing intact)
    leftover = [by_uid[u] for u in by_uid if u not in used]
    li = 0
    for g in groups:
        while len(g["bots"]) < ts and li < len(leftover):
            b = leftover[li]
            li += 1
            used.add(str(b.get("uid")))
            g["bots"].append(b)

    # remaining bots -> normal teams (all at once = they start playing immediately)
    rest = leftover[li:]
    for j in range(0, len(rest), ts):
        chunk = rest[j:j + ts]
        for b in chunk:
            used.add(str(b.get("uid")))
        groups.append({
            "name": _team_letter(len(groups)),
            "bots": chunk,
            "pairing": False,
        })

    return {
        "groups": groups,
        "unmatched": unmatched,
        "leftover": [],
        "team_size": ts,
        "bots_total": len(by_uid),
        "bots_used": len(used),
    }


def snapshot() -> Dict[str, Any]:
    return {"count": len(list_pairings()), "guilds": list_pairings()}
