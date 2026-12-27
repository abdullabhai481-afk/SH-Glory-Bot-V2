# SH WEBLAB API — ডকুমেন্টেশন (v2)

**নতুন v2-তে যা যা আছে**

| ফিচার | কী করে |
|---|---|
| **Multi-user (username)** | `username` / API key দিয়ে ইউজার আলাদা। প্রত্যেকে **শুধু নিজের** অর্ডার, বট, স্ট্যাটস, লগ দেখে — অন্য কারো ডেটা দেখতে পায় না |
| **Guild reuse** | যে গিল্ডে আগেই বট আছে, নতুন অর্ডারে **নতুন বট বানায় না** — সেই বটগুলোই আবার অনলাইনে এসে খেলে গ্লোরি দেয় |
| **Guild check** | অর্ডার নেওয়ার আগেই API দেখে নেয় গিল্ড আইডিটা আসলেই আছে কি না |
| **Real-time** | `SSE` (`/api/v1/stream`) আর `WebSocket` (`/api/v1/ws`) — সব পরিবর্তন **সাথে সাথে** পুশ হয় |
| **Glory fix** | "Playing দেখাচ্ছে কিন্তু গ্লোরি নেই" সমস্যা ঠিক — ম্যাচ টাইমআউট হলেও ম্যাচ গোনা হয়, স্লট ছাড়ে |
| **Team-stuck replace** | কোনো বট বারবার টিম বানাতে আটকে গেলে সে **গিল্ড ছেড়ে বেরিয়ে যায়**, আর নতুন একটা বট ঢুকে যায় |

---

## ১. এক নজরে

| বিষয় | মান |
|---|---|
| Base URL | `http://<VPS_IP>:8080` |
| Format | JSON |
| Auth | `X-API-Key: <key>` / `Authorization: Bearer <key>` / `X-Username: <name>` / `?username=<name>` |
| Admin key | `SH_API_KEY` (env) বা `api_key.txt` — সব ইউজারের ডেটা দেখতে/ম্যানেজ করতে পারে |
| Max bots / order | 55 |
| Max order slots | 400 |
| Order status | `queued` → `starting` → `running` → `stopped` / `error` |

### এন্ডপয়েন্ট লিস্ট

| Method | Path | কাজ |
|---|---|---|
| `POST` | `/api/v1/users/register` | নতুন ইউজার + api_key |
| `POST` | `/api/v1/users/login` | username+password → api_key |
| `GET` | `/api/v1/me` | নিজের ইউজার ইনফো + স্ট্যাটস |
| `POST` | `/api/v1/me/key` | api_key রোটেট |
| `GET` | `/api/v1/snapshot` | নিজের পুরো স্টেট এক কলে (orders + stats) |
| `GET` | `/api/v1/health` | সার্ভার জীবিত কি না |
| `GET` | `/api/v1/regions` | region + mode লিস্ট |
| `POST` | `/api/v1/orders` | **নতুন অর্ডার** (গিল্ড আগে থাকলে অটো reuse) |
| `GET` | `/api/v1/orders` | নিজের অর্ডার লিস্ট |
| `GET` | `/api/v1/orders/{id}` | নিজের একটা অর্ডারের ডিটেইল + বট স্ট্যাটাস |
| `GET` | `/api/v1/orders/{id}/wait?timeout=25` | অর্ডার বদলালেই সাথে সাথে রেসপন্স (long-poll) |
| `POST` | `/api/v1/orders/{id}/stop` | অর্ডার বন্ধ |
| `GET` | `/api/v1/guild/{guild_id}?region=BD` | গিল্ড আছে কি না + গিল্ড ইনফো + গিল্ডে বট আছে কি না |
| `POST` | `/api/v1/guild/check` | উপরেরটাই POST দিয়ে |
| `GET` | `/api/v1/stats` | নিজের স্ট্যাটস |
| `GET` | `/api/v1/logs?limit=50` | নিজের অর্ডারের লগ |
| `GET` | `/api/v1/stream` | **SSE রিয়েল-টাইম স্ট্রিম** |
| `GET` | `/api/v1/ws` | **WebSocket রিয়েল-টাইম** |
| `GET` | `/api/v1/admin/users` | (admin) সব ইউজার |
| `POST` | `/api/v1/admin/users/{username}` | (admin) active on/off বা key rotate |

