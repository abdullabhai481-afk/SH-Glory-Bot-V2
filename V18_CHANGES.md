# V18 — why "bot generation failed" kept happening (429 on the direct IP)

## What the log actually said

```
[22:51:36] #1 first wave failed (attempt 1/3) — register: 429
           error_too_many_requests (cooldown 18s) (lane=http://?: gop=...)
```

`lane=http://?:` is the tell: that is the **direct lane** — no `proxies.txt`
entry, no `SH_PROXIES`. So every one of the 6 generator workers was leaving
through the **same single IP**, and Garena started answering that IP with
`429 {"code":1006,"error":"error_too_many_requests"}`.

Before V18 the 429 was handled per-worker: each worker backed off ~18s on its
own, retried, and got 429 again. An order burned all 3 waves in ~40 seconds and
ended with "Bot generation failed" — with no hint that the problem was the IP,
not the code.

## What V18 changes

1. **One IP-level breaker instead of per-worker backoff** (`bypass_engine.py`)
   - `ProxyPool.note_direct_429()` — a 429 on the direct lane freezes the
     **whole pool**: `direct_blocked_until` = now + backoff.
   - Backoff doubles per consecutive hit: 30s → 60s → 120s → 240s → 300s
     (`SH_DIRECT_COOLDOWN_BASE` / `SH_DIRECT_COOLDOWN_MAX`).
   - `ProxyPool.lease()` raises `IpCooldown` while blocked, so no worker fires
     another request into the wall (that only extends the block).
   - Any 200 on the direct lane resets the streak.

2. **`lane=direct` in logs** — the direct lane used to print as `http://?:`.
   `ProxyLane.label` now returns `direct`.

3. **Generation stops early on a direct 429** (`guest_generator.py`)
   - On the direct lane a 429 is IP-level, so the retry loop inside
     `register_account` returns right away (no more 3 x 18s of wasted budget).
   - Minimum spacing between direct registers: `SH_DIRECT_MIN_GAP` (default 6s).

4. **Waves wait out the block** (`sh_weblab.py`)
   - `_spawn_wave` / `_order_worker` / the fill loop call `_wait_ip_cooldown()`:
     instead of retrying 1.5s later, they wait the cooldown (cap
     `SH_WAVE_WAIT_MAX`, default 300s) and log
     `#1 IP rate-limited (429) — waiting 30s before the next wave`.

5. **Diagnostics** (`diag_gen.py`, `api_server.py`)
   - `diag_gen.py` now sends a **signed** `guest:register` probe (the old
     empty-body probe always answered 400, so it never showed the 429) and
     prints the direct breaker state.
   - `/api/v1/health` + `/api/v1/admin/bypass` expose `direct_cooldown`,
     `direct_limited`, `direct_consec`.
   - `VERSION = 3.5.0`.

6. **New `.env` knobs**: `SH_DIRECT_COOLDOWN_BASE`, `SH_DIRECT_COOLDOWN_MAX`,
   `SH_DIRECT_MIN_GAP`, `SH_WAVE_WAIT_MAX`.

## Measured on the test box (no proxies)

- 1 request every ~0.4s: 5 x 200 OK, then `429 code 1006`.
- After the 429: every 45s for 3 minutes still 429 → the block outlives the
  3 waves an order used to burn. That is why the old retry loop could never
  recover on its own.

**Conclusion: 429 is an IP reputation limit, not a bug in the generator.**
Adding a proxy lane changes the result immediately; no code change can make a
blocked IP register accounts.

## How to actually get bots on a blocked IP

- Put working 4G/residential lanes in `proxies.txt` (one per line,
  optional `BD|socks5://user:pass@host:port` prefix) and restart, or
  `POST /api/v1/admin/bypass/reload`.
- `SH_PROXY_REQUIRED=1` once you have lanes, so a dead lane never silently
  falls back to the blocked direct IP.
- Without proxies: lower `SH_GEN_PARALLEL` / `SH_GEN_WORKERS`, keep
  `SH_DIRECT_MIN_GAP` at 6s or higher, and change network (phone data ↔ Wi-Fi)
  to get a fresh exit IP.
- `python3 diag_gen.py` → STAGE 4 line `signed guest:register` shows whether
  the current exit IP is allowed right now.

## Tests

- `python3 selftest_v18.py` → 13/13 PASS (breaker, backoff, cap, reset,
  snapshot, proxy lanes unaffected)
- `python3 selftest_v14.py` → 19/19 PASS
- `python3 diag_gen.py --full` on the box: STAGE 4 `signed guest:register`
  reported the real 429 instead of a green check.
