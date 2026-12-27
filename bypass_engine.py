# -*- coding: utf-8 -*-
"""
SH WEBLAB — V13 BYPASS ENGINE
=============================
Three layers that used to be missing / single-lane:

  1. ProxyPool   — many exit IPs (HTTP/SOCKS5), health-checked, sticky per
                   account flow (register -> token -> MajorRegister ->
                   MajorLogin -> GetLoginData MUST leave through one IP),
                   auto cooldown on failure / 429, least-busy selection.
  2. LaneGate    — one adaptive pace per proxy lane (instead of one global
                   gate that serialised every worker), plus a shared
                   StormBrake that freezes all lanes briefly when Garena
                   starts throwing 429 at us.
  3. DevicePool  — real-looking, non-repeating device fingerprints
                   (model / android / build / gpu / opengl / resolution /
                   dpi / cpu / ram / carrier) instead of one hardcoded
                   "samsung SM-E135F" for every account.

Config (env):

  SH_PROXIES            comma separated, e.g.
                        "BD=socks5://u:p@h:p,IND=http://u:p@h:p"
                        "socks5://u:p@h:p" (no region = any region)
  SH_PROXY_FILE         default ./proxies.txt   (one per line, optional
                        "<REGION>|" prefix or "#REGION" suffix)
  SH_PROXY_REQUIRED     1 = never fall back to the direct IP
  SH_PROXY_HEALTH       1 = background health checker (default 1)
  SH_PROXY_CHECK_EVERY  health check interval, default 120s
  SH_PROXY_MAX_FAILS    fails before a lane is benched, default 3
  SH_LANE_MIN_GAP       fastest per-lane spacing, default 0.25s
  SH_LANE_MAX_GAP       slowest per-lane spacing, default 12s
  SH_STORM_WINDOW       storm window seconds, default 30
  SH_STORM_THRESHOLD    429 ratio that trips the brake, default 0.35
  SH_STORM_PAUSE        brake pause seconds, default 8
  SH_FP_UNIQUE_KEEP     how many recent fingerprints to avoid, default 5000
  SH_DEVICE_POOL        comma separated model filters (optional)
"""

import os
import random
import re
import threading
import time
import uuid
from collections import deque
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

try:
    import requests
except Exception:  # pragma: no cover
    requests = None


CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))


def _env_str(name: str, default: str = "") -> str:
    try:
        return str(os.environ.get(name, default) or "").strip()
    except Exception:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(_env_str(name, str(default)) or default)
    except Exception:
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(float(_env_str(name, str(default)) or default))
    except Exception:
        return default


# ==============================================================================
#  1) STORM BRAKE  — shared by every lane
# ==============================================================================
class StormBrake:
    """Watches the last N seconds of results. If Garena starts answering 429
    at a high ratio, every lane waits a short while (instead of hammering)."""

    def __init__(self, window: float = 30.0, threshold: float = 0.35,
                 pause: float = 8.0):
        self.window = float(window)
        self.threshold = float(threshold)
        self.pause = float(pause)
        self._cv = threading.Condition()
        self._events: deque = deque()          # (ts, ok_bool)
        self._until = 0.0
        self.trips = 0
        self.ok = 0
        self.limited = 0

    def _prune(self, now: float) -> None:
        cut = now - self.window
        while self._events and self._events[0][0] < cut:
            self._events.popleft()

    def note(self, ok: bool) -> None:
        with self._cv:
            now = time.time()
            self._events.append((now, bool(ok)))
            self._prune(now)
            if ok:
                self.ok += 1
            else:
                self.limited += 1
            if len(self._events) >= 12:
                bad = sum(1 for _, o in self._events if not o)
                ratio = bad / float(len(self._events))
                if ratio >= self.threshold:
                    # back off in proportion to the burst
                    wait = self.pause * min(3.0, 0.6 + ratio)
                    self._until = max(self._until, now + wait)
                    self.trips += 1
                    self._events.clear()
            self._cv.notify_all()

    def wait(self) -> None:
        """Block while the brake is on. Returns as soon as it is released."""
        with self._cv:
            while True:
                now = time.time()
                left = self._until - now
                if left <= 0:
                    return
                self._cv.wait(timeout=min(left, 0.5))

    def snapshot(self) -> Dict[str, Any]:
        with self._cv:
            now = time.time()
            self._prune(now)
            bad = sum(1 for _, o in self._events if not o)
            return {
                "window": self.window,
                "threshold": self.threshold,
                "pause": self.pause,
                "tripped": self.trips,
                "paused_for": round(max(0.0, self._until - now), 2),
                "recent_429_ratio": round(bad / len(self._events), 3) if self._events else 0.0,
                "ok": self.ok,
                "limited": self.limited,
            }