---

## ২. ইউজার (username) সিস্টেম

### ইউজার রেজিস্টার

```bash
curl -X POST http://<IP>:8080/api/v1/users/register \
  -H 'Content-Type: application/json' \
  -d '{"username":"rahim","password":"1234"}'
```

রেসপন্স:

```json
{"ok":true,"username":"rahim","api_key":"shw_xxxxxxxxxxxxxxxx"}
```

এই `api_key` সেভ করে রাখো। এরপর প্রতিটা কলে:

```bash
-H "X-API-Key: shw_xxxxxxxxxxxxxxxx"
```

### শুধু username দিয়েও চলে (open mode)

```bash
-H "X-Username: rahim"
```

নতুন username হলে সিস্টেম নিজেই একটা ইউজার বানিয়ে নেয় (ডিফল্ট: চালু)।
সব কলে key বাধ্যতামূলক করতে চাইলে `.env`-এ:

```bash
SH_API_REQUIRE_KEY=1
SH_API_OPEN_REGISTER=0
```

### আইসোলেশন (কে কী দেখবে)

- `GET /orders`, `GET /orders/{id}`, `POST /orders/{id}/stop`, `GET /stats`, `GET /logs`, `GET /snapshot`
  → **শুধু নিজের ইউজারের ডেটা**। অন্যের অর্ডার আইডি দিলে `404 not_found`।
- `GET /guild/{id}` → গিল্ড ইনফো সবার জন্য (গিল্ডের বট আছে কি না শুধু সংখ্যা, কার বট সেটা না)।
- Admin key দিয়ে সব দেখা যায়।

---

## ৩. অর্ডার দেওয়া (গিল্ড-ফার্স্ট)

```bash
curl -X POST http://<IP>:8080/api/v1/orders \
  -H "X-API-Key: <key>" \
  -H 'Content-Type: application/json' \
  -d '{"region":"BD","guild_id":"1234567","mode":"SQUAD","bots":4}'
```

Body:

| Field | মানে |
|---|---|
| `region` | `BD`, `IND`, `ID`, `ME`, `PK`, `VN`, `TH`, `BR`, `NA`, `SG`, `LK`, `TW`, `US`, `SAC`, `EUROPE`, `CIS`, `RU` |
| `guild_id` | শুধু ডিজিট |
| `mode` | `SQUAD` (4) / `SOLO` (1) / `DUO` (2) — অথবা `1/2/3/4` |
| `bots` | কতগুলো বট (1–55), না দিলে auto-fill |
| `auto_fill` | true হলে গিল্ড ফুল না হওয়া পর্যন্ত বট ঢুকবে |
| `skip_guild_check` | `true` দিলে গিল্ড এক্সিস্ট চেক স্কিপ |

### কী হয় (৩টা কেস)

1. **গিল্ডে আগেই অর্ডার চলছে** → নতুন বট বানায় না, সেই একই বট পুল ব্যবহার করে।
   রেসপন্সে `"reused": true, "shared_from": <পুরনো অর্ডার id>`।
2. **গিল্ডে আগের সেভ করা বট আছে (অর্ডার বন্ধ ছিল)** → সেই বটগুলোই আবার অনলাইনে এসে খেলে।
   রেসপন্সে `"revived": true`।
3. **গিল্ডে কোনো বট নেই** → নতুন গেস্ট বট বানিয়ে গিল্ডে ঢোকায়।

গিল্ড না থাকলে (এবং `skip_guild_check` না দিলে):

```json
{"ok":false,"error":"guild_not_found","message":"Guild 1234567 was not found in region BD"}
```
HTTP `404`।

রেসপন্স (সফল):

```json
{
  "ok": true,
  "message": "Order #12 attached — guild 1234567 already has bots, reusing them",
  "reused": true,
  "revived": false,
  "order": {
    "id": 12, "owner": "rahim", "region": "BD", "guild_id": "1234567",
    "mode": "SQUAD", "bots": 4, "status": "running",
    "reused": true, "revived": false, "shared_from": 5,
    "guild": {"members": 21, "capacity": 55, "free_slots": 34, "glory_gained": 120}
  }
}
```

