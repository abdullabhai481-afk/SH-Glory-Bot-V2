# -*- coding: utf-8 -*-
"""SH WEBLAB — per-user API accounts.

Every user gets a username + api key.  Orders, bots, stats and logs are
scoped to the owning username, so one user can never see another user's data.
"""

import hashlib
import hmac
import json
import os
import secrets
import threading
import time

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
USERS_FILE = os.path.join(CURRENT_DIR, "api_users.json")

_LOCK = threading.RLock()
_USERS = None


def _hash(password: str, salt: str) -> str:
    return hashlib.sha256((str(salt) + ":" + str(password)).encode("utf-8")).hexdigest()


def _new_key() -> str:
    return "shw_" + secrets.token_urlsafe(24)


def clean_username(u) -> str:
    s = str(u or "").strip().lower()
    out = "".join(ch for ch in s if ch.isalnum() or ch in "_-.")
    return out[:32]


def _load(force: bool = False):
    global _USERS
    with _LOCK:
        if _USERS is not None and not force:
            return _USERS
        data = {}
        try:
            if os.path.exists(USERS_FILE):
                with open(USERS_FILE, "r", encoding="utf-8") as f:
                    d = json.load(f)
                if isinstance(d, dict):
                    data = d.get("users") if isinstance(d.get("users"), dict) else d
        except Exception:
            data = {}
        _USERS = {str(k): v for k, v in data.items() if isinstance(v, dict)}
        return _USERS


def _save() -> None:
    with _LOCK:
        try:
            tmp = USERS_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"users": _USERS or {}}, f, indent=1)
            os.replace(tmp, USERS_FILE)
        except Exception:
            pass


VALID_ROLES = ("user", "admin")


def _clean_role(role) -> str:
    r = str(role or "user").strip().lower()
    return r if r in VALID_ROLES else "user"


def is_admin(rec) -> bool:
    """True when this account record has admin privileges (role == 'admin')."""
    return isinstance(rec, dict) and _clean_role(rec.get("role")) == "admin" and rec.get("active", True)


def register(username, password: str = "", api_key: str = "", role: str = "user") -> dict:
    uname = clean_username(username)
    if not uname or len(uname) < 2:
        raise ValueError("username must be at least 2 characters (a-z, 0-9, _ - .)")
    users = _load()
    with _LOCK:
        if uname in users:
            raise ValueError("username already exists")
        salt = secrets.token_hex(8)
        rec = {
            "username": uname,
            "salt": salt,
            "password_hash": _hash(password, salt) if password else "",
            "api_key": api_key or _new_key(),
            "created_at": time.time(),
            "active": True,
            "role": _clean_role(role),
            "last_seen": 0,
        }
        users[uname] = rec
        _save()
        return dict(rec)


def verify(username, password) -> dict:
    rec = _load().get(clean_username(username))
    if not rec or not rec.get("active", True):
        return None
    if rec.get("password_hash"):
        if not hmac.compare_digest(str(rec.get("password_hash")), _hash(password, rec.get("salt", ""))):
            return None
    return dict(rec)


def get(username) -> dict:
    rec = _load().get(clean_username(username))
    return dict(rec) if rec else None


def by_key(key) -> dict:
    key = str(key or "").strip()
    if not key:
        return None
    for rec in _load().values():
        if hmac.compare_digest(str(rec.get("api_key") or ""), key):
            if rec.get("active", True):
                return dict(rec)
            return None
    return None


def ensure(username) -> dict:
    """Get or create a username record (open mode — username is the identity)."""
    uname = clean_username(username)
    if not uname:
        return None
    rec = get(uname)
    if rec:
        return rec
    try:
        return register(uname, "")
    except Exception:
        return get(uname)


def rotate_key(username) -> dict:
    users = _load()
    uname = clean_username(username)
    with _LOCK:
        rec = users.get(uname)
        if not rec:
            return None
        rec["api_key"] = _new_key()
        _save()
        return dict(rec)


def set_active(username, active) -> dict:
    users = _load()
    uname = clean_username(username)
    with _LOCK:
        rec = users.get(uname)
        if not rec:
            return None
        rec["active"] = bool(active)
        _save()
        return dict(rec)


def set_role(username, role) -> dict:
    users = _load()
    uname = clean_username(username)
    with _LOCK:
        rec = users.get(uname)
        if not rec:
            return None
        rec["role"] = _clean_role(role)
        _save()
        return dict(rec)


def set_password(username, password: str) -> dict:
    users = _load()
    uname = clean_username(username)
    with _LOCK:
        rec = users.get(uname)
        if not rec:
            return None
        rec["salt"] = secrets.token_hex(8)
        rec["password_hash"] = _hash(password, rec["salt"]) if password else ""
        _save()
        return dict(rec)


def delete_user(username) -> bool:
    users = _load()
    uname = clean_username(username)
    with _LOCK:
        if uname not in users:
            return False
        users.pop(uname, None)
        _save()
        return True


def list_users() -> list:
    out = []
    for rec in _load().values():
        out.append({
            "username": rec.get("username"),
            "created_at": rec.get("created_at"),
            "active": bool(rec.get("active", True)),
            "role": _clean_role(rec.get("role")),
            "has_password": bool(rec.get("password_hash")),
            "last_seen": rec.get("last_seen", 0),
        })
    out.sort(key=lambda r: r.get("created_at") or 0)
    return out


def list_users_full() -> list:
    """Admin view — includes the api_key of each account."""
    out = []
    for rec in _load().values():
        out.append({
            "username": rec.get("username"),
            "role": _clean_role(rec.get("role")),
            "active": bool(rec.get("active", True)),
            "api_key": rec.get("api_key"),
            "created_at": rec.get("created_at"),
            "last_seen": rec.get("last_seen", 0),
            "has_password": bool(rec.get("password_hash")),
        })
    out.sort(key=lambda r: r.get("created_at") or 0)
    return out


def touch(username) -> None:
    users = _load()
    uname = clean_username(username)
    if uname in users:
        users[uname]["last_seen"] = time.time()