# ==============================================================================
#  2) LANE GATE  — adaptive pacing for ONE exit IP
# ==============================================================================
class LaneGate:
    """Same ideas as scheduler.AdaptiveGate but per proxy lane, with jitter
    so threads do not line up, and Retry-After aware backoff."""

    def __init__(self, name: str, min_gap: float, max_gap: float,
                 brake: Optional[StormBrake] = None):
        self.name = name
        self.min_gap = max(0.02, float(min_gap))
        self.max_gap = max(self.min_gap, float(max_gap))
        self.gap = self.min_gap
        self.brake = brake
        self._cv = threading.Condition()
        self._next_at = 0.0
        self.ok = 0
        self.limited = 0

    def acquire(self) -> None:
        if self.brake is not None:
            self.brake.wait()
        with self._cv:
            while True:
                now = time.time()
                wait = self._next_at - now
                if wait <= 0:
                    jitter = 0.0
                    if self.gap > 0.05:
                        jitter = random.uniform(0.0, min(0.15, self.gap * 0.35))
                    self._next_at = now + self.gap + jitter
                    return
                self._cv.wait(timeout=min(wait, 0.5))

    def success(self) -> None:
        with self._cv:
            self.ok += 1
            if self.gap > self.min_gap:
                self.gap = max(self.min_gap, self.gap * 0.92)
            self._cv.notify_all()

    def rate_limited(self, cooldown: float = 0.0) -> None:
        with self._cv:
            self.limited += 1
            self.gap = min(self.max_gap, max(self.gap * 1.6, 0.9))
            now = time.time()
            self._next_at = max(self._next_at,
                                now + max(float(cooldown or 0.0), self.gap))
            self._cv.notify_all()
        if self.brake is not None:
            self.brake.note(False)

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


# ==============================================================================
#  3) PROXY POOL  — one lane per exit IP
# ==============================================================================
class ProxyLane:
    def __init__(self, url: str, region: str = "", gate: Optional[LaneGate] = None):
        self.id = uuid.uuid4().hex[:8]
        self.url = url                      # e.g. socks5://u:p@1.2.3.4:1080
        self.region = (region or "").strip().upper()
        self.gate = gate or LaneGate("lane-" + self.id,
                                     _env_float("SH_LANE_MIN_GAP", 0.25),
                                     _env_float("SH_LANE_MAX_GAP", 12.0))
        self.inflight = 0
        self.ok = 0
        self.fails = 0
        self.consec_fails = 0
        self.limited = 0
        self.banned_until = 0.0
        self.last_used = 0.0
        self.last_error = ""
        self.latency = 0.0
        self.exit_ip = ""
        self.alive = True
        self.checked_at = 0.0

    @property
    def label(self) -> str:
        # V18 — the direct lane has an empty url; before this it printed as
        # "http://?:" in every log line, which told nobody anything.
        if self.id == "direct" or not self.url:
            return "direct"
        try:
            p = urlparse(self.url)
            host = p.hostname or "?"
            return f"{p.scheme or 'http'}://{host}:{p.port or ''}"
        except Exception:
            return self.url[:24]

    def ready_at(self, now: Optional[float] = None) -> bool:
        now = time.time() if now is None else now
        return self.alive and now >= self.banned_until

    def snapshot(self) -> Dict[str, Any]:
        now = time.time()
        return {
            "id": self.id,
            "proxy": self.label,
            "region": self.region or "ANY",
            "alive": self.alive,
            "inflight": self.inflight,
            "ok": self.ok,
            "fails": self.fails,
            "limited": self.limited,
            "exit_ip": self.exit_ip,
            "latency": round(self.latency, 2),
            "cooldown": round(max(0.0, self.banned_until - now), 1),
            "last_error": self.last_error[:80],
            "gate": self.gate.snapshot(),
        }


def _parse_proxy_line(line: str) -> Optional[Tuple[str, str]]:
    """Returns (region_or_empty, url) or None."""
    s = (line or "").strip()
    if not s or s.startswith("#"):
        return None
    region = ""
    # "BD|socks5://..." or "BD=socks5://..."
    m = re.match(r"^([A-Za-z]{2,6})\s*[|=]\s*(\S+)$", s)
    if m and "://" in m.group(2):
        region, s = m.group(1).upper(), m.group(2)
    else:
        # "socks5://... #BD"  /  "socks5://... @BD"
        m2 = re.match(r"^(\S+)\s*(?:#|@)\s*([A-Za-z]{2,6})$", s)
        if m2 and "://" in m2.group(1):
            s, region = m2.group(1), m2.group(2).upper()
    # "host:port" -> http://host:port
    if "://" not in s:
        if not re.match(r"^[^\s:]+:\d+$", s):
            return None
        s = "http://" + s
    # keep only scheme://user:pass@host:port
    try:
        p = urlparse(s)
        if not p.hostname:
            return None
    except Exception:
        return None
    return region, s


class IpCooldown(RuntimeError):
    """V18 — raised by ProxyPool.lease() when the only exit is the direct IP
    and Garena is still rate-limiting it. `left` = seconds remaining."""

    def __init__(self, left: float):
        self.left = float(left)
        super().__init__("direct IP rate-limited (429), cooldown %.0fs" % self.left)


