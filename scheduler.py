# -*- coding: utf-8 -*-
# ==============================================================================
#  SH WEBLAB — GLOBAL SCHEDULER
#  High concurrency · fair queue · adaptive rate-limit · account pool
# ==============================================================================
#  All orders share ONE scheduler:
#
#    AdaptiveGate   - one shared pacer for Garena guest registration.
#                     Speeds up automatically, backs off globally on HTTP 429
#                     (so 300 orders never turn into a 429 storm).
#    AccountPool    - pre-generated guest accounts kept ready (pool.json).
#                     An order takes an account instantly instead of waiting
#                     for a registration round-trip.
#    BotCapacity    - hard cap on live bot workers (SH_MAX_LIVE_BOTS) so the
#                     VPS never gets crushed. Extra orders simply wait in the
#                     queue and report their position.
#    OrderScheduler - fair round-robin provisioning queue. 300 orders share a
#                     fixed number of generator workers (SH_GEN_WORKERS).
# ==============================================================================

import asyncio
import json
import os
import threading
import time
from collections import OrderedDict, deque
from typing import Any, Callable, Deque, Dict, List, Optional

import store as _store

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))

# V14 — every generation failure reason, newest last, shared with the panel.
LAST_ERRORS: Deque[str] = deque(maxlen=80)


def note_last_error(msg: str) -> None:
    try:
        LAST_ERRORS.append("%s %s" % (time.strftime("%H:%M:%S"), str(msg)[:300]))
    except Exception:
        pass


def recent_errors(n: int = 5) -> List[str]:
    return list(LAST_ERRORS)[-max(1, int(n)):]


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


# ------------------------- TUNING (env) -------------------------
# V10 defaults are sized for 5000+ guilds running from ONE process.
# (All of them stay overridable with the env vars below.)
MAX_LIVE_BOTS = max(20, _env_int("SH_MAX_LIVE_BOTS", 25000))        # total live bots on this VPS
GEN_WORKERS = max(1, _env_int("SH_GEN_WORKERS", 24))                # account generators in parallel
# V11: pre-generation is owned by bot_stock.py (daily quota + accounting), so the
# old pool refiller only runs when SH_POOL_TARGET is explicitly set > 0.
POOL_TARGET = max(0, _env_int("SH_POOL_TARGET", 0))                 # extra refill target (0 = stock filler owns it)
POOL_ENABLED = str(os.environ.get("SH_POOL_ENABLED", "1")).strip().lower() not in ("0", "false", "no", "off")
REG_MIN_GAP = _env_float("SH_REG_MIN_GAP", 0.25)                    # fastest guest-registration spacing (s)
REG_MAX_GAP = _env_float("SH_REG_MAX_GAP", 12.0)                    # slowest after 429 backoff (s)
GEN_MAX_ATTEMPTS = max(1, _env_int("SH_GEN_ATTEMPTS", 4))           # tries per bot before giving up
GEN_TIMEOUT = max(10.0, _env_float("SH_GEN_TIMEOUT", 120.0))        # hard cap for ONE account generation (s)
JOIN_CONCURRENCY = max(1, _env_int("SH_JOIN_CONCURRENCY", 128))     # parallel guild join requests
LOGIN_CONCURRENCY = max(1, _env_int("SH_LOGIN_CONCURRENCY", 128))   # parallel bot logins


# ==============================================================================
#  1) ADAPTIVE GATE  (thread-safe, shared by every generator thread)
# ==============================================================================
class AdaptiveGate:
    """Token gate with adaptive spacing + global cooldown."""

    def __init__(self, name: str, min_gap: float, max_gap: float, start_gap: Optional[float] = None):
        self.name = name
        self.min_gap = float(min_gap)
        self.max_gap = float(max_gap)
        self.gap = float(start_gap if start_gap is not None else min_gap)
        self._cv = threading.Condition()
        self._next_at = 0.0
        self.ok = 0
        self.limited = 0
        self.cooldowns = 0

    def acquire(self) -> None:
        """Block until this thread is allowed to make the next request."""
        with self._cv:
            while True:
                now = time.time()
                wait = self._next_at - now
                if wait <= 0:
                    self._next_at = now + self.gap
                    return
                # sleep in short slices so gap changes take effect immediately
                self._cv.wait(timeout=min(wait, 0.5))

    def success(self) -> None:
        with self._cv:
            self.ok += 1
            if self.gap > self.min_gap:
                self.gap = max(self.min_gap, self.gap * 0.94)
            self._cv.notify_all()

    def rate_limited(self, cooldown: float = 0.0) -> None:
        with self._cv:
            self.limited += 1
            self.gap = min(self.max_gap, max(self.gap * 1.5, 1.4))
            now = time.time()
            self._next_at = max(self._next_at, now + max(float(cooldown or 0.0), self.gap))
            self._cv.notify_all()

    def snapshot(self) -> Dict[str, Any]:
        with self._cv:
            return {
                "name": self.name,
                "gap": round(self.gap, 2),
                "min_gap": self.min_gap,
                "max_gap": self.max_gap,
                "ok": self.ok,
                "limited": self.limited,
            }


