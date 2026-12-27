# V13 — Bypass Engine (proxy lanes · device fingerprints · storm brake)

This version adds a new module `bypass_engine.py` and wires it into the guest
generator, the scheduler and the API. Everything is backwards compatible: with
no proxies configured, behaviour is the same as V12.

---

## 1) What was weak in V12

| Problem | Effect |
|---|---|
| No proxy support at all — every request left from the VPS IP | one IP generating hundreds of accounts = 429 wall |
| One global `AdaptiveGate` (`REG_GATE`) shared by every worker | only ONE pace for the whole server; adding workers did not add speed |
| `DEVICES` had **one** entry: `samsung SM-E135F` + `Mali-G52` | thousands of accounts with an identical device fingerprint |
| `_REAL_CLIENT_PROFILE` was copied as-is; the `device_profile` argument was accepted but **never applied** | MajorLogin always sent the same model/OS/GPU/resolution |
| `generate_batch()` was hard-capped at `max_workers=4` | a 100-account order took forever even when it could go parallel |
| `client_ip` was just `random.choice(REGIONAL_IPS[...])` — guessed, not real | payload IP did not match the real exit IP |
| `grant_token` / `MajorRegister` / `MajorLogin` only slept fixed seconds on 429 | ignored `Retry-After`, no jitter, no lane cooldown |

---

## 2) What V13 adds

### `bypass_engine.py`

**ProxyPool** (one lane per exit IP)
- Reads proxies from `SH_PROXIES` (comma separated) and/or `proxies.txt`.
- Line formats: `BD|socks5://user:pass@host:port`, `socks5://u:p@h:p #SG`,
  `http://host:port`, `host:port`. Optional region tag → only used for that
  region (untagged lanes are usable anywhere).
- **Sticky per account**: `create_one()` leases ONE lane for the whole flow
  (guest:register → token:grant → MajorRegister → MajorLogin → GetLoginData).
  Every HTTP call of that flow (including the short-lived `httpx` clients) goes
  through the same proxy.
- **Least-busy selection**: picks a ready lane with the smallest in-flight
  count, then lowest latency.
- **Feedback**: 429 → lane cooldown (`Retry-After` honoured); consecutive hard
  failures → progressive bench (`SH_PROXY_MAX_FAILS`); success → lane recovers.
- **Health checker** (`SH_PROXY_HEALTH=1`, every `SH_PROXY_CHECK_EVERY` s):
  probes each proxy via an ip-echo endpoint, stores its real **exit IP** and
  latency, and marks dead ones.
- `SH_PROXY_REQUIRED=1` → never fall back to the direct IP.
- If no proxy is configured, a single `direct` lane is used and the old shared
  `REG_GATE` pace applies exactly as before.