class ProxyPool:
    def __init__(self, brake: Optional[StormBrake] = None):
        self.brake = brake or StormBrake(
            window=_env_float("SH_STORM_WINDOW", 30.0),
            threshold=_env_float("SH_STORM_THRESHOLD", 0.35),
            pause=_env_float("SH_STORM_PAUSE", 8.0),
        )
        self._lock = threading.Lock()
        self._lanes: List[ProxyLane] = []
        self._direct: Optional[ProxyLane] = None
        self._seed = random.SystemRandom()
        self.loaded_at = 0.0
        self._loaded_once = False
        self._watchdog = None
        self._watchdog_stop = threading.Event()
        self.last_lease_error = ""
        # V18 — IP-level breaker for the direct lane. With no proxies every
        # worker shares ONE exit IP, so a 429 is not "this lane is slow", it is
        # "the whole box is blocked". Before this, each worker kept retrying on
        # its own and an order burned all 3 waves in ~40s, every one of them
        # hitting 429 again. Now the whole process waits out the block.
        self.direct_blocked_until = 0.0
        self.direct_limited = 0
        self.direct_consec = 0

    # ------------------------------------------------------------------ load
    def _build_lane(self, region: str, url: str) -> ProxyLane:
        gate = LaneGate(
            name=(region or "ANY") + "-" + uuid.uuid4().hex[:6],
            min_gap=_env_float("SH_LANE_MIN_GAP", 0.25),
            max_gap=_env_float("SH_LANE_MAX_GAP", 12.0),
            brake=self.brake,
        )
        return ProxyLane(url, region, gate)

    def load(self, extra_lines: Optional[List[str]] = None,
             force: bool = False) -> int:
        """(Re)read proxies from env + file. Returns number of proxy lanes.
        Cheap no-op when already loaded and nothing new was passed."""
        if self._loaded_once and not extra_lines and not force:
            return len(self._lanes)
        raw: List[str] = []
        env = _env_str("SH_PROXIES")
        if env:
            for chunk in env.split(","):
                if chunk.strip():
                    raw.append(chunk.strip())
        path = _env_str("SH_PROXY_FILE") or os.path.join(CURRENT_DIR, "proxies.txt")
        if not os.path.isabs(path):
            path = os.path.join(CURRENT_DIR, path)
        try:
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8", errors="ignore") as f:
                    for line in f:
                        raw.append(line.strip())
        except Exception:
            pass
        if extra_lines:
            raw.extend([str(x) for x in extra_lines])

        lanes: List[ProxyLane] = []
        seen = set()
        for line in raw:
            parsed = _parse_proxy_line(line)
            if not parsed:
                continue
            region, url = parsed
            if url in seen:
                continue
            seen.add(url)
            lanes.append(self._build_lane(region, url))

        with self._lock:
            old = {l.url: l for l in self._lanes}
            for lane in lanes:
                prev = old.get(lane.url)
                if prev is not None:            # keep stats/cooldown on reload
                    lane.ok = prev.ok
                    lane.fails = prev.fails
                    lane.limited = prev.limited
                    lane.exit_ip = prev.exit_ip
                    lane.latency = prev.latency
                    lane.gate = prev.gate
                    lane.banned_until = prev.banned_until
            self._lanes = lanes
            self._direct = None if lanes else self._get_direct_locked()
            self.loaded_at = time.time()
            self._loaded_once = True
            # always have a direct lane object so callers never get None
            if self._direct is None and lanes:
                self._direct = self._make_direct_lane()
        return len(lanes)

    def _make_direct_lane(self) -> ProxyLane:
        gate = LaneGate(
            name="direct",
            min_gap=_env_float("SH_LANE_MIN_GAP", 0.25),
            max_gap=_env_float("SH_LANE_MAX_GAP", 12.0),
            brake=self.brake,
        )
        lane = ProxyLane("", "", gate)
        lane.id = "direct"
        return lane

    def _get_direct_locked(self) -> ProxyLane:
        direct = self._direct
        if direct is None:
            direct = self._make_direct_lane()
            self._direct = direct
        return direct

    @property
    def direct(self) -> ProxyLane:
        with self._lock:
            return self._get_direct_locked()

    @property
    def has_proxies(self) -> bool:
        with self._lock:
            return bool(self._lanes)

    def lanes(self) -> List[ProxyLane]:
        with self._lock:
            return list(self._lanes)

    def size(self) -> int:
        with self._lock:
            return len(self._lanes)

    # ------------------------------------------------------------- selection
    def _candidates(self, region: str) -> List[ProxyLane]:
        reg = (region or "").upper()
        allr = self.lanes()
        if not allr:
            return []
        if reg:
            tagged = [l for l in allr if l.region == reg]
            if tagged:
                return tagged
            untagged = [l for l in allr if not l.region]
            if untagged:
                return untagged
        return allr

    def _ensure_loaded(self) -> None:
        """Lazy load on first use (so bot_stock / terminal paths also get proxies
        even if nobody called init_proxies() explicitly)."""
        if not self._loaded_once:
            try:
                self.load()
                if self.has_proxies:
                    self.start_watchdog()
            except Exception:
                pass

    # ---- V18: direct-IP breaker helpers -------------------------------
    def direct_cooldown_left(self) -> float:
        return max(0.0, self.direct_blocked_until - time.time())

    def note_direct_429(self, retry_after: float = 0.0) -> float:
        """Record a 429 on the direct IP. Backoff doubles per consecutive hit."""
        with self._lock:
            self.direct_limited += 1
            self.direct_consec += 1
            base = _env_float("SH_DIRECT_COOLDOWN_BASE", 30.0)
            cap = _env_float("SH_DIRECT_COOLDOWN_MAX", 300.0)
            wait = min(cap, base * (2 ** min(4, self.direct_consec - 1)))
            if retry_after:
                wait = max(wait, min(cap, float(retry_after)))
            self.direct_blocked_until = max(self.direct_blocked_until,
                                            time.time() + wait)
            return wait

    def note_direct_ok(self) -> None:
        with self._lock:
            self.direct_consec = 0

    def _lease_direct(self) -> ProxyLane:
        left = self.direct_cooldown_left()
        if left > 0:
            raise IpCooldown(left)
        lane = self.direct
        with self._lock:
            lane.inflight += 1
            lane.last_used = time.time()
        return lane

    def lease(self, region: str = "") -> ProxyLane:
        """Pick the best ready lane. Least in-flight, then fastest, then random."""
        self._ensure_loaded()
        cands = self._candidates(region)
        required = _env_str("SH_PROXY_REQUIRED", "0").lower() in ("1", "true", "yes", "on")
        now = time.time()

        if not cands:
            if required:
                raise RuntimeError("no proxy lanes available (SH_PROXY_REQUIRED=1)")
            return self._lease_direct()

        ready = [l for l in cands if l.ready_at(now)]
        if not ready:
            # V14 — separate "benched for a while" from "permanently dead".
            # Before this, a pool of dead proxies fell through to a dead lane and
            # every generation hung until the 120s watchdog: the panel only said
            # "Bot generation failed".
            live = [l for l in cands if getattr(l, "alive", True)]
            if not live:
                self.last_lease_error = "all %d proxy lane(s) dead" % len(cands)
                if required:
                    raise RuntimeError(self.last_lease_error)
                return self._lease_direct()
            candidate = min(live, key=lambda l: l.banned_until)
            wait = max(0.0, min(5.0, candidate.banned_until - now))
            time.sleep(wait)
            ready = [l for l in live if l.ready_at()] or [candidate]

        ready.sort(key=lambda l: (l.inflight, l.latency or 0.0, l.fails * 0.5,
                                  self._seed.random()))
        lane = ready[0]
        with self._lock:
            lane.inflight += 1
            lane.last_used = now
        return lane

    def release(self, lane: Optional[ProxyLane]) -> None:
        if lane is None:
            return
        with self._lock:
            lane.inflight = max(0, lane.inflight - 1)

    # --------------------------------------------------------------- feedback
    def report(self, lane: Optional[ProxyLane], ok: bool,
               status: Optional[int] = None, retry_after: float = 0.0) -> None:
        if lane is None:
            return
        now = time.time()
        is_direct = getattr(lane, "id", "") == "direct"
        if status == 429 or (not ok and status == 429):
            with self._lock:
                lane.limited += 1
                lane.fails += 1
                lane.consec_fails += 1
                lane.last_error = "429"
                cool = max(retry_after or 0.0, min(60.0, 4.0 + 2.0 * lane.consec_fails))
                lane.banned_until = max(lane.banned_until, now + cool)
            lane.gate.rate_limited(cool)
            if is_direct:
                # V18 — the single shared IP is blocked: freeze the whole box
                self.note_direct_429(retry_after)
            return
        if ok:
            with self._lock:
                lane.ok += 1
                lane.consec_fails = 0
                lane.last_error = ""
            lane.gate.success()
            self.brake.note(True)
            if is_direct:
                self.note_direct_ok()
            return
        # hard failure (connect / timeout / bad exit)
        with self._lock:
            lane.fails += 1
            lane.consec_fails += 1
            lane.last_error = "failed"
            max_fails = max(1, _env_int("SH_PROXY_MAX_FAILS", 3))
            if lane.consec_fails >= max_fails:
                lane.banned_until = max(lane.banned_until, now + 30.0 * min(4, lane.consec_fails))
            else:
                lane.banned_until = max(lane.banned_until, now + 3.0 * lane.consec_fails)
        self.brake.note(False)

    def mark_dead(self, lane: Optional[ProxyLane], seconds: float = 120.0) -> None:
        if lane is None or lane.id == "direct":
            return
        with self._lock:
            lane.alive = False
            lane.banned_until = max(lane.banned_until, time.time() + seconds)
            lane.last_error = "dead"

    def set_exit_ip(self, lane: Optional[ProxyLane], ip: str) -> None:
        if lane is None or not ip:
            return
        with self._lock:
            lane.exit_ip = ip

    # ------------------------------------------------------------ health check
    @staticmethod
    def _probe(url: str, timeout: float = 8.0) -> Tuple[bool, float, str]:
        """Check a proxy by asking an ip-echo endpoint. Returns (ok, seconds, ip)."""
        if requests is None:
            return False, 0.0, ""
        proxies = {"http": url, "https": url}
        t0 = time.time()
        try:
            r = requests.get("https://api.ipify.org?format=json",
                             proxies=proxies, timeout=timeout, verify=False)
            dt = time.time() - t0
            if r.status_code == 200:
                ip = ""
                try:
                    ip = str(r.json().get("ip") or "")
                except Exception:
                    ip = r.text.strip()[:40]
                return bool(ip), dt, ip
        except Exception:
            pass
        return False, time.time() - t0, ""

    def check_all(self, timeout: float = 8.0) -> Dict[str, Any]:
        """Health-check every proxy lane in parallel. Returns a summary."""
        lanes = self.lanes()
        if not lanes:
            return {"checked": 0, "alive": 0, "lanes": []}
        from concurrent.futures import ThreadPoolExecutor
        results = []

        def _one(lane: ProxyLane):
            ok, dt, ip = self._probe(lane.url, timeout)
            now = time.time()
            with self._lock:
                lane.checked_at = now
                lane.latency = dt if ok else lane.latency
                if ok:
                    lane.alive = True
                    lane.exit_ip = ip or lane.exit_ip
                    lane.consec_fails = 0
                    lane.banned_until = 0.0
                else:
                    lane.alive = False
                    lane.last_error = "probe_failed"
            return lane.id, ok, ip, round(dt, 2)

        workers = min(32, max(1, len(lanes)))
        with ThreadPoolExecutor(max_workers=workers) as ex:
            for lane, res in zip(lanes, ex.map(_one, lanes)):
                results.append(res)
        alive = sum(1 for r in results if r[1])
        return {"checked": len(results), "alive": alive, "lanes": results}

    def start_watchdog(self) -> None:
        if _env_str("SH_PROXY_HEALTH", "1").lower() in ("0", "false", "no", "off"):
            return
        if self._watchdog is not None and self._watchdog.is_alive():
            return
        interval = max(20.0, _env_float("SH_PROXY_CHECK_EVERY", 120.0))

        def _loop():
            # first pass after a short delay so startup is not blocked
            self._watchdog_stop.wait(5.0)
            while not self._watchdog_stop.is_set():
                try:
                    if self.has_proxies:
                        self.check_all(timeout=8.0)
                except Exception:
                    pass
                self._watchdog_stop.wait(interval)

        self._watchdog = threading.Thread(target=_loop, name="sh-proxy-health", daemon=True)
        self._watchdog.start()

    def stop_watchdog(self) -> None:
        self._watchdog_stop.set()

    # ---------------------------------------------------------------- summary
    def snapshot(self) -> Dict[str, Any]:
        lanes = self.lanes()
        now = time.time()
        return {
            "proxy_count": len(lanes),
            "proxy_required": _env_str("SH_PROXY_REQUIRED", "0").lower() in ("1", "true", "yes", "on"),
            "alive": sum(1 for l in lanes if l.alive),
            "ready": sum(1 for l in lanes if l.ready_at(now)),
            "inflight": sum(l.inflight for l in lanes),
            "direct_fallback": not lanes,
            "direct_cooldown": round(self.direct_cooldown_left(), 1),
            "direct_limited": self.direct_limited,
            "direct_consec": self.direct_consec,
            "last_lease_error": self.last_lease_error,
            "storm": self.brake.snapshot(),
            "lanes": [l.snapshot() for l in lanes][:80],
        }