# The ONE registration gate shared by every order / terminal.
REG_GATE = AdaptiveGate("guest_register", REG_MIN_GAP, REG_MAX_GAP)


# ==============================================================================
#  2) ACCOUNT POOL  (pre-generated accounts waiting to be used)
# ==============================================================================
class AccountPool:
    """Thread-safe/persisted pool of ready guest accounts.

    In-memory + debounced persistence (pool.json is not rewritten on every
    single take/put any more) and a per-region index so take() is O(1).
    """

    def __init__(self, path: Optional[str] = None):
        self.path = path or os.path.join(CURRENT_DIR, "pool.json")
        self._lock = threading.Lock()
        self._items: List[dict] = []
        self._by_region: Dict[str, List[dict]] = {}
        self.taken = 0
        self.added = 0
        self._store = _store.register(_store.DebouncedStore(
            self.path, default_factory=lambda: {"accounts": []}
        ))
        self._load()

    def _load(self) -> None:
        try:
            d = self._store.load()
            items = d.get("accounts") if isinstance(d, dict) else d
            if isinstance(items, list):
                self._items = [a for a in items if isinstance(a, dict) and a.get("uid")]
        except Exception:
            self._items = []
        self._by_region = {}
        for a in self._items:
            self._by_region.setdefault(str(a.get("region", "")).upper(), []).append(a)

    def _save(self) -> None:
        try:
            self._store.replace({"accounts": self._items})
            self._store.mark_dirty()
        except Exception:
            pass

    def size(self) -> int:
        with self._lock:
            return len(self._items)

    def size_region(self, region: str) -> int:
        reg = str(region or "").upper()
        with self._lock:
            return len(self._by_region.get(reg, ()))

    def take(self, region: str, prefix: Optional[str] = None) -> Optional[dict]:
        """Take one ready account.

        V12: `prefix` -> only an account whose name starts with (or was made with)
        that prefix can be taken; if the stock has none, return None (the caller
        then generates a fresh one with that name).
        """
        reg = str(region or "").upper()
        pfx = str(prefix or "").strip().lower()
        with self._lock:
            lst = self._by_region.get(reg)
            if not lst:
                return None
            idx = 0
            if pfx:
                idx = -1
                for i, a in enumerate(lst):
                    ap = str(a.get("name_prefix") or "").strip().lower()
                    nm = str(a.get("name") or a.get("nickname") or "").strip().lower()
                    if ap == pfx or (not ap and nm.startswith(pfx)):
                        idx = i
                        break
                if idx < 0:
                    return None
            acc = lst.pop(idx)
            if not lst:
                self._by_region.pop(reg, None)
            try:
                self._items.remove(acc)
            except ValueError:
                pass
            self.taken += 1
            self._save()
            return acc

    def put(self, acc: dict) -> None:
        if not isinstance(acc, dict) or not acc.get("uid"):
            return
        with self._lock:
            reg = str(acc.get("region", "")).upper()
            self._items.append(acc)
            self._by_region.setdefault(reg, []).append(acc)
            self.added += 1
            self._save()

    def clear(self) -> int:
        with self._lock:
            n = len(self._items)
            self._items = []
            self._by_region = {}
            self._save()
            return n

    def items(self) -> List[dict]:
        with self._lock:
            return list(self._items)

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            by_region: Dict[str, int] = {}
            for a in self._items:
                r = str(a.get("region", "?")) or "?"
                by_region[r] = by_region.get(r, 0) + 1
            return {
                "size": len(self._items),
                "target": POOL_TARGET,
                "by_region": by_region,
                "taken": self.taken,
                "added": self.added,
            }


POOL = AccountPool()


