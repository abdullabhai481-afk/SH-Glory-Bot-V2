# -*- coding: utf-8 -*-
# ==============================================================================
#  SH WEBLAB — BOT STOCK  (V11)
#  Pre-generated bot stock · accounting · failed-retry · daily quota
# ==============================================================================
#  Instead of generating a bot only AFTER an order arrives, a background filler
#  generates guest accounts in the idle gaps of the shared registration gate
#  (REG_GATE) and keeps them in ONE stock.  Any order then takes a ready bot
#  from the stock instantly instead of waiting for a registration round-trip.
#
#  Three separate buckets (each counted separately, with names):
#    available  -> ready accounts waiting in stock        (pool.json / POOL)
#    joined     -> accounts currently inside a guild      (bot_stock.json)
#    failed     -> generation / login / clan-join failures (bot_stock.json)
#                  retried with backoff; when a retry works the bot goes
#                  straight back into `available` stock.
#
#  Daily quota: SH_STOCK_DAILY_TARGET (default 180, floor 150) successful
#  generations per day, paced evenly across the day and catching up on its own
#  whenever it falls behind schedule or the stock runs low.
# ==============================================================================

import asyncio
import os
import threading
import time
from typing import Any, Callable, Dict, List, Optional

import store as _store
import scheduler as _sched

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
STOCK_FILE = os.path.join(CURRENT_DIR, "bot_stock.json")


def _env_int(name: str, default: int) -> int:
    try:
        return int(str(os.environ.get(name, default)).strip())
    except Exception:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(str(os.environ.get(name, default)).strip())
    except Exception:
        return default


def _env_bool(name: str, default: bool = True) -> bool:
    v = str(os.environ.get(name, "1" if default else "0")).strip().lower()
    return v not in ("0", "false", "no", "off", "")


# ------------------------- TUNING (env) -------------------------
STOCK_ENABLED = _env_bool("SH_STOCK_ENABLED", True)
RETRY_ENABLED = _env_bool("SH_STOCK_RETRY", True)
DAILY_TARGET = max(10, _env_int("SH_STOCK_DAILY_TARGET", 180))          # bots / day (150-200 range)
DAILY_MIN = min(DAILY_TARGET, max(0, _env_int("SH_STOCK_DAILY_MIN", 150)))
STOCK_TARGET = max(0, _env_int("SH_STOCK_TARGET", 200))                 # steady stock buffer
STOCK_LOW = max(0, min(STOCK_TARGET, _env_int("SH_STOCK_LOW", 40)))     # "stock is low" threshold
STOCK_MAX = max(STOCK_TARGET, _env_int("SH_STOCK_MAX", 400))            # hard ceiling while filling
FAIL_MAX_ATTEMPTS = max(1, _env_int("SH_STOCK_FAIL_ATTEMPTS", 4))
RETRY_TICK = max(5.0, _env_float("SH_STOCK_RETRY_TICK", 15.0))
GEN_TIMEOUT = max(20.0, _env_float("SH_STOCK_GEN_TIMEOUT", 120.0))
DEFAULT_REGION = (os.environ.get("SH_STOCK_REGION") or "BD").strip().upper() or "BD"
MAX_FAILED_KEEP = max(200, _env_int("SH_STOCK_FAILED_KEEP", 5000))
# V12 — faster stock
STOCK_PARALLEL = max(1, _env_int("SH_STOCK_PARALLEL", 6))               # parallel stock generations
RECLAIM_EVERY = max(30.0, _env_float("SH_STOCK_RECLAIM_EVERY", 300.0)) # scan unassigned bots -> stock
RECLAIM_MAX = max(100, _env_int("SH_STOCK_RECLAIM_MAX", 5000))          # cap per reclaim pass


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def _seconds_since_midnight() -> float:
    lt = time.localtime()
    return float(lt.tm_hour * 3600 + lt.tm_min * 60 + lt.tm_sec)


def _trim_account(acc: Optional[dict]) -> Optional[dict]:
    """Keep only what is needed to retry a login later (no huge payloads)."""
    if not isinstance(acc, dict):
        return None
    keep = (
        "uid", "password", "account_id", "name", "nickname", "region", "jwt_token",
        "server_url", "functional_addrs", "informational_addrs", "server_time",
        "aes_ak", "iv_i", "release_version", "client_version", "client_version_code",
        "access_token", "open_id", "platform", "level", "exp", "date_created",
    )
    out = {k: acc.get(k) for k in keep if acc.get(k) not in (None, "")}
    if not out.get("uid"):
        return None
    return out