---

## ৪. রিয়েল-টাইম ডেটা (instant)

### ৪.১ SSE — সবচেয়ে সহজ

```bash
curl -N http://<IP>:8080/api/v1/stream -H "X-API-Key: <key>"
```

আউটপুট (প্রতি ইভেন্টের সাথে সাথে):

```
event: hello
data: {"type":"hello","username":"rahim","ts":1798...}

event: snapshot
data: {"ok":true,"username":"rahim","stats":{...},"orders":[...]}

data: {"type":"order.created","order_id":13,"guild_id":"1234567",...}
data: {"type":"bots.added","guild_id":"1234567","added":4,"total_bots":4}
data: {"type":"guild.updated","guild_id":"1234567","guild":{"gained":130,...}}
data: {"type":"match.completed","uid":"...","glory":1,"total_glory":87}
data: {"type":"order.stopped","order_id":13,...}
```

JS (ব্রাউজার):

```js
const es = new EventSource("http://<IP>:8080/api/v1/stream?username=rahim");
es.onmessage = (e) => console.log(JSON.parse(e.data));
```

### ৪.২ WebSocket

```js
const ws = new WebSocket("ws://<IP>:8080/api/v1/ws?username=rahim");
ws.onmessage = (e) => console.log(JSON.parse(e.data));
ws.send("snapshot");   // পুরো স্টেট আবার চাইলে
```

### ৪.৩ Long-poll (WS/SSE না পারলে)

```bash
GET /api/v1/orders/12/wait?timeout=25
```
অর্ডার বদলালেই সাথে সাথে রেসপন্স ফিরে আসে (গড়ে ~instant)।

### ইভেন্ট টাইপ

| type | কখন |
|---|---|
| `hello` / `snapshot` | কানেক্ট হওয়ার সাথে সাথে |
| `order.created` | নতুন অর্ডার |
| `order.updated` | অর্ডারের স্ট্যাটাস/বট সংখ্যা বদলাল |
| `order.stopped` | অর্ডার বন্ধ |
| `bots.added` | নতুন বট গিল্ডে ঢুকল |
| `bot.removed` | বট বের হয়ে গেল |
| `bot.replaced` | আটকে যাওয়া বটের জায়গায় নতুন বট |
| `guild.updated` | গিল্ড ইনফো/গ্লোরি আপডেট (প্রতি ~২০ সেকেন্ডে) |
| `match.completed` | ম্যাচ শেষ, গ্লোরি যোগ |
| `glory` | গ্লোরি কাউন্টার বাড়ল |
| `stats` | সার্বিক স্ট্যাটস আপডেট |

---

## ৫. গিল্ড চেক

```bash
curl "http://<IP>:8080/api/v1/guild/1234567?region=BD" -H "X-API-Key: <key>"
```

```json
{
  "ok": true, "guild_id": "1234567", "region": "BD", "exists": true,
  "guild": {"guild_id":"1234567","name":"My Guild","level":5,"members":21,"capacity":55,
            "free_slots":34,"total_glory":12000,"weekly_glory":300},
  "bots": {"has_bots": true, "saved_bots": 8, "live_bots": 8, "active_orders": 1}
}
```

`bots.has_bots=true` মানে ওই গিল্ডে আগেই বট আছে — নতুন অর্ডারে সেগুলোই reuse হবে।

---

## ৬. স্ট্যাটস ও লগ (নিজের)

```bash
curl http://<IP>:8080/api/v1/stats -H "X-API-Key: <key>"
```

```json
{"ok":true,"stats":{
  "username":"rahim","orders_total":3,"active_orders":1,
  "bots":4,"online":4,"playing":2,"matches":18,
  "glory_gained":120,"guild_total_glory":12000,
  "guilds":{"1234567":{"members":21,"capacity":55,"glory_gained":120,"total_glory":12000}},
  "order_slots":{"used":1,"total":400}
}}
```

---

## ৭. VPS সেটআপ

```bash
cd /opt/sh-weblab
sudo bash deploy/install.sh 8080
```

`.env` (ঐচ্ছিক):