# ==============================================================================
#  4) DEVICE POOL  — non-repeating, realistic fingerprints
# ==============================================================================
# (brand, model, [android versions], gpu_renderer, gpu_open_gl, cpu_abi, ram_mb, dpi, w, h)
_DEVICE_ROWS: List[Tuple[str, str, List[str], str, str, str, int, int, int, int]] = [
    ("samsung", "SM-A155F", ["14", "13"], "Mali-G57 MC2", "OpenGL ES 3.2 v1.r32p1-01bet0-mbs2v41_0.6d20ec041e51b2f2d25dfc265586ebe8", "ARMv8-A | 2002 | 8", 6144, 420, 1080, 2340),
    ("samsung", "SM-A155M", ["14"], "Mali-G57 MC2", "OpenGL ES 3.2 v1.r32p1-01bet0-mbs2v41_0.6d20ec041e51b2f2d25dfc265586ebe8", "ARMv8-A | 2002 | 8", 4096, 420, 1080, 2340),
    ("samsung", "SM-A546E", ["14", "13"], "Xclipse 530", "OpenGL ES 3.2 v1.r32p1-01bet0-mbs2v41_0.6d20ec041e51b2f2d25dfc265586ebe8", "ARMv8-A | 2002 | 8", 8192, 450, 1080, 2340),
    ("samsung", "SM-G991B", ["13", "12"], "Mali-G78 MP14", "OpenGL ES 3.2 v1.r26p0-01eac0.5b8a1a1a5d5b1a5e1a5c1a5a1a5a1a5a", "ARMv8-A | 2002 | 8", 8192, 420, 1080, 2400),
    ("samsung", "SM-M135F", ["14", "13"], "Mali-G52", "OpenGL ES 3.2 v1.r32p1-01bet0-mbs2v41_0.6d20ec041e51b2f2d25dfc265586ebe8", "ARMv8-A | 2002 | 8", 6144, 400, 1080, 2408),
    ("Xiaomi", "23021RAAEG", ["14", "13"], "Adreno (TM) 610", "OpenGL ES 3.2 V@0615.0 (GIT@8c3f2a0)", "ARMv8-A | 2002 | 8", 6144, 440, 1080, 2400),
    ("Xiaomi", "2201116TG", ["13", "12"], "Adreno (TM) 619", "OpenGL ES 3.2 V@0530.0 (GIT@1a7e6d0)", "ARMv8-A | 2002 | 8", 8192, 440, 1080, 2400),
    ("Xiaomi", "22111317PI", ["14"], "Adreno (TM) 642L", "OpenGL ES 3.2 V@0630.0 (GIT@d5ceb1a)", "ARMv8-A | 2002 | 8", 8192, 446, 1080, 2400),
    ("Redmi", "22071219CG", ["14", "13"], "Mali-G57 MC2", "OpenGL ES 3.2 v1.r32p1-01bet0-mbs2v41_0.6d20ec041e51b2f2d25dfc265586ebe8", "ARMv8-A | 2002 | 8", 6144, 409, 1080, 2400),
    ("Redmi", "23117RA68G", ["14"], "Mali-G57 MC2", "OpenGL ES 3.2 v1.r32p1-01bet0-mbs2v41_0.6d20ec041e51b2f2d25dfc265586ebe8", "ARMv8-A | 2002 | 8", 8192, 409, 1080, 2400),
    ("vivo", "V2244", ["14", "13"], "Mali-G52 MC2", "OpenGL ES 3.2 v1.r32p1-01bet0-mbs2v41_0.6d20ec041e51b2f2d25dfc265586ebe8", "ARMv8-A | 2002 | 8", 8192, 405, 1080, 2408),
    ("vivo", "V2230", ["13", "12"], "Mali-G77 MC9", "OpenGL ES 3.2 v1.r26p0-01eac0.5b8a1a1a5d5b1a5e1a5c1a5a1a5a1a5a", "ARMv8-A | 2002 | 8", 8192, 405, 1080, 2400),
    ("OPPO", "CPH2385", ["14", "13"], "Mali-G57 MC2", "OpenGL ES 3.2 v1.r32p1-01bet0-mbs2v41_0.6d20ec041e51b2f2d25dfc265586ebe8", "ARMv8-A | 2002 | 8", 8192, 409, 1080, 2400),
    ("OPPO", "CPH2477", ["13"], "Adreno (TM) 610", "OpenGL ES 3.2 V@0615.0 (GIT@8c3f2a0)", "ARMv8-A | 2002 | 8", 6144, 270, 720, 1612),
    ("realme", "RMX3472", ["14", "13"], "Mali-G57 MC2", "OpenGL ES 3.2 v1.r32p1-01bet0-mbs2v41_0.6d20ec041e51b2f2d25dfc265586ebe8", "ARMv8-A | 2002 | 8", 6144, 409, 1080, 2412),
    ("realme", "RMX3630", ["13", "12"], "Adreno (TM) 610", "OpenGL ES 3.2 V@0615.0 (GIT@8c3f2a0)", "ARMv8-A | 2002 | 8", 6144, 405, 1080, 2412),
    ("OnePlus", "CPH2387", ["14", "13"], "Adreno (TM) 730", "OpenGL ES 3.2 V@0620.0 (GIT@a1b2c3d)", "ARMv8-A | 2002 | 8", 8192, 450, 1080, 2412),
    ("motorola", "moto g54 5G", ["14"], "Mali-G57 MC2", "OpenGL ES 3.2 v1.r32p1-01bet0-mbs2v41_0.6d20ec041e51b2f2d25dfc265586ebe8", "ARMv8-A | 2002 | 8", 8192, 405, 1080, 2400),
    ("motorola", "moto g23", ["13", "12"], "Mali-G52 MC2", "OpenGL ES 3.2 v1.r32p1-01bet0-mbs2v41_0.6d20ec041e51b2f2d25dfc265586ebe8", "ARMv8-A | 2002 | 8", 4096, 270, 720, 1600),
    ("TECNO", "TECNO KI5q", ["14", "13"], "Mali-G57 MC2", "OpenGL ES 3.2 v1.r32p1-01bet0-mbs2v41_0.6d20ec041e51b2f2d25dfc265586ebe8", "ARMv8-A | 2002 | 8", 4096, 396, 720, 1612),
    ("TECNO", "TECNO CK7n", ["14"], "Mali-G57 MC2", "OpenGL ES 3.2 v1.r32p1-01bet0-mbs2v41_0.6d20ec041e51b2f2d25dfc265586ebe8", "ARMv8-A | 2002 | 8", 8192, 480, 1080, 2460),
    ("Infinix", "Infinix X6833B", ["14", "13"], "Mali-G57 MC2", "OpenGL ES 3.2 v1.r32p1-01bet0-mbs2v41_0.6d20ec041e51b2f2d25dfc265586ebe8", "ARMv8-A | 2002 | 8", 6144, 396, 1080, 2408),
    ("Infinix", "Infinix X6831", ["13", "12"], "Mali-G52 MC2", "OpenGL ES 3.2 v1.r32p1-01bet0-mbs2v41_0.6d20ec041e51b2f2d25dfc265586ebe8", "ARMv8-A | 2002 | 8", 6144, 396, 1080, 2408),
    ("itel", "itel A665L", ["14", "13"], "Mali-G52", "OpenGL ES 3.2 v1.r32p1-01bet0-mbs2v41_0.6d20ec041e51b2f2d25dfc265586ebe8", "ARMv8-A | 2002 | 8", 4096, 270, 720, 1612),
    ("HUAWEI", "ELS-AN00", ["12", "11"], "Mali-G78", "OpenGL ES 3.2 v1.r26p0-01eac0.5b8a1a1a5d5b1a5e1a5c1a5a1a5a1a5a", "ARMv8-A | 2002 | 8", 8192, 456, 1080, 2340),
    ("Nokia", "Nokia G21", ["13", "12"], "Mali-G52", "OpenGL ES 3.2 v1.r32p1-01bet0-mbs2v41_0.6d20ec041e51b2f2d25dfc265586ebe8", "ARMv8-A | 2002 | 8", 4096, 270, 720, 1600),
    ("samsung", "SM-A047F", ["13", "12"], "Mali-G52", "OpenGL ES 3.2 v1.r32p1-01bet0-mbs2v41_0.6d20ec041e51b2f2d25dfc265586ebe8", "ARMv8-A | 2002 | 8", 4096, 270, 720, 1600),
    ("samsung", "SM-S911B", ["14", "13"], "Adreno (TM) 740", "OpenGL ES 3.2 V@0615.0 (GIT@8c3f2a0)", "ARMv8-A | 2002 | 8", 8192, 480, 1080, 2340),
    ("Xiaomi", "2312DRA50G", ["14"], "Adreno (TM) 642L", "OpenGL ES 3.2 V@0630.0 (GIT@d5ceb1a)", "ARMv8-A | 2002 | 8", 8192, 446, 1080, 2400),
    ("Redmi", "23076RN4BI", ["13", "12"], "Mali-G68 MC4", "OpenGL ES 3.2 v1.r32p1-01bet0-mbs2v41_0.6d20ec041e51b2f2d25dfc265586ebe8", "ARMv8-A | 2002 | 8", 8192, 440, 1080, 2460),
    ("vivo", "V2250", ["14", "13"], "Mali-G77 MC9", "OpenGL ES 3.2 v1.r26p0-01eac0.5b8a1a1a5d5b1a5e1a5c1a5a1a5a1a5a", "ARMv8-A | 2002 | 8", 8192, 405, 1080, 2400),
    ("OPPO", "CPH2569", ["14"], "Mali-G57 MC2", "OpenGL ES 3.2 v1.r32p1-01bet0-mbs2v41_0.6d20ec041e51b2f2d25dfc265586ebe8", "ARMv8-A | 2002 | 8", 6144, 409, 1080, 2400),
    ("OnePlus", "CPH2573", ["14", "13"], "Adreno (TM) 720", "OpenGL ES 3.2 V@0620.0 (GIT@a1b2c3d)", "ARMv8-A | 2002 | 8", 12288, 450, 1080, 2412),
]

