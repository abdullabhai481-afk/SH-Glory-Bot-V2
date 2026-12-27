# V17 — changes over V14

V17 is the V14 code base (all V12 / V13 / V14 fixes intact) re-packed for
running on a phone with Termux. No feature was removed.

## What is new in V17

1. `termux_start.sh` — one-command launcher for Termux.
   - checks `python3`, installs `requirements.txt` with plain pip (no venv
     needed on Termux, some packages do not build inside a venv there)
   - creates `.env` from `.env.example` if missing
   - appends phone-friendly defaults only if the key is absent:
     `SH_API_PORT=8080`, `SH_API_HOST=0.0.0.0`,
     `SH_GEN_PARALLEL=4`, `SH_GEN_WORKERS=6`
   - starts `api_server.py` in the foreground (Ctrl+C to stop)

2. `VERSION` bumped to `3.4.0`, health / snapshot endpoints report it.

## Why phone defaults are lower

`SH_GEN_PARALLEL=4` and `SH_GEN_WORKERS=6` are deliberately conservative.
A phone has 4–8 GB RAM; the VPS values (16 / 24) will get the process killed
by the Android low-memory killer. Raise them in `.env` only if the phone has
8 GB+ and the process survives.

## Still applies from V14

- `SH_GEN_BUDGET` (default 95s) fails a generation early with a real reason
  instead of being hard-killed at `SH_GEN_TIMEOUT` 120s.
- `diag_gen.py` — 5-step doctor (env / proxy lane / DNS-TCP-TLS / handshake /
  `--full` real account). Run this first when generation fails.
- `GET /api/v1/admin/gen/diag` — same report over HTTP.
- `bypass_engine.py` — dead lanes are dropped instead of being waited on.

## Not tested

`termux_start.sh` was written and syntax-checked, but was NOT executed on a
real Android device from here. Run `bash termux_start.sh` once and watch the
output; if a pip package fails to build, send me the error line.