# ==============================================================================
#  3) LIVE BOT CAPACITY  (asyncio semaphore, created lazily on the running loop)
# ==============================================================================
class _BotCapacity:
    """Live-bot slot counter.

    Everything runs on one event loop, so a plain counter is atomic (no awaits
    inside try_acquire / release).  This is what stops 300 simultaneous orders
    from overshooting SH_MAX_LIVE_BOTS.
    """

    def __init__(self):
        self.limit = MAX_LIVE_BOTS
        self.in_use = 0

    def available(self) -> int:
        return max(0, self.limit - self.in_use)

    def try_acquire(self, n: int = 1) -> int:
        """Reserve up to `n` slots. Returns how many were actually reserved."""
        take = min(max(0, int(n)), self.available())
        self.in_use += take
        return take

    def release(self, n: int = 1) -> None:
        try:
            self.in_use = max(0, self.in_use - max(0, int(n)))
        except Exception:
            pass

    def snapshot(self) -> Dict[str, Any]:
        return {"limit": self.limit, "in_use": self.in_use}


BOT_CAPACITY = _BotCapacity()


# ==============================================================================
#  4) ORDER SCHEDULER  (fair round-robin provisioning queue)
# ==============================================================================
class _BotRequest:
    __slots__ = ("order_id", "name", "region", "fut", "priority", "prefix")

    def __init__(self, order_id: int, name: str, region: str, fut: "asyncio.Future",
                 priority: bool = False, prefix: Optional[str] = None):
        self.order_id = order_id
        self.name = name
        self.region = region
        self.fut = fut
        self.priority = priority
        self.prefix = prefix or None