_ANDROID_BUILDS = {
    "14": ["UP1A.231005.007", "UKQ1.230924.001", "UP1A.231005.007", "UQ1A.240205.002"],
    "13": ["TP1A.220624.014", "TKQ1.220829.002", "TP1A.220905.001"],
    "12": ["SP1A.210812.003", "SKQ1.211006.001", "SP2A.220505.008"],
    "11": ["RP1A.200720.012", "RKQ1.211001.002"],
}

_ANDROID_ABI = {
    "14": "ARMv8-A | 2002 | 8",
    "13": "ARMv8-A | 2002 | 8",
    "12": "ARMv8-A | 2002 | 8",
    "11": "ARMv8-A | 2002 | 8",
}

# carriers per region (field 10 / 41)
_CARRIERS = {
    "BD": ["airtel", "Grameenphone", "Robi", "Banglalink"],
    "IND": ["Jio 4G", "Airtel", "Vi India", "BSNL"],
    "PK": ["Jazz", "Zong", "Telenor", "Ufone"],
    "ME": ["STC", "Mobily", "Zain", "du"],
    "SG": ["StarHub", "Singtel", "M1"],
    "ID": ["Telkomsel", "Indosat", "XL Axiata"],
    "TH": ["AIS", "TrueMove H", "dtac"],
    "VN": ["Viettel", "Vinaphone", "Mobifone"],
    "EUROPE": ["Vodafone DE", "Telekom.de", "O2 Germany"],
    "EU": ["Vodafone", "Orange", "Telekom"],
    "CIS": ["MTS", "Beeline", "Megafon"],
    "RU": ["MTS", "Beeline", "Megafon"],
    "US": ["T-Mobile", "Verizon", "AT&T"],
    "NA": ["T-Mobile", "Verizon", "AT&T"],
    "BR": ["Vivo", "Claro", "TIM Brazil"],
    "SAC": ["Claro", "Entel", "Movistar"],
    "LK": ["Dialog", "Mobitel", "Hutch"],
}