class StockManager:
    """Accounting + persistence for the bot stock buckets."""

    def __init__(self, path: Optional[str] = None):
        self.path = path or STOCK_FILE
        self._lock = threading.RLock()
        self._store = _store.register(_store.DebouncedStore(
            self.path, default_factory=self._default_data
        ))
        self._data: Dict[str, Any] = self._default_data()
        self._load()
        # callables injected by sh_weblab
        self._alloc_name: Optional[Callable[[], Any]] = None
        self._generate: Optional[Callable[[str, str], Optional[dict]]] = None
        self._region_provider: Optional[Callable[[], Any]] = None
        self._login_probe: Optional[Callable[[dict, str], Any]] = None
        self._seq = 0
        self._last_fill_at = 0.0
        self._tasks: Dict[str, asyncio.Task] = {}
        self._inflight = 0                 # V12: stock generations running right now
        self._bg_tasks: set = set()
        self._last_reclaim_at = 0.0

    # ---------- storage ----------
    @staticmethod
    def _new_stats() -> dict:
        return {
            "date": _today(),
            "generated_today": 0,
            "generated_total": 0,
            "generated_stock_total": 0,
            "generated_order_total": 0,
            "taken_total": 0,
            "failed_total": 0,
            "recovered_total": 0,
            "dead_total": 0,
            "last_gen_at": 0.0,
            "last_fill_at": 0.0,
        }

    def _default_data(self) -> dict:
        return {"joined": {}, "failed": {}, "stats": self._new_stats(), "updated_at": 0.0}

    def _load(self) -> None:
        try:
            d = self._store.load()
        except Exception:
            d = None
        if not isinstance(d, dict):
            d = self._default_data()
        if not isinstance(d.get("joined"), dict):
            d["joined"] = {}
        if not isinstance(d.get("failed"), dict):
            d["failed"] = {}
        st = d.get("stats")
        base = self._new_stats()
        if isinstance(st, dict):
            base.update({k: st.get(k, v) for k, v in base.items()})
        d["stats"] = base
        self._data = d
        self._roll_day_locked()

    def _save(self) -> None:
        try:
            self._data["updated_at"] = time.time()
            self._store.replace(self._data)
            self._store.mark_dirty()
        except Exception:
            pass

    def _roll_day_locked(self) -> None:
        st = self._data.setdefault("stats", self._new_stats())
        today = _today()
        if st.get("date") != today:
            st["date"] = today
            st["generated_today"] = 0

    # ---------- wiring ----------
    def configure(self, alloc_name=None, generate=None, region_provider=None, login_probe=None) -> None:
        if alloc_name is not None:
            self._alloc_name = alloc_name
        if generate is not None:
            self._generate = generate
        if region_provider is not None:
            self._region_provider = region_provider
        if login_probe is not None:
            self._login_probe = login_probe

    # ---------- counters ----------
    def generated_today(self) -> int:
        with self._lock:
            self._roll_day_locked()
            return int(self._data["stats"].get("generated_today") or 0)

    def record_generated(self, acc: Optional[dict] = None, source: str = "order") -> None:
        """Every successful account generation (order or stock filler) is counted."""
        with self._lock:
            self._roll_day_locked()
            st = self._data["stats"]
            st["generated_today"] = int(st.get("generated_today") or 0) + 1
            st["generated_total"] = int(st.get("generated_total") or 0) + 1
            if source == "stock":
                st["generated_stock_total"] = int(st.get("generated_stock_total") or 0) + 1
                st["last_fill_at"] = time.time()
            else:
                st["generated_order_total"] = int(st.get("generated_order_total") or 0) + 1
            st["last_gen_at"] = time.time()
            self._save()

    def record_taken(self, acc: Optional[dict] = None) -> None:
        with self._lock:
            st = self._data["stats"]
            st["taken_total"] = int(st.get("taken_total") or 0) + 1
            self._save()

    # ---------- buckets ----------
    def mark_joined(self, accounts: List[dict], guild_id: Any, order_id: Any = None, group_id: Any = None) -> None:
        """These bots were put into a guild -> move them to the `joined` bucket."""
        now = time.time()
        with self._lock:
            j = self._data["joined"]
            for a in (accounts or []):
                uid = str(a.get("uid") or a.get("account_id") or "")
                if not uid:
                    continue
                j[uid] = {
                    "uid": uid,
                    "account_id": str(a.get("account_id") or uid),
                    "name": str(a.get("name") or a.get("nickname") or ""),
                    "region": str(a.get("region") or "").upper(),
                    "guild_id": str(guild_id or ""),
                    "order_id": order_id,
                    "group_id": str(group_id or ""),
                    "joined_at": now,
                }
            self._save()

    def mark_left(self, uid: Any) -> Optional[dict]:
        """Bot is no longer in a guild -> drop it from the `joined` bucket."""
        uid = str(uid or "")
        if not uid:
            return None
        with self._lock:
            rec = self._data["joined"].pop(uid, None)
            if rec is not None:
                self._save()
            return rec

    def is_failed(self, uid: Any) -> bool:
        uid = str(uid or "")
        with self._lock:
            for e in self._data["failed"].values():
                if e.get("uid") == uid and e.get("status") == "retry":
                    return True
        return False

    def add_failed(self, name: str, region: str = "", reason: str = "", phase: str = "gen",
                   account: Optional[dict] = None, uid: Any = None, guild_id: Any = None,
                   order_id: Any = None) -> dict:
        """Put a failed bot (name and/or account) into the `failed` bucket for retry."""
        now = time.time()
        uid_s = str(uid or (account or {}).get("uid") or "")
        with self._lock:
            self._roll_day_locked()
            f = self._data["failed"]
            # de-dupe on uid / name
            key = uid_s or str(name or "")
            for k, e in list(f.items()):
                if (uid_s and e.get("uid") == uid_s) or (name and e.get("name") == name and not e.get("uid")):
                    key = k
                    break
            self._seq += 1
            if not key:
                key = f"fail-{int(now * 1000)}-{self._seq}"
            prev = f.get(key) or {}
            entry = {
                "key": key,
                "name": str(name or prev.get("name") or ""),
                "uid": uid_s or str(prev.get("uid") or ""),
                "region": str(region or prev.get("region") or DEFAULT_REGION).upper(),
                "phase": phase or prev.get("phase") or "gen",
                "reason": str(reason or "")[:240],
                "account": _trim_account(account) or prev.get("account"),
                "attempts": int(prev.get("attempts") or 0),
                "created_at": float(prev.get("created_at") or now),
                "last_try_at": 0.0,
                "next_try_at": now + 20.0,
                "guild_id": str(guild_id or prev.get("guild_id") or ""),
                "order_id": order_id if order_id is not None else prev.get("order_id"),
                "status": "dead" if phase == "banned" else "retry",
            }
            f[key] = entry
            st = self._data["stats"]
            st["failed_total"] = int(st.get("failed_total") or 0) + 1
            if entry["status"] == "dead":
                st["dead_total"] = int(st.get("dead_total") or 0) + 1
            self._prune_failed_locked()
            self._save()
            return dict(entry)

    def _prune_failed_locked(self) -> None:
        f = self._data["failed"]
        if len(f) <= MAX_FAILED_KEEP:
            return
        # drop the oldest dead entries first
        dead = sorted((k for k, e in f.items() if e.get("status") == "dead"),
                      key=lambda k: float(f[k].get("created_at") or 0))
        for k in dead[: max(0, len(f) - MAX_FAILED_KEEP)]:
            f.pop(k, None)

    def due_failed(self, now: Optional[float] = None, limit: int = 2) -> List[dict]:
        now = time.time() if now is None else now
        with self._lock:
            out = [dict(e) for e in self._data["failed"].values()
                   if e.get("status") == "retry" and float(e.get("next_try_at") or 0) <= now]
        out.sort(key=lambda e: float(e.get("next_try_at") or 0))
        return out[: max(1, int(limit))]

    def fail_attempt(self, key: str, reason: str = "") -> None:
        now = time.time()
        with self._lock:
            e = self._data["failed"].get(str(key))
            if not e:
                return
            e["attempts"] = int(e.get("attempts") or 0) + 1
            e["last_try_at"] = now
            e["reason"] = str(reason or e.get("reason") or "")[:240]
            backoff = min(3600.0, 40.0 * (2 ** min(6, int(e["attempts"]))))
            e["next_try_at"] = now + backoff
            if int(e["attempts"]) >= FAIL_MAX_ATTEMPTS:
                e["status"] = "dead"
                st = self._data["stats"]
                st["dead_total"] = int(st.get("dead_total") or 0) + 1
            self._save()

    def mark_dead(self, key: str, reason: str = "") -> None:
        with self._lock:
            e = self._data["failed"].get(str(key))
            if not e:
                return
            e["status"] = "dead"
            e["last_try_at"] = time.time()
            if reason:
                e["reason"] = str(reason)[:240]
            st = self._data["stats"]
            st["dead_total"] = int(st.get("dead_total") or 0) + 1
            self._save()

    def recover(self, key: str) -> Optional[dict]:
        """Retry worked -> remove from `failed` (bot is back into stock)."""
        with self._lock:
            e = self._data["failed"].pop(str(key), None)
            if e is not None:
                st = self._data["stats"]
                st["recovered_total"] = int(st.get("recovered_total") or 0) + 1
                self._save()
            return e

    # ---------- quota / pacing ----------
    def _stock_cap(self) -> int:
        return STOCK_MAX if self.generated_today() < DAILY_TARGET else STOCK_TARGET

    def _should_generate_now(self, avail: int, now: float) -> bool:
        """V12 — fill the stock as fast as the shared gate allows.

        * daily minimum not reached            -> always fill
        * stock below STOCK_TARGET             -> always fill (burst, parallel)
        * above target, below STOCK_MAX        -> gentle pace toward the daily target
        * daily target reached and stock ok    -> stop
        """
        gen_today = self.generated_today()
        inf = int(self._inflight or 0)
        cap = self._stock_cap()
        if avail + inf >= cap:
            return False
        if gen_today + inf < DAILY_MIN:
            return True                       # daily minimum guarantee
        if avail + inf < STOCK_TARGET:
            return True                       # below target -> fill fast
        expected = DAILY_TARGET * _seconds_since_midnight() / 86400.0
        if expected - (gen_today + inf) >= 1.0:
            return True                       # behind schedule -> catch up (gate paces us)
        gap = max(5.0, (86400.0 / max(1, DAILY_TARGET)) * 0.25)
        return (now - self._last_fill_at) >= gap

    def _pick_region(self) -> str:
        try:
            if self._region_provider is not None:
                r = self._region_provider()
                if isinstance(r, (list, tuple)):
                    r = r[0] if r else None
                if r:
                    return str(r).strip().upper() or DEFAULT_REGION
        except Exception:
            pass
        return DEFAULT_REGION

    # ---------- background loops ----------
    async def _fill_one(self, name: str, region: str) -> None:
        """Generate ONE stock bot (runs as a parallel task)."""
        acc = None
        try:
            acc = await asyncio.wait_for(
                asyncio.to_thread(self._generate, name, region), timeout=GEN_TIMEOUT
            )
        except Exception:
            acc = None
        try:
            if acc and isinstance(acc, dict) and acc.get("uid"):
                acc.setdefault("name", str(name))
                acc.pop("name_prefix", None)          # default-name stock bot: any order can take it
                _sched.POOL.put(acc)
                self.record_generated(acc, "stock")
            else:
                self.add_failed(str(name), region, "generation failed", phase="gen")
        except Exception:
            pass
        finally:
            self._inflight = max(0, int(self._inflight or 0) - 1)

    async def filler_loop(self) -> None:
        """Generate bots in the idle gaps of the registration gate — V12: parallel burst.

        Up to SH_STOCK_PARALLEL generations run at the same time, so a low stock
        refills in a few seconds instead of one bot every ~6 minutes.
        """
        if not STOCK_ENABLED:
            return
        while True:
            try:
                await asyncio.sleep(0.5)
                # V12: every RECLAIM_EVERY seconds put bots that are in no guild into stock
                try:
                    if (time.time() - float(self._last_reclaim_at or 0.0)) >= RECLAIM_EVERY:
                        self._last_reclaim_at = time.time()
                        await asyncio.to_thread(self.reclaim_unassigned)
                except Exception:
                    pass
                if self._alloc_name is None or self._generate is None:
                    continue
                if _sched.SCHEDULER.pending_count() > 0:
                    continue                      # orders always get the gate first
                now = time.time()
                avail = _sched.POOL.size()
                started = 0
                while int(self._inflight or 0) < STOCK_PARALLEL and self._should_generate_now(avail, now):
                    region = self._pick_region()
                    name = await self._alloc_name()
                    if not name:
                        break
                    self._last_fill_at = time.time()
                    self._inflight = int(self._inflight or 0) + 1
                    t = asyncio.create_task(self._fill_one(str(name), str(region)))
                    self._bg_tasks.add(t)
                    t.add_done_callback(lambda _t: self._bg_tasks.discard(_t))
                    started += 1
                    avail = _sched.POOL.size()
                    if started >= max(8, STOCK_PARALLEL * 2):
                        break
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(2.0)

    async def fill_now(self, count: int = 1) -> int:
        """Admin/manual burst: start `count` stock generations right now."""
        n = max(0, min(int(count or 0), 500))
        started = 0
        for _ in range(n):
            if self._alloc_name is None or self._generate is None:
                break
            if _sched.POOL.size() + int(self._inflight or 0) >= STOCK_MAX:
                break
            name = await self._alloc_name()
            if not name:
                break
            self._last_fill_at = time.time()
            self._inflight = int(self._inflight or 0) + 1
            t = asyncio.create_task(self._fill_one(str(name), self._pick_region()))
            self._bg_tasks.add(t)
            t.add_done_callback(lambda _t: self._bg_tasks.discard(_t))
            started += 1
        return started

    async def retry_loop(self) -> None:
        """Retry failed bots; a retry that works puts the bot back into stock."""
        if not RETRY_ENABLED:
            return
        while True:
            try:
                await asyncio.sleep(RETRY_TICK)
                if self._alloc_name is None and self._generate is None:
                    continue
                if _sched.SCHEDULER.pending_count() > 0:
                    continue                      # orders first
                due = self.due_failed(time.time(), limit=2)
                for entry in due:
                    key = str(entry.get("key") or "")
                    if not key:
                        continue
                    region = str(entry.get("region") or DEFAULT_REGION).upper()
                    if entry.get("phase") == "gen" or not entry.get("account"):
                        name = str(entry.get("name") or "")
                        if not name or self._generate is None:
                            self.mark_dead(key, "no name/generator for retry")
                            continue
                        acc = None
                        try:
                            acc = await asyncio.wait_for(
                                asyncio.to_thread(self._generate, name, region), timeout=GEN_TIMEOUT
                            )
                        except Exception:
                            acc = None
                        if acc and isinstance(acc, dict) and acc.get("uid"):
                            acc.setdefault("name", name)
                            _sched.POOL.put(acc)
                            self.recover(key)
                            self.record_generated(acc, "stock")
                        else:
                            self.fail_attempt(key, "generation failed (retry)")
                    else:
                        acc = dict(entry.get("account") or {})
                        ok = False
                        try:
                            if self._login_probe is not None:
                                ok = bool(await self._login_probe(acc, region))
                        except Exception:
                            ok = False
                        if ok:
                            acc.setdefault("name", entry.get("name") or acc.get("name") or "")
                            acc["region"] = acc.get("region") or region
                            _sched.POOL.put(acc)
                            self.recover(key)
                        else:
                            self.fail_attempt(key, "login retry failed")
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(5.0)

    # ---------- V12: unassigned bots -> stock ----------
    def _known_accounts(self) -> List[dict]:
        """Every bot account this install knows about (accounts.json / team files / pool)."""
        out: Dict[str, dict] = {}

        def _add(a):
            if not isinstance(a, dict):
                return
            uid = str(a.get("uid") or "")
            if not uid:
                return
            old = out.get(uid)
            if old is None or (not old.get("password") and a.get("password")) or \
                    (not old.get("jwt_token") and a.get("jwt_token")):
                out[uid] = a

        try:
            import guest_generator as _gg
            for a in list(_gg._ACCOUNTS_STORE.load() or []):
                _add(a)
        except Exception:
            pass
        try:
            for a in _sched.POOL.items():
                _add(a)
        except Exception:
            pass
        try:
            import app as _app
            for t in _app.load_all_team_files():
                for a in (t.get("accounts") or []):
                    _add(a)
        except Exception:
            pass
        return list(out.values())

    def _assigned_uids(self) -> set:
        """uids that are inside some guild (squad file or verified clan state)."""
        assigned = set()
        with self._lock:
            for uid, rec in (self._data.get("joined") or {}).items():
                if rec.get("guild_id"):
                    assigned.add(str(uid))
        team_uids = set()
        try:
            import app as _app
            for t in _app.load_all_team_files():
                if not str(t.get("clan_id") or ""):
                    continue
                for a in (t.get("accounts") or []):
                    if a.get("uid"):
                        team_uids.add(str(a.get("uid")))
                        assigned.add(str(a.get("uid")))
        except Exception:
            pass
        try:
            import br_engine as _br
            st = _br._clan_state_load()
            if isinstance(st, dict):
                for k in st.keys():
                    assigned.add(str(k))
        except Exception:
            pass
        return assigned, team_uids

    def reclaim_unassigned(self, accounts: Optional[List[dict]] = None, dry_run: bool = False,
                           limit: Optional[int] = None) -> dict:
        """V12: every bot that is NOT in any guild goes into the stock (POOL).

        Runs on startup + every SH_STOCK_RECLAIM_EVERY seconds, and on demand from
        `POST /api/v1/admin/stock/reclaim`.  Bots that are dead / retrying / already
        in stock / already in a guild are left alone.
        """
        with self._lock:
            dead_uids = {str(e.get("uid")) for e in self._data["failed"].values()
                         if e.get("status") != "retry" and e.get("uid")}
            retry_uids = {str(e.get("uid")) for e in self._data["failed"].values()
                          if e.get("status") == "retry" and e.get("uid")}
            joined = dict(self._data.get("joined") or {})
        try:
            pool_uids = {str(a.get("uid")) for a in _sched.POOL.items()}
        except Exception:
            pool_uids = set()
        assigned, team_uids = self._assigned_uids()

        # joined-bucket entries that are no longer in any squad file -> drop them
        stale = [u for u, rec in joined.items()
                 if rec.get("guild_id") and str(u) not in team_uids]

        cand = list(accounts) if accounts else self._known_accounts()
        cap = RECLAIM_MAX if limit is None else max(0, int(limit))
        added = 0
        skipped = 0
        for a in cand:
            if added >= cap:
                break
            uid = str(a.get("uid") or "")
            if not uid or uid in pool_uids or uid in assigned or uid in dead_uids or uid in retry_uids:
                skipped += 1
                continue
            if not a.get("password") or not (a.get("jwt_token") or a.get("token")):
                skipped += 1
                continue
            rec = _trim_account(a) or {}
            if not rec.get("uid"):
                skipped += 1
                continue
            rec.setdefault("name", str(a.get("name") or a.get("nickname") or ""))
            rec["region"] = str(rec.get("region") or DEFAULT_REGION).upper()
            if not dry_run:
                _sched.POOL.put(rec)
                pool_uids.add(uid)
            added += 1

        removed_joined = 0
        if stale and not dry_run:
            with self._lock:
                for u in stale:
                    if (self._data.get("joined") or {}).pop(u, None) is not None:
                        removed_joined += 1
                if removed_joined:
                    self._save()
        return {
            "added": added,
            "skipped": skipped,
            "stale_joined_removed": removed_joined,
            "pool_size": _sched.POOL.size(),
            "dry_run": bool(dry_run),
        }

    # ---------- views ----------
    def snapshot(self, limit: int = 300) -> dict:
        """Full accounting: 3 buckets with counts + names."""
        lim = max(1, int(limit or 300))
        with self._lock:
            self._roll_day_locked()
            st = dict(self._data["stats"])
            joined = [dict(v) for v in self._data["joined"].values()]
            failed_all = [dict(e) for e in self._data["failed"].values()]
        try:
            avail_items = _sched.POOL.items()
        except Exception:
            avail_items = []
        avail = [{
            "name": str(a.get("name") or a.get("nickname") or ""),
            "uid": str(a.get("uid") or ""),
            "region": str(a.get("region") or "").upper(),
            "date_created": a.get("date_created") or "",
        } for a in avail_items]

        failed_retry = [e for e in failed_all if e.get("status") == "retry"]
        failed_dead = [e for e in failed_all if e.get("status") != "retry"]

        def _names(rows, key="name"):
            rows_sorted = sorted(rows, key=lambda r: str(r.get(key) or ""))
            return [str(r.get(key) or r.get("uid") or "") for r in rows_sorted[:lim]]

        gen_today = int(st.get("generated_today") or 0)
        return {
            "available": {
                "count": len(avail),
                "names": [a["name"] for a in avail][:lim],
                "items": avail[:lim],
            },
            "joined": {
                "count": len(joined),
                "names": _names(joined),
                "items": sorted(joined, key=lambda r: str(r.get("name") or ""))[:lim],
            },
            "failed": {
                "count": len(failed_all),
                "retrying": len(failed_retry),
                "dead": len(failed_dead),
                "names": _names(failed_retry + failed_dead),
                "retry_names": _names(failed_retry),
                "dead_names": _names(failed_dead),
                "items": sorted(failed_all, key=lambda e: float(e.get("created_at") or 0), reverse=True)[:lim],
            },
            "daily": {
                "date": st.get("date") or _today(),
                "generated_today": gen_today,
                "target": DAILY_TARGET,
                "minimum": DAILY_MIN,
                "remaining": max(0, DAILY_TARGET - gen_today),
                "on_pace": gen_today >= (DAILY_TARGET * _seconds_since_midnight() / 86400.0),
            },
            "totals": {
                "generated": int(st.get("generated_total") or 0),
                "generated_stock": int(st.get("generated_stock_total") or 0),
                "generated_order": int(st.get("generated_order_total") or 0),
                "taken": int(st.get("taken_total") or 0),
                "failed": int(st.get("failed_total") or 0),
                "recovered": int(st.get("recovered_total") or 0),
                "dead": int(st.get("dead_total") or 0),
            },
            "config": {
                "enabled": STOCK_ENABLED,
                "daily_target": DAILY_TARGET,
                "daily_min": DAILY_MIN,
                "stock_target": STOCK_TARGET,
                "stock_low": STOCK_LOW,
                "stock_max": STOCK_MAX,
                "fail_max_attempts": FAIL_MAX_ATTEMPTS,
                "default_region": DEFAULT_REGION,
            },
            "updated_at": float(self._data.get("updated_at") or 0.0),
        }

    def quick_counts(self) -> dict:
        """Small summary for dashboards (no name lists, no sorting)."""
        with self._lock:
            self._roll_day_locked()
            st = dict(self._data["stats"])
            joined_n = len(self._data["joined"])
            retrying = 0
            dead = 0
            for e in self._data["failed"].values():
                if e.get("status") == "retry":
                    retrying += 1
                else:
                    dead += 1
        try:
            avail_n = _sched.POOL.size()
        except Exception:
            avail_n = 0
        return {
            "available": avail_n,
            "joined": joined_n,
            "failed": retrying + dead,
            "failed_retrying": retrying,
            "failed_dead": dead,
            "generated_today": int(st.get("generated_today") or 0),
            "daily_target": DAILY_TARGET,
        }