class OrderScheduler:
    """One fair queue for every order + a single set of generator workers."""

    def __init__(self, pool: AccountPool):
        self.pool = pool
        self._pending: "OrderedDict[int, Deque[_BotRequest]]" = OrderedDict()
        self._rr: Deque[int] = deque()
        self._wake: Optional[asyncio.Event] = None
        self._started = False
        self._workers: List[asyncio.Task] = []
        self._alloc_name: Optional[Callable[[], Any]] = None
        self._generate: Optional[Callable[[str, str], Optional[dict]]] = None
        self.generated = 0
        self.failed = 0
        self.from_pool = 0
        self.done_times: Deque[float] = deque(maxlen=300)
        self.last_error = ""
        self.last_region = "BD"
        # V11 hooks (set by sh_weblab / bot_stock) — optional accounting callbacks
        self.on_taken: Optional[Callable[[dict], None]] = None
        self.on_generated: Optional[Callable[[dict, str], None]] = None

    # ---------- setup ----------
    def configure(self, alloc_name: Callable[[Any], Any], generate: Callable[[str, str], Optional[dict]]) -> None:
        """alloc_name(prefix=None): awaitable returning the next bot name (SH-GLORY-N or <prefix><rand>).
        generate(name, region) -> account dict|None (blocking)."""
        self._alloc_name = alloc_name
        self._generate = generate

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._wake = asyncio.Event()
        for i in range(GEN_WORKERS):
            self._workers.append(asyncio.create_task(self._worker_loop(i)))
        if POOL_ENABLED and POOL_TARGET > 0:
            self._workers.append(asyncio.create_task(self._refill_loop()))

    # ---------- public API ----------
    async def request(self, order_id: int, region: str, priority: bool = False,
                      prefix: Optional[str] = None) -> Optional[dict]:
        """Get one ready account: from the pool instantly, else queued fairly.

        V12: `prefix` -> only a stock bot with that name prefix is taken; otherwise
        the request is generated fresh with a `<prefix><random>` name.
        """
        if not self._started:
            self.start()
        self.last_region = str(region or "BD").upper() or "BD"
        pfx = str(prefix or "").strip() or None
        acc = self.pool.take(region, prefix=pfx)
        if acc:
            self.from_pool += 1
            try:
                if self.on_taken:
                    self.on_taken(acc)
            except Exception:
                pass
            return acc
        loop = asyncio.get_running_loop()
        fut: "asyncio.Future" = loop.create_future()
        # name is allocated when the request is actually picked (cancelled requests burn no number)
        req = _BotRequest(order_id, "", str(region).upper(), fut, priority, pfx)
        self._enqueue(req)
        return await fut

    def pending_count(self) -> int:
        return sum(len(q) for q in self._pending.values())

    def pending_orders(self) -> int:
        return len(self._pending)

    def queue_position(self, order_id: int) -> int:
        """How many requests are queued ahead of this order."""
        if order_id not in self._pending:
            return 0
        ahead = 0
        first = True
        for oid in self._rr:
            q = self._pending.get(oid)
            if not q:
                continue
            if oid == order_id:
                if first or True:
                    # requests of this order ahead of its newest one
                    ahead += max(0, len(q) - 1)
                break
            ahead += len(q)
        return ahead

    def throughput_per_min(self) -> float:
        now = time.time()
        recent = [t for t in self.done_times if now - t <= 60.0]
        return float(len(recent))

    def snapshot(self) -> Dict[str, Any]:
        return {
            "pending_bots": self.pending_count(),
            "pending_orders": self.pending_orders(),
            "generated": self.generated,
            "failed": self.failed,
            "from_pool": self.from_pool,
            "per_min": self.throughput_per_min(),
            "workers": GEN_WORKERS,
            "last_error": self.last_error[:120],
            "recent_errors": recent_errors(3),
        }

    # ---------- internals ----------
    def _enqueue(self, req: _BotRequest) -> None:
        q = self._pending.get(req.order_id)
        if q is None:
            q = deque()
            self._pending[req.order_id] = q
        if req.priority:
            q.appendleft(req)
        else:
            q.append(req)
        if req.order_id not in self._rr:
            self._rr.append(req.order_id)
        if self._wake:
            self._wake.set()

    def _pop(self) -> Optional[_BotRequest]:
        while self._rr:
            oid = self._rr.popleft()
            q = self._pending.get(oid)
            if not q:
                self._pending.pop(oid, None)
                continue
            req = q.popleft()
            if q:
                self._rr.append(oid)
            else:
                self._pending.pop(oid, None)
            return req
        return None

    async def _worker_loop(self, idx: int) -> None:
        while True:
            req = self._pop()
            if req is None:
                self._wake.clear()
                if self.pending_count() > 0:
                    continue
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=1.0)
                except asyncio.TimeoutError:
                    pass
                continue
            if req.fut.done():
                continue
            acc = None
            try:
                if not req.name:
                    if self._alloc_name:
                        try:
                            req.name = await self._alloc_name(req.prefix)
                        except TypeError:
                            req.name = await self._alloc_name()
                    else:
                        req.name = f"SH-GLORY-{int(time.time() * 1000) % 100000}"
                # A hung HTTP call inside one generation must NEVER block a worker forever,
                # otherwise the whole queue stalls after a few bad accounts.
                acc = await asyncio.wait_for(
                    asyncio.to_thread(self._generate, req.name, req.region),
                    timeout=GEN_TIMEOUT,
                )
                if acc and req.prefix:
                    try:
                        acc["name_prefix"] = req.prefix
                    except Exception:
                        pass
            except asyncio.TimeoutError:
                self.last_error = f"generate timeout {int(GEN_TIMEOUT)}s ({req.region})"
                note_last_error(self.last_error)
                acc = None
            except Exception as e:
                self.last_error = f"{type(e).__name__}: {e}"
                note_last_error(self.last_error)
                acc = None
            if not acc:
                # pull the real step error out of guest_generator (if importable)
                try:
                    import guest_generator as _gg
                    _why = _gg.last_error_text(2)
                except Exception:
                    _why = ""
                if _why and not self.last_error.startswith("generate timeout"):
                    self.last_error = _why
            if acc:
                self.generated += 1
                self.done_times.append(time.time())
                try:
                    if self.on_generated:
                        self.on_generated(acc, "order")
                except Exception:
                    pass
                if not req.fut.done():
                    req.fut.set_result(acc)
            else:
                self.failed += 1
                if not req.fut.done():
                    req.fut.set_result(None)

    async def _refill_loop(self) -> None:
        """Keep the pool warm — only when no order is waiting (orders have priority)."""
        while True:
            try:
                await asyncio.sleep(2.0)
                if self.pending_count() > 0:
                    continue
                _reg = str(self.last_region or "BD").upper() or "BD"
                if self.pool.size_region(_reg) >= POOL_TARGET:
                    continue
                name = await self._alloc_name() if self._alloc_name else None
                if not name:
                    continue
                acc = await asyncio.wait_for(
                    asyncio.to_thread(self._generate, str(name), _reg),
                    timeout=GEN_TIMEOUT,
                )
                if acc:
                    self.pool.put(acc)
                    self.done_times.append(time.time())
                    self.generated += 1
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.last_error = f"refill: {e}"
                await asyncio.sleep(5.0)


SCHEDULER = OrderScheduler(POOL)


def scheduler_snapshot() -> Dict[str, Any]:
    return {
        "queue": SCHEDULER.snapshot(),
        "gate": REG_GATE.snapshot(),
        "capacity": BOT_CAPACITY.snapshot(),
        "pool": POOL.snapshot(),
        "limits": {
            "max_live_bots": MAX_LIVE_BOTS,
            "gen_workers": GEN_WORKERS,
            "pool_target": POOL_TARGET,
            "gen_timeout": GEN_TIMEOUT,
            "join_concurrency": JOIN_CONCURRENCY,
            "login_concurrency": LOGIN_CONCURRENCY,
        },
    }