_SCREEN_DENSITIES = [270, 320, 400, 405, 409, 420, 440, 446, 450, 480]


class DeviceFingerprint:
    __slots__ = ("brand", "model", "system_software", "gpu_renderer", "gpu_version",
                 "cpu_abi", "ram", "dpi", "width", "height", "carrier", "android",
                 "device_id")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))

    def as_tuple(self) -> Tuple[str, str, str, str]:
        model = f"{self.brand} {self.model}" if not self.model.lower().startswith(self.brand.lower()) else self.model
        return (model, self.system_software, self.gpu_renderer, self.gpu_version)

    def as_profile(self) -> Dict[str, Any]:
        """Profile dict applied on top of _REAL_CLIENT_PROFILE (overrides)."""
        return {
            "brand": self.brand,
            "model": self.model,
            "device": self.model,
            "system_software": self.system_software,
            "gpu_renderer": self.gpu_renderer,
            "gpu_version": self.gpu_version,
            "gpu_r": self.gpu_renderer,
            "gpu_v": self.gpu_version,
            "cpu_abi": self.cpu_abi,
            "ram": self.ram,
            "dpi": self.dpi,
            "resolution": [self.width, self.height],
            "width": self.width,
            "height": self.height,
            "carrier": self.carrier,
            "android": self.android,
            "unique_device_id": self.device_id,
        }

    def as_device_entry(self) -> Dict[str, Any]:
        return {
            "unique_device_id": self.device_id,
            "brand": self.brand,
            "model": self.model,
            "gpu_renderer": self.gpu_renderer,
            "gpu_version": self.gpu_version,
            "system_software": self.system_software,
            "cpu_abi": self.cpu_abi,
            "ram": self.ram,
            "dpi": self.dpi,
            "resolution": [self.width, self.height],
            "carrier": self.carrier,
        }

    def summary(self) -> str:
        return f"{self.brand} {self.model} · Android {self.android} · {self.gpu_renderer}"