**LaneGate + StormBrake**
- One adaptive gate **per proxy lane** (min gap `SH_LANE_MIN_GAP`, default
  0.25s; backoff grows on 429, shrinks on success, small jitter so threads
  don't line up). 20 proxies = 20 independent paces.
- `StormBrake` watches the 429 ratio over a 30s window and pauses **all** lanes
  briefly when Garena starts hitting back (prevents a synchronised 429 storm).

**DevicePool**
- 33 realistic Android devices (Samsung / Xiaomi / Redmi / vivo / OPPO /
  realme / OnePlus / motorola / TECNO / Infinix / itel / HUAWEI / Nokia) with
  matching Android version, build number, GPU renderer, OpenGL string, CPU ABI,
  RAM, DPI, resolution and a **region-matched carrier**.
- Never repeats the same (model, android, gpu) combo within the last
  `SH_FP_UNIQUE_KEEP` (default 5000) accounts.
- Each account gets a fresh `Google|<uuid>` device id.
- `apply_device_to_profile()` now actually writes the fingerprint into the
  MajorLogin protobuf: fields `8` (OS), `25` (model), `17` (GPU), `18` (GL),
  `15` (CPU), `16` (RAM), `14` (DPI), `12/13` (resolution), `10/41` (carrier),
  `19` (device id).

**Real exit IP in the payload**
- If the leased lane has a known `exit_ip` (from the health check), that is
  written as `client_ip` (field 20) so the IP inside the payload matches the IP
  Garena actually sees. Unknown proxy → falls back to the regional pool guess.

### Wiring
- `guest_generator.py`
  - `GarenaClient(session, lane=...)`; proxy is pushed into the `requests`
    session **and** into every temporary `httpx.Client` (MajorLogin /
    ChooseRegion / ChooseNewbieChoice / GetLoginData).
  - `register_account` / `grant_token` use the lane's gate, report ok/429/fail
    back to the pool (with `Retry-After`).
  - `create_one()` leases + releases a lane, stores `device_profile` in
    `devices.json`, passes `device_profile` to the payload builder (now used).
  - `generate_batch()` parallelism is now `SH_GEN_PARALLEL` (default 16,
    clamp 1–64) instead of the hard-coded 4, and calls `init_proxies()`.
- `api_server.py`
  - `GET  /api/v1/admin/bypass` — lanes, gates, storm brake, device pool.
  - `POST /api/v1/admin/bypass/reload` — re-read `proxies.txt` / `SH_PROXIES`;
    body `{"proxies": "BD|socks5://... , IND|socks5://..."}` to add lines live.
  - `POST /api/v1/admin/bypass/check` — health-check all lanes right now.
  - Startup: loads proxies, starts the health watchdog.
  - `VERSION` → `3.2.0`.

---

## 3) Environment variables (all optional)

```
# proxies
SH_PROXIES=                # BD=socks5://u:p@h:p,IND=socks5://u:p@h:p
SH_PROXY_FILE=proxies.txt
SH_PROXY_REQUIRED=0        # 1 = never use the direct IP
SH_PROXY_HEALTH=1          # background health check
SH_PROXY_CHECK_EVERY=120   # seconds
SH_PROXY_MAX_FAILS=3       # bench a lane after N hard failures

# pacing
SH_LANE_MIN_GAP=0.25       # fastest spacing per proxy lane
SH_LANE_MAX_GAP=12         # slowest after backoff
SH_STORM_WINDOW=30
SH_STORM_THRESHOLD=0.35    # 429 ratio that trips the brake
SH_STORM_PAUSE=8           # brake pause seconds

# generation
SH_GEN_PARALLEL=16         # generate_batch workers (was hard-capped 4)
SH_FP_UNIQUE_KEEP=5000     # fingerprint anti-repeat window
SH_DEVICE_POOL=            # optional model filter, e.g. "samsung,Xiaomi"
```

---

## 4) Files

New: `bypass_engine.py`, `selftest_v13.py`, `proxies.txt.example`,
`.env.example`, `V13_CHANGES.md`

Changed: `guest_generator.py`, `api_server.py`, `README.md`

---

## 5) How to use

1. Copy `proxies.txt.example` → `proxies.txt` and put your lanes in it
   (mobile 4G SOCKS5 works best; datacenter/free-VPN IPs get flagged).
2. Start the app as usual. Logs show `bypass engine: N proxy lane(s) loaded`.
3. Check status:

```bash
curl -H "X-API-Key: $ADMIN_KEY" http://YOUR_VPS:8080/api/v1/admin/bypass
curl -X POST -H "X-API-Key: $ADMIN_KEY" http://YOUR_VPS:8080/api/v1/admin/bypass/check
```

4. Without a VPS:

```bash
python3 bypass_engine.py --status
python3 bypass_engine.py --check
python3 selftest_v13.py
```

---

## 6) What to expect / limits

- More lanes + mobile IPs = fewer 429s. Without proxies, V13 still behaves like
  V12 (same global gate) — it cannot make one IP faster than Garena allows.
- Keep `SH_LANE_MIN_GAP` ≥ 0.35–0.5 per lane in practice; below that you will
  see the storm brake trip often.
- Format guard: `bypass_engine.py` is pure Python and needs `requests` (already
  in `requirements.txt`). No new dependencies.
