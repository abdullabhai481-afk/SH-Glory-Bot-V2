# -*- coding: utf-8 -*-
"""
SH WEBLAB API v2 — minimal Python client example.

Install:  pip install requests
Run:      edit BASE / USERNAME below, then:  python examples/api_client.py
"""

import json
import time

import requests

BASE = "http://YOUR_VPS_IP:8080"      # e.g. http://1.2.3.4:8080
USERNAME = "rahim"                     # your username (or use API_KEY below)
API_KEY = ""                           # optional: key from /users/register

HEADERS = {"Content-Type": "application/json"}
if API_KEY:
    HEADERS["X-API-Key"] = API_KEY
else:
    HEADERS["X-Username"] = USERNAME


def register(username: str, password: str = "") -> dict:
    r = requests.post(f"{BASE}/api/v1/users/register",
                      json={"username": username, "password": password}, timeout=30)
    r.raise_for_status()
    return r.json()


def me() -> dict:
    r = requests.get(f"{BASE}/api/v1/me", headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json()


def check_guild(guild_id: str, region: str = "BD") -> dict:
    """Does this guild exist? Does it already have bots?"""
    r = requests.get(f"{BASE}/api/v1/guild/{guild_id}",
                     params={"region": region}, headers=HEADERS, timeout=60)
    r.raise_for_status()
    return r.json()


def start_order(region: str, guild_id: str, mode: str = "SQUAD",
                bots: int | None = 20, auto_fill: bool = False,
                name_prefix: str = "", teams=None,
                auto_pair: bool | None = None) -> dict:
    """Start a glory order. Same guild again -> existing bots are reused.

    V12: `name_prefix` -> bot names <prefix><random4>; `teams` -> pairing for
    this guild (saved right away and applied automatically when bots are in).
    """
    body = {
        "region": region,
        "guild_id": str(guild_id),
        "mode": mode,
        "bots": bots,
        "auto_fill": auto_fill,
        "client_id": "python-example",
    }
    if name_prefix:
        body["name_prefix"] = name_prefix
    if teams is not None:
        body["teams"] = teams
    if auto_pair is not None:
        body["auto_pair"] = bool(auto_pair)
    r = requests.post(f"{BASE}/api/v1/orders", json=body, headers=HEADERS, timeout=60)
    r.raise_for_status()
    return r.json()


def get_order(order_id: int) -> dict:
    r = requests.get(f"{BASE}/api/v1/orders/{order_id}", headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json()


def stop_order(order_id: int) -> dict:
    r = requests.post(f"{BASE}/api/v1/orders/{order_id}/stop", headers=HEADERS, timeout=60)
    r.raise_for_status()
    return r.json()


def stats() -> dict:
    r = requests.get(f"{BASE}/api/v1/stats", headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json()


def listen_realtime(max_events: int = 20):
    """SSE — every change arrives the instant it happens."""
    n = 0
    with requests.get(f"{BASE}/api/v1/stream", headers=HEADERS, stream=True, timeout=120) as s:
        for line in s.iter_lines(decode_unicode=True):
            if not line or not line.startswith("data:"):
                continue
            ev = json.loads(line[5:].strip())
            print("EVENT:", ev.get("type"), ev)
            n += 1
            if n >= max_events:
                break


# ---- V10: my guilds / guild detail / accounting ----------------
def my_guilds(active_only: bool = False, refresh: bool = False, limit: int = 200, offset: int = 0) -> dict:
    r = requests.get(f"{BASE}/api/v1/guilds", headers=HEADERS, timeout=120,
                     params={"active": int(active_only), "refresh": int(refresh),
                             "limit": limit, "offset": offset})
    r.raise_for_status()
    return r.json()


def guild_detail(guild_id: str, refresh: bool = False) -> dict:
    """Guild info + bots + orders + accounting for one guild."""
    r = requests.get(f"{BASE}/api/v1/guilds/{guild_id}", headers=HEADERS, timeout=120,
                     params={"refresh": int(refresh)})
    r.raise_for_status()
    return r.json()


def accounting() -> dict:
    """Accurate per-user totals + per-guild rows (bots / matches / glory)."""
    r = requests.get(f"{BASE}/api/v1/accounting", headers=HEADERS, timeout=120)
    r.raise_for_status()
    return r.json()


# ---- V10: admin (use the ADMIN key in API_KEY above) -----------
def admin_overview() -> dict:
    r = requests.get(f"{BASE}/api/v1/admin/overview", headers=HEADERS, timeout=60)
    r.raise_for_status()
    return r.json()


def admin_users() -> dict:
    r = requests.get(f"{BASE}/api/v1/admin/users", headers=HEADERS, timeout=60)
    r.raise_for_status()
    return r.json()


def admin_create_user(username: str, password: str = "", role: str = "user") -> dict:
    r = requests.post(f"{BASE}/api/v1/admin/users", headers=HEADERS, timeout=60,
                      json={"username": username, "password": password, "role": role})
    r.raise_for_status()
    return r.json()


def admin_user_detail(username: str) -> dict:
    r = requests.get(f"{BASE}/api/v1/admin/users/{username}", headers=HEADERS, timeout=120)
    r.raise_for_status()
    return r.json()


def admin_user_update(username: str, **fields) -> dict:
    """fields: active=True/False, role='admin'|'user', password='...', rotate_key=True"""
    r = requests.post(f"{BASE}/api/v1/admin/users/{username}", headers=HEADERS, timeout=60, json=fields)
    r.raise_for_status()
    return r.json()


def admin_delete_user(username: str) -> dict:
    r = requests.delete(f"{BASE}/api/v1/admin/users/{username}", headers=HEADERS, timeout=60)
    r.raise_for_status()
    return r.json()


def admin_guilds(owner: str = "", active_only: bool = False, limit: int = 500) -> dict:
    r = requests.get(f"{BASE}/api/v1/admin/guilds", headers=HEADERS, timeout=120,
                     params={"owner": owner, "active": int(active_only), "limit": limit})
    r.raise_for_status()
    return r.json()


def admin_orders(owner: str = "", status: str = "all", limit: int = 200) -> dict:
    r = requests.get(f"{BASE}/api/v1/admin/orders", headers=HEADERS, timeout=120,
                     params={"owner": owner, "status": status, "limit": limit})
    r.raise_for_status()
    return r.json()


if __name__ == "__main__":
    GUILD = "1234567890"
    REGION = "BD"

    print("me ->", me())
    print("guild check ->", check_guild(GUILD, REGION))

    created = start_order(REGION, GUILD, mode="SQUAD", bots=20)
    print("order ->", created.get("message"))
    oid = created["order"]["id"]

    for _ in range(10):
        time.sleep(3)
        o = get_order(oid)["order"]
        print(f"#{oid} status={o['status']} bots={o['bots']}/{o['target_bots']} matches={o.get('matches', 0)}")
        if o["status"] in ("running", "error", "stopped"):
            break

    print("stats ->", stats())
    print("my guilds ->", my_guilds(limit=10))
    print("guild detail ->", guild_detail(GUILD))
    print("accounting ->", accounting())
    # Admin-only examples (set API_KEY to the admin key first):
    # print("overview ->", admin_overview())
    # print("users ->", admin_users())
    # print("create user ->", admin_create_user("rahim", "pass1234", role="user"))
    # print("set role ->", admin_user_update("rahim", role="admin"))
    # print("user detail ->", admin_user_detail("rahim"))
    # print("all guilds ->", admin_guilds(limit=50))
    # listen_realtime()
    # print("stop ->", stop_order(oid))


# ---------------------------------------------------------------------------
# V12 — admin: squad pairing (who plays with whom) + stock actions
# (needs the ADMIN key in API_KEY)
# ---------------------------------------------------------------------------
def admin_pairing_list(guild_id: str = "") -> dict:
    params = {"guild_id": guild_id} if guild_id else None
    r = requests.get(f"{BASE}/api/v1/admin/pairing", params=params,
                     headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json()


def admin_pairing_set(guild_id: str, teams, region: str = "BD", team_size: int = 4,
                      apply: bool = True, restart: bool = True) -> dict:
    """teams: [{"name": "A", "bots": ["Rakib7K2Q", "Rakib9Z1M"]}, ...] or [["u1","u2"], ...]"""
    body = {
        "guild_id": str(guild_id),
        "region": region,
        "team_size": team_size,
        "teams": teams,
        "apply": apply,
        "restart": restart,
    }
    r = requests.post(f"{BASE}/api/v1/admin/pairing", json=body,
                      headers=HEADERS, timeout=120)
    r.raise_for_status()
    return r.json()


def admin_pairing_get(guild_id: str) -> dict:
    r = requests.get(f"{BASE}/api/v1/admin/pairing/{guild_id}",
                     headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json()


def admin_pairing_apply(guild_id: str, restart: bool = True) -> dict:
    r = requests.post(f"{BASE}/api/v1/admin/pairing/{guild_id}/apply",
                      json={"restart": restart}, headers=HEADERS, timeout=120)
    r.raise_for_status()
    return r.json()


def admin_pairing_delete(guild_id: str) -> dict:
    r = requests.delete(f"{BASE}/api/v1/admin/pairing/{guild_id}",
                        headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json()


def admin_stock(dry_run: bool = False, limit: int = 500) -> dict:
    """Reclaim: bots that are in NO guild go back into the stock."""
    r = requests.post(f"{BASE}/api/v1/admin/stock/reclaim",
                      json={"dry_run": dry_run, "limit": limit},
                      headers=HEADERS, timeout=120)
    r.raise_for_status()
    return r.json()


def admin_stock_fill(count: int = 10) -> dict:
    """Build N stock bots right now."""
    r = requests.post(f"{BASE}/api/v1/admin/stock/fill",
                      json={"count": count}, headers=HEADERS, timeout=60)
    r.raise_for_status()
    return r.json()