class DevicePool:
    """Generates unique-looking device fingerprints and remembers recent ones
    so two accounts generated back-to-back never share the same combo."""

    def __init__(self, keep: Optional[int] = None):
        self.keep = int(keep if keep is not None else _env_int("SH_FP_UNIQUE_KEEP", 5000))
        self._lock = threading.Lock()
        self._recent: deque = deque(maxlen=max(50, self.keep))
        self._recent_set: set = set()
        self._rows = list(_DEVICE_ROWS)
        filt = _env_str("SH_DEVICE_POOL")
        if filt:
            wanted = {x.strip().lower() for x in filt.split(",") if x.strip()}
            picked = [r for r in self._rows if r[0].lower() in wanted or r[1].lower() in wanted]
            if picked:
                self._rows = picked
        self.generated = 0

    @staticmethod
    def _build_software(android: str, model: str) -> str:
        builds = _ANDROID_BUILDS.get(android, _ANDROID_BUILDS["14"])
        base = random.choice(builds)
        api = {"14": "34", "13": "33", "12": "31", "11": "30"}.get(android, "34")
        tail = "".join(random.choices("ABCDEFGHJKLMNPQRSTUVWXYZ0123456789", k=10))
        return f"Android OS {android} / API-{api} ({base}/{tail})"

    def generate(self, region: str = "BD") -> DeviceFingerprint:
        reg = (region or "BD").strip().upper() or "BD"
        brand, model, and_vers, gpu, gl, abi, ram, dpi, w, h = random.choice(self._rows)
        android = random.choice(and_vers)
        carrier = random.choice(_CARRIERS.get(reg, _CARRIERS["BD"]))

        name = model if model.lower().startswith(brand.lower()) else f"{brand} {model}"
        key = (name, android, gpu)
        with self._lock:
            for _ in range(12):
                if key not in self._recent_set:
                    break
                brand, model, and_vers, gpu, gl, abi, ram, dpi, w, h = random.choice(self._rows)
                android = random.choice(and_vers)
                carrier = random.choice(_CARRIERS.get(reg, _CARRIERS["BD"]))
                name = model if model.lower().startswith(brand.lower()) else f"{brand} {model}"
                key = (name, android, gpu)
            self._recent.append(key)
            self._recent_set.add(key)
            while len(self._recent) > self._recent.maxlen:
                old = self._recent.popleft()
                self._recent_set.discard(old)
            self.generated += 1

        return DeviceFingerprint(
            brand=brand,
            model=model,
            android=android,
            system_software=self._build_software(android, model),
            gpu_renderer=gpu,
            gpu_version=gl,
            cpu_abi=abi,
            ram=ram,
            dpi=dpi,
            width=w,
            height=h,
            carrier=carrier,
            device_id=f"Google|{uuid.uuid4()}",
        )

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "models": len(self._rows),
                "generated": self.generated,
                "recent_window": self._recent.maxlen,
            }