```bash
SH_API_HOST=0.0.0.0
SH_API_PORT=8080
SH_API_KEY=your-long-random-admin-key
SH_API_REQUIRE_KEY=0        # 1 = সব কলে key লাগবে
SH_API_OPEN_REGISTER=1      # 0 = /users/register বন্ধ

# match / glory tuning
SH_MATCH_MAX_PLAY=900       # কত সেকেন্ড খেলে ম্যাচ শেষ ধরে গ্লোরি গোনা হবে
SH_MATCH_JOB_TIMEOUT=2700   # একটা ম্যাচ জবের সর্বোচ্চ সময়
SH_MATCH_SEARCH_TIMEOUT=210
SH_SEARCH_SOFT_REQUEUES=2
SH_TEAM_FAIL_LIMIT=4        # কতবার টিম বানাতে ব্যর্থ হলে বট গিল্ড ছেড়ে রিপ্লেস হবে
```

---

## ৮. Python ক্লায়েন্ট উদাহরণ

```python
import requests

BASE = "http://<IP>:8080"
H = {"X-API-Key": "<key>"}

# 1) অর্ডার
r = requests.post(f"{BASE}/api/v1/orders", headers=H, json={
    "region": "BD", "guild_id": "1234567", "mode": "SQUAD", "bots": 4
})
print(r.json()["message"])

# 2) রিয়েল-টাইম (SSE)
with requests.get(f"{BASE}/api/v1/stream", headers=H, stream=True) as s:
    for line in s.iter_lines(decode_unicode=True):
        if line and line.startswith("data:"):
            print(line[5:].strip())
```

আরও উদাহরণ: `examples/api_client.py`।

---

## ৯. এরর কোড

| HTTP | error | মানে |
|---|---|---|
| 400 | `invalid_region` / `invalid_guild_id` / `invalid_mode` / `invalid_bots` | ইনপুট ভুল |
| 401 | `unauthorized` | key/username নেই বা ভুল |
| 403 | `forbidden` / `register_disabled` | admin দরকার / রেজিস্ট্রেশন বন্ধ |
| 404 | `not_found` | অর্ডার নেই **অথবা তোমার নয়** |
| 404 | `guild_not_found` | গিল্ড আইডি ওই রিজিয়নে নেই |
| 409 | `username_taken` | ইউজারনেম আগেই আছে |
| 503 | `slots_full` | অর্ডার স্লট ভর্তি (ডিফল্ট ৫০০০, `SH_MAX_ORDER_SLOTS`) |

---

# V10 / API v3 — ইউজার + অ্যাডমিন রোল · গিল্ড ডিটেইল · নিখুঁত হিসাব

## ১০. রোল (user / admin)

প্রতিটা ইউজারের একটা `role` থাকে: `user` (ডিফল্ট) বা `admin`।

- **মাস্টার admin key** (`SH_API_KEY` বা `api_key.txt`) → সবসময় admin (`"role":"admin"`), সব ইউজারের ডেটা দেখতে পারে
- **`role: admin` দেওয়া সাধারণ ইউজার** (তার নিজের `X-API-Key` দিয়ে) → admin API সব ব্যবহার করতে পারবে
- **পাসওয়ার্ড দেওয়া admin অ্যাকাউন্ট** শুধু username দিয়ে (key ছাড়া) ঢোকা যায় না — key বাধ্যতামূলক
- লগইন/রেজিস্টার রেসপন্সে `role` ও `admin` আসে — আপনার অ্যাপে ওটাই দেখে প্যানেল আলাদা করবেন:

```json
{"ok": true, "username": "rahim", "role": "user", "admin": false, "api_key": "shw_..."}
```

## ১১. নতুন এন্ডপয়েন্ট (ইউজার)

### `GET /api/v1/guilds`

নিজের সব গিল্ড (admin হলে সবার), প্রতি গিল্ডের লাইভ হিসাব সহ।

Query: `active=1` (শুধু চলমান), `refresh=1` (প্রথম ২০টা গিল্ডের লাইভ ইনফো রিফ্রেশ), `limit`, `offset`