_STOCK = StockManager()


# module-level shortcuts (same style as the rest of the project)
def configure(alloc_name=None, generate=None, region_provider=None, login_probe=None) -> None:
    _STOCK.configure(alloc_name=alloc_name, generate=generate,
                     region_provider=region_provider, login_probe=login_probe)


def record_generated(acc=None, source: str = "order") -> None:
    _STOCK.record_generated(acc, source)


def record_taken(acc=None) -> None:
    _STOCK.record_taken(acc)


def mark_joined(accounts, guild_id, order_id=None, group_id=None) -> None:
    _STOCK.mark_joined(accounts, guild_id, order_id, group_id)


def mark_left(uid) -> Optional[dict]:
    return _STOCK.mark_left(uid)


def add_failed(name: str, region: str = "", reason: str = "", phase: str = "gen",
               account=None, uid=None, guild_id=None, order_id=None) -> dict:
    return _STOCK.add_failed(name, region, reason, phase, account, uid, guild_id, order_id)


def snapshot(limit: int = 300) -> dict:
    return _STOCK.snapshot(limit)


def quick_counts() -> dict:
    return _STOCK.quick_counts()


def reclaim_unassigned(accounts=None, dry_run: bool = False, limit=None) -> dict:
    return _STOCK.reclaim_unassigned(accounts=accounts, dry_run=dry_run, limit=limit)


async def fill_now(count: int = 1) -> int:
    return await _STOCK.fill_now(count)


async def filler_loop() -> None:
    await _STOCK.filler_loop()


async def retry_loop() -> None:
    await _STOCK.retry_loop()