# ==============================================================================
#  5) PROFILE APPLY  — push a fingerprint into the MajorLogin protobuf dict
# ==============================================================================
def apply_device_to_profile(profile: Dict[Any, Any], fp: Dict[str, Any]) -> Dict[Any, Any]:
    """Mutate a MajorLogin/GetLoginData profile dict with a generated device."""
    if not fp:
        return profile
    model = str(fp.get("model") or "")
    brand = str(fp.get("brand") or "")
    if model and brand and not model.lower().startswith(brand.lower()):
        full_model = f"{brand} {model}"
    else:
        full_model = model
    sw = fp.get("system_software")
    gpu_r = fp.get("gpu_r") or fp.get("gpu_renderer")
    gpu_v = fp.get("gpu_v") or fp.get("gpu_version")
    if full_model:
        profile[25] = full_model
    if sw:
        profile[8] = sw
    if gpu_r:
        profile[17] = gpu_r
    if gpu_v:
        profile[18] = gpu_v
    if fp.get("cpu_abi"):
        profile[15] = fp["cpu_abi"]
    if fp.get("ram"):
        profile[16] = int(fp["ram"])
    if fp.get("dpi"):
        profile[14] = str(fp["dpi"])
    if fp.get("width") and fp.get("height"):
        profile[12] = int(fp["width"])
        profile[13] = int(fp["height"])
    if fp.get("carrier"):
        profile[10] = fp["carrier"]
        profile[41] = fp["carrier"]
    if fp.get("unique_device_id"):
        profile[19] = fp["unique_device_id"]
    profile[9] = "Handheld"
    profile[24] = "Handheld"
    return profile


# ==============================================================================
#  6) SINGLETONS
# ==============================================================================
BRAKE = StormBrake(
    window=_env_float("SH_STORM_WINDOW", 30.0),
    threshold=_env_float("SH_STORM_THRESHOLD", 0.35),
    pause=_env_float("SH_STORM_PAUSE", 8.0),
)

PROXY_POOL = ProxyPool(brake=BRAKE)
DEVICE_POOL = DevicePool()


def init_proxies(extra_lines: Optional[List[str]] = None, start_watchdog: bool = True) -> int:
    n = PROXY_POOL.load(extra_lines=extra_lines)
    if start_watchdog and n:
        PROXY_POOL.start_watchdog()
    return n


def snapshot() -> Dict[str, Any]:
    return {
        "proxies": PROXY_POOL.snapshot(),
        "devices": DEVICE_POOL.snapshot(),
        "storm": BRAKE.snapshot(),
        "env": {
            "lane_min_gap": _env_float("SH_LANE_MIN_GAP", 0.25),
            "lane_max_gap": _env_float("SH_LANE_MAX_GAP", 12.0),
            "gen_parallel": _env_int("SH_GEN_PARALLEL", 16),
            "proxy_required": _env_str("SH_PROXY_REQUIRED", "0"),
        },
    }


def _cli() -> None:
    import argparse
    import json as _json

    ap = argparse.ArgumentParser(description="SH WEBLAB bypass engine tools")
    ap.add_argument("--check", action="store_true", help="health-check every proxy")
    ap.add_argument("--status", action="store_true", help="print pool snapshot")
    ap.add_argument("--proxies", default="", help="extra proxy lines, comma separated")
    args = ap.parse_args()

    extra = [x for x in args.proxies.split(",") if x.strip()] if args.proxies else None
    n = init_proxies(extra, start_watchdog=False)
    print(f"loaded {n} proxy lane(s)")

    if args.check:
        res = PROXY_POOL.check_all()
        print(_json.dumps(res, indent=2, ensure_ascii=False))
    if args.status:
        print(_json.dumps(snapshot(), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    _cli()