```json
{
  "ok": true, "count": 1, "total": 1, "offset": 0, "limit": 200,
  "guilds": [{
    "guild_id": "1234567", "name": "My Guild", "region": "BD",
    "level": 5, "members": 21, "capacity": 55, "free_slots": 34,
    "total_glory": 12000, "weekly_glory": 300, "glory_gained": 120,
    "matches": 87, "sync_ok": true, "updated_at": 1798271391,
    "owners": ["rahim"], "bots": 4, "live_bots": 4,
    "orders_total": 2, "active_orders": 1, "last_order_id": 14
  }]
}
```

### `GET /api/v1/guilds/{guild_id}`

একটা গিল্ডের সবকিছু — লাইভ গিল্ড ইনফো + বট লিস্ট + অর্ডার + হিসাব।

```json
{
  "ok": true, "guild_id": "1234567", "region": "BD", "exists": true, "owned": true,
  "guild": {"guild_id":"1234567","name":"My Guild","level":5,"members":21,"capacity":55,
            "total_glory":12000,"weekly_glory":300,"glory_gained":120,"matches":87},
  "live": {"guild_id":"1234567","name":"My Guild","members":21,"capacity":55,"total_glory":12000},
  "bots": [{"uid":"...","account_id":"...","nickname":"SH-GLORY-1","group_id":"1234567",
            "guild_id":"1234567","region":"BD","status":"IN_MATCH","online":true,
            "playing":true,"matches":12,"active_matches":1,"level":2}],
  "orders": [{"id": 14, "status": "running", "bots": 4, "target_bots": 4,
              "matches": 87, "reused": false, "revived": false}],
  "accounting": {"bots": 4, "bot_rows_live": 4, "matches": 87, "glory_gained": 120,
                 "total_glory": 12000, "weekly_glory": 300,
                 "active_orders": 1, "orders_total": 2}
}
```

### `GET /api/v1/accounting`

প্রতিটা ইউজারের নিখুঁত হিসাব — bots, matches, glory সব গিল্ডের সাথে মিলিয়ে (শেয়ার্ড অর্ডারে দুইবার গোনা হয় না)।

```json
{
  "ok": true, "username": "rahim", "role": "user", "admin": false,
  "totals": {"orders_total": 3, "active_orders": 1, "guilds_total": 3, "guilds_active": 1,
             "bots": 12, "online": 12, "playing": 4, "matches": 210,
             "glory_gained": 350, "guild_total_glory": 40000},
  "guilds_total": 3,
  "guilds": [{"guild_id":"1234567","name":"My Guild","region":"BD","owners":["rahim"],
              "active_orders":1,"orders_total":2,"bots":4,"live_bots":4,
              "members":21,"capacity":55,"matches":87,"glory_gained":120,
              "total_glory":12000,"weekly_glory":300,"updated_at":1798271391}]
}
```

### `/api/v1/snapshot` (আপডেট)

এখন `role`, `guilds` (প্রথম ২০০টা), অর্ডারের `matches / last_match_at / restarts` সহ আসে।

## ১২. নতুন এন্ডপয়েন্ট (অ্যাডমিন)

সব কলে admin key বা `role: admin` ইউজারের key লাগবে, না হলে `403 forbidden`।

| Method | Path | Body / Query | কাজ |
|---|---|---|---|
| `GET` | `/api/v1/admin/overview` | — | পুরো সার্ভার: users, orders, guilds, bots, online, playing, matches, glory, slots, scheduler |
| `GET` | `/api/v1/admin/users` | — | সব ইউজার (username, role, active, api_key, last_seen) |
| `POST` | `/api/v1/admin/users` | `{username, password, role}` | নতুন ইউজার (role = `user`/`admin`) |
| `GET` | `/api/v1/admin/users/{username}` | — | ওই ইউজারের সব: stats + guilds + orders + logs + api_key |
| `POST` | `/api/v1/admin/users/{username}` | `{active}` / `{role}` / `{password}` / `{rotate_key:true}` | যেকোনোটা বা একসাথে কয়েকটা |
| `DELETE` | `/api/v1/admin/users/{username}` | — | ইউজার মুছে ফেলা |
| `GET` | `/api/v1/admin/orders` | `?owner=&status=active|all|running|stopped|error&limit=` | সবার অর্ডার |
| `GET` | `/api/v1/admin/guilds` | `?owner=&active=1&limit=` | সবার গিল্ড + owner |

উদাহরণ:

```bash
# নতুন admin ইউজার
curl -X POST http://<IP>:8080/api/v1/admin/users \
  -H "X-API-Key: <admin-key>" -H 'Content-Type: application/json' \
  -d '{"username":"boss","password":"strongpass","role":"admin"}'

# একজনকে admin বানানো / বন্ধ করা
curl -X POST http://<IP>:8080/api/v1/admin/users/rahim \
  -H "X-API-Key: <admin-key>" -H 'Content-Type: application/json' \
  -d '{"role":"admin"}'

# ওই ইউজারের সব ডেটা
curl http://<IP>:8080/api/v1/admin/users/rahim -H "X-API-Key: <admin-key>"
```

## ১৩. টোকেন/সিকিউরিটি নোট

- `SH_API_USERNAME_AUTH=0` দিলে শুধু username দিয়ে ঢোকা পুরোপুরি বন্ধ (আগে থেকে key লাগবে)
- পাসওয়ার্ড দেওয়া admin অ্যাকাউন্টে username-only ঢোকা সবসময় বন্ধ
- `GET /api/v1/guild/{id}` আগের মতোই যে কেউ গিল্ড আছে কি না দেখতে পারে (কার বট আছে শুধু সংখ্যা) — কার বট সেটা `/api/v1/guilds/{id}`-এ শুধু মালিক/admin দেখে


# V11 — Bot Stock সিস্টেম (প্রি-জেনারেটেড বট + আলাদা হিসাব)

সিস্টেম এখন অর্ডার আসার আগেই রেট-লিমিটের ফাঁকে ফাঁকে বট বানিয়ে স্টকে রাখে।
অর্ডার এলে স্টক থেকে সাথে সাথে বট নিয়ে নেয় (অপেক্ষা কম)।

দিনে টার্গেট: **150-200 বট** (`SH_STOCK_DAILY_TARGET`, ডিফল্ট 180, মিনিমাম 150)।
দিনের বাকি সময় অনুযায়ী গতি নিজে থেকেই ঠিক হয় — পিছিয়ে থাকলে দ্রুত ক্যাচ-আপ করে।

## তিনটা আলাদা বাকেট (আলাদা হিসাব + নাম সহ)

| বাকেট | মানে | কোথায় |
|---|---|---|
| `available` | স্টকে রেডি বট (অর্ডারের জন্য অপেক্ষা) | `available.count` + `available.names` |
| `joined` | এখন যেসব গিল্ডে জয়েন করা আছে | `joined.count` + `joined.names` |
| `failed` | জেনারেশন/লগইন/জয়েন ফেইল করা বট (retry + dead আলাদা) | `failed.count`, `failed.retrying`, `failed.dead`, `failed.names` |

ফেইল করা বট ব্যাকঅফ দিয়ে আবার ট্রাই হয়; ট্রাই সফল হলে সেটা **আবার স্টকে (`available`)** ফিরে আসে
(`totals.recovered`-এ হিসাব থাকে)।

## এন্ডপয়েন্ট

### GET /api/v1/stock

লগইন করা যেকোনো ইউজার। `?limit=300` (সর্বোচ্চ 2000)।

```json
{
  "ok": true,
  "stock": {
    "available": {"count": 120, "names": ["SH-AB12", "..."]},
    "joined": {"count": 340, "names": ["SH-CD34", "..."]},
    "failed": {"count": 9, "retrying": 6, "dead": 3,
               "names": ["..."], "retry_names": ["..."], "dead_names": ["..."]},
    "daily": {"date": "2026-12-26", "generated_today": 152, "target": 180,
              "minimum": 150, "remaining": 28, "on_pace": true},
    "totals": {"generated": 1200, "generated_stock": 900, "generated_order": 300,
               "taken": 780, "failed": 44, "recovered": 31, "dead": 13}
  }
}
```

### GET /api/v1/admin/stock (admin)

পুরো snapshot — প্রতিটা বাকেটের আইটেম (uid, region, guild_id, attempts, reason) সহ।
`?limit=500` (max 5000)।

আরও: `GET /api/v1/stats` আর `GET /api/v1/snapshot` — দুটোতেই `stock` (quick counts) আছে।

## ওয়েব ড্যাশবোর্ড

`GET /api/stock` (local web panel) + হোম পেজে **Bot Stock** কার্ড:
Available / Joined / Failed কাউন্ট, আজকের হিসাব (today/target), আর স্টকে থাকা বটের নাম।


# V12 — স্কোয়াড পেয়ারিং (অ্যাডমিন API) + দ্রুত স্টক

## ১) কে কার সাথে খেলবে — পেয়ারিং

অ্যাডমিন ঠিক করে দেয় কোন বট কোন বটের সাথে এক টিমে খেলবে। সেভ হয় `pairing.json`-এ।
**সবগুলো এন্ডপয়েন্টে অ্যাডমিন রোল লাগবে** (না হলে `403 {"error":"forbidden"}`)।

| মেথড | পাথ | কাজ |
|---|---|---|
| GET | `/api/v1/admin/pairing` | সব পেয়ারিং |
| GET | `/api/v1/admin/pairing?guild_id=123` | ওই গিল্ডের পেয়ারিং + বট |
| POST | `/api/v1/admin/pairing` | সেট + প্রয়োগ |
| GET | `/api/v1/admin/pairing/{guild_id}` | পেয়ারিং + বট (uid / name / group_id) |
| POST | `/api/v1/admin/pairing/{guild_id}/apply` | সেভ করা পেয়ারিং আবার প্রয়োগ |
| DELETE | `/api/v1/admin/pairing/{guild_id}` | মুছে ফেলা |

### POST /api/v1/admin/pairing

```json
{
  "guild_id": "1234567890",
  "region": "BD",
  "team_size": 4,
  "teams": [
    {"name": "A", "bots": ["Rakib7K2Q", "Rakib9Z1M"]},
    {"name": "B", "bots": ["SH-GLORY-12", "SH-GLORY-13"]}
  ],
  "apply": true,
  "restart": true
}
```

- `teams` নানান শেপে নেয়: `["uid1","uid2"]`, `[["u1","u2"],["u3","u4"]]`,
  `{"A":[...],"B":[...]}`, `[{"name":"A","bots":[...]}]`।
- বট চেনাতে `uid` / `account_id` / `nickname` যেকোনোটা; নামের শুরুও (`Rakib`) চলবে (একটাই মিললে)।
- পেয়ারিংয়ে না থাকা বট বাদ পড়ে না — আগে খালি স্লট ভরে, তারপর নিজের টিম পায়।
- `apply` (ডিফল্ট true) হলে টিম ফাইল নতুন করে লেখা হয় + বট নতুন গ্রুপে রিস্টার্ট হয়।
- উত্তর: `{"ok":true, "guild_id":"...", "groups":[{"group_id","name","count","bots":[...]}],
  "bots_total":4, "bots_used":4, "unmatched":[], "restarted":4, "pairing":{...}}`

### POST /api/v1/admin/pairing/{guild_id}/apply

সেভ করা পেয়ারিং আবার বসায়। বডি: `{"restart": true}` (ডিফল্ট true)।

### DELETE /api/v1/admin/pairing/{guild_id}

ওই গিল্ডের পেয়ারিং মুছে দেয় → `{"ok":true,"guild_id":"...","deleted":true}`

## ২) অর্ডারের সাথে পেয়ারিং + নাম প্রিফিক্স

`POST /api/v1/orders` বডিতে এখন তিনটা নতুন অপশনাল ফিল্ড:

| ফিল্ড | মানে |
|---|---|
| `name_prefix` | বটের নামের শুরু (যেমন `Rakib` → `Rakib7K2Q`), সর্বোচ্চ ১০ অক্ষর |
| `teams` | ওই গিল্ডের পেয়ারিং — অর্ডারের সাথে সাথেই সেভ হয়ে যায় |
| `auto_pair` | ডিফল্ট true — পেয়ারিং থাকলে বট ঢুকলেই অটো বসে যায় |

বটগুলো পুরো ঢুকে গেলে পেয়ারিং **নিজে থেকেই** প্রয়োগ হয় (আলাদা করে `/apply` লাগে না),
তারপর ম্যাচ সার্চ সাথে সাথে শুরু। `auto_pair: false` দিলে বন্ধ।

## ৩) স্টক অ্যাকশন (অ্যাডমিন)

| মেথড | পাথ | কাজ |
|---|---|---|
| POST | `/api/v1/admin/stock/reclaim` | কোনো গিল্ডে নেই এমন বট → স্টকে |
| POST | `/api/v1/admin/stock/fill` | এখনই N টা স্টক বট বানায় |

```bash
# কতটা উঠবে দেখে নেওয়া (কিছু বদলায় না)
curl -X POST .../api/v1/admin/stock/reclaim -d '{"dry_run": true}'

# ২০টা বট এখনই বানাও
curl -X POST .../api/v1/admin/stock/fill -d '{"count": 20}'
```

## ৪) নতুন env

| env | ডিফল্ট | মানে |
|---|---|---|
| `SH_STOCK_PARALLEL` | 6 | একসাথে কতটা স্টক বট বানাবে |
| `SH_STOCK_RECLAIM_EVERY` | 300 | কত সেকেন্ডে আন-জয়েন্ড রিক্লেইম স্ক্যান |
| `SH_STOCK_RECLAIM_MAX` | 5000 | এক স্ক্যানে সর্বোচ্চ কতটা |
| `SH_NEW_MATCH_DELAY` | 2.0 | ম্যাচ শেষের পর পরের সার্চের গ্যাপ (সেকেন্ড) |


---

## V13 — Bypass engine (admin)

### GET `/api/v1/admin/bypass`
Proxy lanes, per-lane gates, storm brake, device pool snapshot.

```json
{
  "ok": true,
  "bypass": {
    "proxies": {
      "proxy_count": 8, "alive": 8, "ready": 7, "inflight": 12,
      "proxy_required": false, "direct_fallback": false,
      "storm": {"tripped": 0, "paused_for": 0.0, "recent_429_ratio": 0.04},
      "lanes": [{"proxy": "socks5://1.2.3.4:1080", "region": "BD", "exit_ip": "1.2.3.4",
                 "ok": 120, "limited": 3, "cooldown": 0.0,
                 "gate": {"gap": 0.35, "ok": 120, "limited": 3}}]
    },
    "devices": {"models": 33, "generated": 420, "recent_window": 5000},
    "storm": {"tripped": 0, "paused_for": 0.0, "ok": 400, "limited": 17}
  }
}
```

### POST `/api/v1/admin/bypass/reload`
Re-read `proxies.txt` / `SH_PROXIES`. Optional body:

```json
{"proxies": "BD|socks5://u:p@1.2.3.4:1080, IND|socks5://u:p@5.6.7.8:1080"}
```

### POST `/api/v1/admin/bypass/check`
Health-check every proxy lane now (exit IP + latency); returns per-lane results.

All three require an admin key (`X-API-Key` of an admin user), same as the other
`/api/v1/admin/*` routes.

---

## V14 — generation diagnostics

### GET `/api/v1/admin/gen/diag`
Why the last generation attempts produced nothing. Admin key required.

```json
{
  "ok": true,
  "gen": {
    "scheduler": "generate timeout 120s (BD)",
    "steps": ["15:22:01 register: 429 error_too_many_requests (lane=BD-3 …)",
              "15:22:01 MajorLogin: HTTP 403 (lane=BD-3)"]
  },
  "scheduler": {"queue": {"pending_bots": 8, "failed": 8, "recent_errors": ["…"]}},
  "scheduler_errors": ["15:22:01 generate timeout 120s (BD)"],
  "bypass": {"proxies": {"proxy_count": 5, "alive": 0, "last_lease_error": "all 5 proxy lane(s) dead"}}
}
```

`?quick=1` also runs a DNS/TCP/TLS test against the four Garena hosts (adds ~5s).

`GET /api/v1/health` gained a `gen_errors` object with the same information
(`{"scheduler": "...", "steps": [...]}`), so a monitor can watch it.

Order objects now carry the reason in `error`:

```json
{"id": 1, "status": "error",
 "error": "Bot generation failed — generate timeout 120s (BD) | register: HTTP 403 Forbidden (lane=BD-3 …)"}
```

Offline doctor (no account created):

```bash
python3 diag_gen.py [--full] [--json] [--no-proxy] [--region BD]
```
