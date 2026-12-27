# SH WEBLAB — Free Fire Guild Glory · Terminal Engine

**Version:** V6 · SH WEBLAB Terminal Edition
**Stack:** Python 3.10+ (terminal only — no browser, no dashboard, no login)

---

## ১. যা যা লাগবে

- Python 3.10+
- pip packages:
  ```bash
  pip install -r requirements.txt
  ```
  (Termux হলে নিচের কমান্ডগুলো এক এক করে দিন)

---

## ২. Termux — পুরো সেটআপ ও রান কমান্ড

```bash
pkg update -y && pkg upgrade -y
pkg install -y python clang make openssl libffi unzip
termux-setup-storage
```

ফাইলটা যেখানে আছে সেখানে যান (সাধারণত Download ফোল্ডারে):

```bash
cd /sdcard/Download
unzip SH-WEBLAB-GLORY.zip -d SH-WEBLAB-GLORY
cd SH-WEBLAB-GLORY
```

লাইব্রেরি ইনস্টল:

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

শুরু করুন:

```bash
python sh_weblab.py
```

> `python app.py` দিলেও একই টার্মিনাল সিস্টেম চালু হবে।

---

## ৩. টার্মিনাল সিস্টেম কীভাবে কাজ করে

মেইন মেনু:

```
  [1] NEW GLORY ORDER
  [2] LIVE DASHBOARD
  [3] STOP ORDER
  [4] EXIT
```

**NEW GLORY ORDER** চাপলে ধাপে ধাপে:

1. **Region select** — ১, ২, ৩ ... নম্বর দিয়ে রিজিয়ন বেছে নিন (BD / IND / ID / ME / PK / VN / TH / BR / NA / SG / LK / TW / US / SAC / EUROPE / CIS / RU)
2. **Guild ID** — গিল্ডের আইডি লিখুন
3. **Mode select** — `1) SQUAD` / `2) SOLO` / `3) DUO`
4. **ENTER** — ব্যস, সব অটো:
   - নতুন গেস্ট বট বানাবে, নাম হবে `SH-GLORY-1`, `SH-GLORY-2`, `SH-GLORY-3` ...
   - বটরা গিল্ডে জয়েন করে BR Rank ম্যাচ খেলবে, আগের মতোই গ্লোরি বানাবে
   - গিল্ডে যতটা জায়গা খালি আছে ততটা মেম্বার ঢুকিয়ে গিল্ড ফুল করে দেবে
   - কোনো ক্রেডিট লাগে না — ১০০% ফ্রি

---

## ৪. টার্মিনালে যা যা দেখাবে

**LIVE DASHBOARD** ট্যাবে লাইভ আপডেট (প্রতি ২ সেকেন্ডে):

- `Uptime` — কতক্ষণ ধরে চালু
- `Order Slots` — কতটা অর্ডার চলছে (মোট **৪০০ স্লট**)
- `Bots / Online / Playing / Joined Guild` — মোট বট, অনলাইন, খেলছে, গিল্ডে জয়েন করেছে
- `Glory Gained / Guild Total Glory / Matches` — কত গ্লোরি গেছে, মোট গ্লোরি, ম্যাচ সংখ্যা
- প্রতিটা অর্ডারের লাইন: রিজিয়ন · গিল্ড আইডি · মোড · বট সংখ্যা · জয়েন · গ্লোরি · স্ট্যাটাস · সময়
- `LIVE LOG` — সাম্প্রতিক লগ

---

## ৫. গুরুত্বপূর্ণ নোট

- **৪০০ অর্ডার স্লট** — একসাথে অনেকগুলো অর্ডার চলতে পারে
- **বটের নাম:** `SH-GLORY-1`, `SH-GLORY-2`, ... (সিরিয়াল অনুযায়ী, রিস্টার্ট করলেও কাউন্ট ঠিক থাকে)
- **ফ্রি** — কোনো ক্রেডিট, লগইন বা ইউজার প্যানেল লাগবে না
- **গিল্ড ফুল** — অর্ডার দিলে গিল্ডের খালি জায়গা অনুযায়ী বট ঢুকবে (সর্বোচ্চ ৫৫ বট / অর্ডার)
- **STOP ORDER** — কোনো অর্ডার বন্ধ করলে তার বটগুলোও বন্ধ হয়ে যাবে
- প্রোগ্রাম বন্ধ করে আবার চালু করলে আগের অর্ডারের বটগুলো অটো রিজিউম হবে

---

## ৬. ফাইল স্ট্রাকচার

```
sh_weblab.py          # SH WEBLAB টার্মিনাল সিস্টেম (মেইন এন্ট্রি)
app.py                # কোর সিস্টেম + ইঞ্জিন হেল্পার (python app.py = টার্মিনাল)
br_engine.py          # গেম ইঞ্জিন / ম্যাচ লুপ
guest_generator.py    # গেস্ট অ্যাকাউন্ট জেনারেটর (কাস্টম নাম সাপোর্ট)
teams/                # চালু স্কোয়াড ফাইল
shweblab_orders.json  # অর্ডার হিস্ট্রি
shweblab_counter.json # SH-GLORY-N নামের কাউন্টার
assets/               # shweblab-logo.jpg, shweblab-icon.png, guild-emblem.png
templates/            # ওয়েব টেমপ্লেট (টার্মিনাল মোডে দেখায় না)
```

---

## ৮. API + VPS ২৪/৭ সিস্টেম (নতুন)

টার্মিনালের পাশাপাশি এখন একটা **HTTP API সার্ভার** আছে — VPS-এ চালালে মোবাইল বন্ধ থাকলেও বট গ্লোরি দেবে,
আর তোমার নিজের যেকোনো অ্যাপ থেকে API দিয়ে অর্ডার চালাতে পারবে।

### চালু করা (Ubuntu/Debian VPS)

```bash
cd sh-weblab
sudo bash deploy/install.sh 8080
```

- ইনস্টল শেষে **URL** + **API key** প্রিন্ট হবে
- systemd service: `sh-weblab-api` — রিবুটেও অটো চালু হবে
- লগ দেখতে: `journalctl -u sh-weblab-api -f`
- রিস্টার্ট: `systemctl restart sh-weblab-api`

### API-তে যা যা আছে

| Method | Endpoint | কাজ |
|---|---|---|
| `POST` | `/api/v1/orders` | region + guild_id + mode + bots দিয়ে অর্ডার শুরু |
| `GET` | `/api/v1/guild/{guild_id}?region=BD` | গিল্ড আছে কি না + গিল্ড ইনফো |
| `GET` | `/api/v1/orders/{id}` | অর্ডার/বটের লাইভ স্ট্যাটাস |
| `POST` | `/api/v1/orders/{id}/stop` | অর্ডার বন্ধ |
| `GET` | `/api/v1/regions` | region + mode লিস্ট |
| `GET` | `/api/v1/stats` | সার্বিক স্ট্যাটস |
| `GET` | `/api/v1/health` | হেলথ চেক |

পূর্ণ ডকুমেন্টেশন: **`API_DOCS.md`** (সাথে `openapi.yaml`, `examples/api_client.py`)।

### নতুন ফাইল

```
api_server.py             # HTTP API সার্ভার
API_DOCS.md               # API ডকুমেন্টেশন (বাংলা + English)
openapi.yaml              # OpenAPI 3.0 স্পেক
deploy/install.sh         # VPS ইনস্টলার (venv + systemd + api key)
deploy/run_foreground.sh  # ফোরগ্রাউন্ড রান
Dockerfile                # ডকার
docker-compose.yml        # ডকার কম্পোজ
.env.example              # env স্যাম্পল
examples/api_client.py    # Python ক্লায়েন্ট উদাহরণ
```

---

## ৯. লোড প্রোটেকশন ও টিউনিং (V7 — 300+ কনকারেন্ট অর্ডার)

একসাথে ৩০০ অর্ডার এলেও যেন VPS না মরে আর Free Fire 429 না খায়:

- **একটাই শেয়ার্ড জেনারেটর পুল** (`SH_GEN_WORKERS`, ডিফল্ট 6) — ৩০০ অর্ডার এলেও ৩০০×৪ থ্রেড খোলে না
- **গ্লোবাল রেট গেট** — guest registration এর মাঝে মিনিমাম গ্যাপ (`SH_REG_MIN_GAP`), 429 এলে অটো ব্যাকঅফ (`SH_REG_MAX_GAP` পর্যন্ত)
- **অ্যাকাউন্ট পুল** (`SH_POOL_TARGET`, ডিফল্ট 30) — আগেই বানানো অ্যাকাউন্ট থেকে বট নেওয়া হয়, অর্ডার সাথে সাথে শুরু হয়
- **লাইভ বট ক্যাপ** (`SH_MAX_LIVE_BOTS`, ডিফল্ট 600) — এর বেশি বট কখনোই লাইভ হবে না (atomic counter, ওভারশুট নেই)
- **ফেয়ার রোটেশন** (`SH_ROTATE_AFTER`, ডিফল্ট 240 সেকেন্ড) — ক্যাপ ফুল হলে সবচেয়ে পুরনো(order) বের হয়ে নতুন অর্ডার ঢোকে, লগে `rotated out` দেখায়, গিল্ডের মেম্বার থেকে যায়
- **ফার্স্ট ওয়েভ রিট্রাই** — প্রথম ৪টা বট বানাতে না পারলে ৩ বার পর্যন্ত রিট্রাই, তারপর `error`
- **কনকারেন্সি** — `SH_JOIN_CONCURRENCY` (32), `SH_LOGIN_CONCURRENCY` (32) — গিল্ড জয়েন ও লগইন প্যারালাল
- **কিউ ইনফো** — অর্ডার `queued` থাকলে `queue.ahead` / `queue.pending_bots` / `queue.reason` দেখায়

env দিয়ে টিউন (VPS বড় হলে বাড়াও, দুর্বল হলে কমানো):

```bash
SH_MAX_LIVE_BOTS=600      # একসাথে সর্বোচ্চ কতগুলো বট লাইভ থাকবে
SH_GEN_WORKERS=6          # একসাথে কতগুলো অ্যাকাউন্ট জেনারেট হবে
SH_POOL_TARGET=30         # রেডি অ্যাকাউন্ট পুল সাইজ
SH_REG_MIN_GAP=0.35       # guest registration এর মিনিমাম গ্যাপ (সেকেন্ড)
SH_ROTATE_AFTER=240       # কত সেকেন্ড পর পুরনো অর্ডার রোটেট হবে
SH_JOIN_CONCURRENCY=32
SH_LOGIN_CONCURRENCY=32
SH_GEN_ATTEMPTS=3
SH_POOL_ENABLED=1
```

> 429 / `account_not_found` স্টরম কমাতে ডিফল্টগুলোই টেস্ট করা — দরকার না হলে বদলাবেন না।

---

## ১০. V8 ফিক্স — ম্যাচ না ঢুকলেও "Playing" দেখানো / আটকে থাকা সার্চ

আগে সমস্যা ছিল: প্যানেলে `Playing` + match count বাড়ত, কিন্তু বট আসলে ম্যাচে ঢুকত না; সার্চ ৩০+ মিনিট একই জায়গায় আটকে থাকত, আর টিম ভেঙে নতুন করে বানাতেও দেরি হত। এখন:

- **Search watchdog** — `SH_MATCH_SEARCH_TIMEOUT` (ডিফল্ট 210s) সার্চে কিছু না পেলে টিম **না ভেঙে** আবার queue করে (ready → start_match আবার)।
- **Soft re-queue** — `SH_SEARCH_SOFT_REQUEUES` (ডিফল্ট 2) বার একই টিমে চেষ্টা; তারপর login session refresh → তাও না হলে leader rotate করে নতুন squad।
- **Match job timeout** — `SH_MATCH_JOB_TIMEOUT` (ডিফল্ট 2700s) এ একটা ম্যাচ-জব আটকে থাকলে slot ছেড়ে দেয়, `Playing` কাউন্টার আবার সত্যি থাকে।
- **Repeated timeout counting** — একই squad cycle-এ কয়েকবার timeout হলেও ঠিকমতো গোনা হয় (আগে এক epoch-এ একবারই গুনত)।
- **Clan join gate** — গিল্ডে জয়েন কনফার্ম না হওয়া পর্যন্ত ম্যাচ সার্চ শুরু হয় না (botState `verified`), তাই "member নেই অথচ playing" হয় না।

env (দরকার হলে):

```bash
SH_MATCH_SEARCH_TIMEOUT=210
SH_SEARCH_SOFT_REQUEUES=2
SH_MAX_SEARCH_ATTEMPTS=30
SH_MATCH_JOB_TIMEOUT=2700
```

---

## ১১. V9 — মাল্টি-ইউজার API · গিল্ড রিইউজ · রিয়েল-টাইম · গ্লোরি ফিক্স

### যা যা নতুন

**১) ইউজারনেম দিয়ে আলাদা একাউন্ট (isolation)**
- `POST /api/v1/users/register` → `username` + `api_key`
- অথবা সরাসরি `X-Username: rahim` / `?username=rahim`
- প্রত্যেক ইউজার **শুধু নিজের** অর্ডার / বট / স্ট্যাটস / লগ দেখে — অন্যের অর্ডার আইডি দিলে `404`
- admin key (`SH_API_KEY`) দিয়ে সব দেখা যায়

**২) গিল্ড-ফার্স্ট রিইউজ (নতুন বট বানায় না)**
- অর্ডার দিলে আগে গিল্ড চেক করে — গিল্ড না থাকলে `404 guild_not_found`
- ওই গিল্ডে আগেই অর্ডার চলছে → নতুন বট না বানিয়ে **সেই একই বট পুল** শেয়ার করে (`reused: true`)
- অর্ডার বন্ধ ছিল কিন্তু গিল্ডে সেভ করা বট আছে → **সেই বটগুলোই আবার অনলাইনে** এসে খেলে (`revived: true`)
- অর্ডার বন্ধ করলে টিম ফাইল মুছে যায় না — পরে আবার ওই গিল্ডে অর্ডার দিলে বট ফিরে আসে

**৩) রিয়েল-টাইম ডেটা (instant)**
- `GET /api/v1/stream` → SSE
- `GET /api/v1/ws` → WebSocket
- `GET /api/v1/orders/{id}/wait` → long-poll
- `GET /api/v1/snapshot` → এক কলে পুরো স্টেট
- ইভেন্ট: `order.created/updated/stopped`, `bots.added`, `bot.removed/replaced`, `guild.updated`, `match.completed`, `glory`, `stats`

**৪) "Playing দেখাচ্ছে কিন্তু গ্লোরি নেই" ফিক্স**
- ম্যাচ কতক্ষণ খেললে শেষ ধরা হবে: `SH_MATCH_MAX_PLAY` (ডিফল্ট 900s) — এর মধ্যে গেম সিঙ্ক পেলে ম্যাচ **completed** ধরে গ্লোরি যোগ হয়
- shard job timeout হলে ম্যাচ ফেলে দেওয়া হয় না — **played ধরে গ্লোরি গোনা হয়** (আগে 45 মিনিটে চুপচাপ মেরে দিত, গ্লোরি আসত না)
- `MATCH_JOB_TIMEOUT` সবসময় `MATCH_MAX_PLAY`-এর উপরে থাকে
- `reconcile_match_counters()` প্রতি ২০ সেকেন্ডে লিক হওয়া "playing" কাউন্টার ঠিক করে (বট ONLINE হয়ে যায়)
- গ্লোরি বাড়লে সাথে সাথে `glory` / `match.completed` ইভেন্ট পুশ হয়

**৫) বট টিম বানাতে আটকে গেলে → গিল্ড ছেড়ে রিপ্লেস**
- একই লিডার বারবার টিম বানাতে ব্যর্থ হলে (`SH_TEAM_FAIL_LIMIT`, ডিফল্ট 4) →
  - বটের ওয়ার্কার বন্ধ + ম্যাচ ক্যান্সেল + গিল্ডের বট লিস্ট থেকে বাদ
  - `LeaveClan` কল দিয়ে গিল্ড ছাড়ায় (কয়েকটা endpoint নাম চেষ্টা করে)
  - সাথে সাথে নতুন একটা বট বানিয়ে ওই গিল্ডে ঢোকায়
- `create_team failed`, `incomplete squad`, `unconfirmed squad`, `member dropped`, `team wait timeout` — সবগুলো গোনা হয়

**৬) ভুল গিল্ডে ঢোকার বাগ ফিক্স**
- আগে একবার গিল্ডে ভেরিফাই হয়ে গেলে `clan_state.json`-এ থাকত, পরে নতুন গিল্ড আইডি দিলেও পুরনো গিল্ডেই থেকে যেত
- এখন `clan_state` **গিল্ড আইডি ধরে** চেক হয়; অন্য গিল্ডে থাকলে আগে `LeaveClan` করে তারপর নতুন গিল্ডে জয়েন করে

### নতুন ফাইল

```
user_store.py     # ইউজারনেম + api_key স্টোর (api_users.json)
realtime.py       # ইভেন্ট বাস (SSE / WebSocket)
```

### নতুন env

```bash
SH_API_REQUIRE_KEY=0      # 1 = সব কলে key বাধ্যতামূলক
SH_API_OPEN_REGISTER=1    # 0 = /users/register বন্ধ
SH_MATCH_MAX_PLAY=900     # কত সেকেন্ড খেললে ম্যাচ completed ধরে গ্লোরি
SH_MATCH_JOB_TIMEOUT=2700
SH_TEAM_FAIL_LIMIT=4      # কতবার টিম ব্যর্থ হলে বট রিপ্লেস
```

পূর্ণ API ডক: **`API_DOCS.md`**

---

## ১২. V10 — ৫০০০ গিল্ড একসাথে · "অনলাইন কিন্তু ম্যাচ খেলে না" ফিক্স · ইউজার/অ্যাডমিন API

### ১২.১ বট জেনারেট ফেল + ৫০০০ গিল্ড (স্কেল ফিক্স)

আগে ১০০+ ইউজার/গিল্ড একসাথে চললে যেসব জায়গায় আটকাত, সব ঠিক করা হয়েছে:

| আগের সমস্যা | এখন কী হয় |
|---|---|
| `orders.json`, `token_cache.json`, `clan_history.json`, `devices.json`, `accounts.json` — প্রতিটা ছোট পরিবর্তনেই পুরো ফাইল আবার লেখা হত | নতুন `store.py` — সব ডেটা মেমরিতে থাকে, ২ সেকেন্ডে একবার ব্যাকগ্রাউন্ডে atomic ভাবে লেখা হয় (কোনো ফাইল হারায় না/নষ্ট হয় না) |
| `teams/group_*.json` — প্রতিবার সব ফাইল স্ক্যান, ২.৫ সেকেন্ডে আবার সব পড়া | মেমরিতে একটাই ইনডেক্স (guild_id / group_id দিয়ে O(1) লুকআপ), লেখা atomic + lock |
| অর্ডার লুকআপ (`_owners_of_guild`, `_active_orders_for_guild` ইত্যাদি) পুরো লিস্ট স্ক্যান করত | guild-index — শুধু ওই গিল্ডের অর্ডার দেখা হয় |
| ৫০০০ গিল্ডের info একটার পর একটা (প্রতি গিল্ডে ১ সেকেন্ড স্লিপ) | ২৪টা প্যারালাল fetch + প্রতি ২০ সেকেন্ডে ১৫০টা গিল্ড (round-robin) — ৫০০০ গিল্ডও কয়েক মিনিটে কভার |
| `SH_MAX_LIVE_BOTS=600`, `GEN_WORKERS=6`, ৪০০ স্লট | ডিফল্ট `25000` বট / `24` workers / `5000` স্লট (env দিয়ে বদলানো যায়) |
| একটা জেনারেশন আটকে গেলে worker চিরকাল আটকে থাকত | প্রতি অ্যাকাউন্টে `SH_GEN_TIMEOUT` (ডিফল্ট 120s) — টাইমআউট হলে worker ফ্রি হয়ে যায় |
| লাইভ বট লিমিটে পৌঁছালে চলমান (ম্যাচ খেলা) অর্ডারও rotate হয়ে যেত | এখন শুধু **idle** অর্ডার (২০ মিনিট ম্যাচ না খেলেছে) rotate হয় |
| হাজার হাজার বটের লগ কনসোলে প্রতি লাইনে `flush()` | `SH_LOG_PER_SEC` (ডিফল্ট 25 লাইন/সেকেন্ড) — বাকিটা লগে থাকে, কনসোল ব্লক করে না |
| регионал পুল শুধু BD-র জন্য রিফিল হত | যে region-এ সবচেয়ে বেশি চাহিদা, সেটার জন্যই পুল রিফিল হয়, take() O(1) |

### ১২.২ "গিল্ডে জয়েন আছে, অনলাইন আছে, কিন্তু ম্যাচ খেলে না" — ফিক্স

আসল কারণ ছিল: ৪ জনের স্কোয়াডে ১ জন মিসিং হলে লিডার **অসীমকাল** `Waiting for full squad (3/4)` লুপে অপেক্ষা করত; আর কেউ "dropped" দেখালে মাত্র ২ সেকেন্ডেই স্কোয়াড ভেঙে আবার শুরু হত — ফলে কেউ কখনো ম্যাচে ঢুকত না।

এখন:

- **Squad fill timeout** (`SH_SQUAD_FILL_TIMEOUT`, ডিফল্ট 90s) — লিডার ৯০ সেকেন্ডেও পূর্ণ না হলে:
  - যে মেম্বার নেই, তাকেই repair→replace করা হয় (`_notify_team_stuck`) — আগে ভুল করে ভালো লিডারকেই বাদ দেওয়া হত
  - কোনো মিসিং uid জানা না থাকলে স্কোয়াড সাইজ অটো ওই কয়জনের সমান করে দেওয়া হয়, যাতে বাকিরা ম্যাচ খেলতে পারে
- **Member drop grace** ২s → ৮s (`SH_MEMBER_DROP_GRACE`) — নেটওয়ার্ক দেরিতে হলেও অকারণে স্কোয়াড ভাঙে না
- **Squad watchdog** (প্রতি ২০ সেকেন্ডে): যেসব বটের worker মরে গেছে সেগুলো আবার launch করা হয়; ৩ বারের বেশি মরে গেলে বট replace হয়
- **Stall repair** (`SH_STALL_RESTART`, ডিফল্ট 1200s): চলমান গিল্ডে ২০ মিনিট ম্যাচ না হলে পুরো স্কোয়াড re-login করিয়ে আবার চালু করা হয়
- **No-match re-login** (`SH_NO_MATCH_RESTARTS`, ডিফল্ট 8): একই বটের স্কোয়াড ৮ বার rebuild হওয়ার পরও ম্যাচ না পেলে session refresh (নতুন করে login)
- **Retired bot** স্কোয়াড স্টেট (`known_uids`, leader, fail count) থেকে মুছে ফেলা হয় — পুরনো বট আর টিমকে ব্লক করে না
- **Revive** করার সময় লাইভ-বট স্লট না পেলে বট চুপচাপ বাদ যেত (৩/৪ স্কোয়াড হয়ে অর্ডার আটকে থাকত) → এখন স্লটের জন্য অপেক্ষা করে, তারপর launch করে

### ১২.৩ API — ইউজার / অ্যাডমিন সিস্টেম + প্রতিটা ইউজারের নিখুঁত হিসাব

**রোল:** প্রতিটা ইউজারের `role` = `user` বা `admin`।
- মাস্টার key (`SH_API_KEY` / `api_key.txt`) = সবসময় admin
- `role: admin` দেওয়া ইউজারও admin API ব্যবহার করতে পারবে
- পাসওয়ার্ড দেওয়া admin অ্যাকাউন্টে শুধু username দিয়ে ঢোকা যায় না (key লাগবে)

**নতুন এন্ডপয়েন্ট**

| Method | Path | কাজ |
|---|---|---|
| `GET` | `/api/v1/guilds` | নিজের সব গিল্ড (admin হলে সবার) — নাম, লেভেল, মেম্বার, bots, matches, glory_gained, total_glory |
| `GET` | `/api/v1/guilds/{guild_id}` | একটা গিল্ডের ফুল ডিটেইল: লাইভ গিল্ড ইনফো + বট লিস্ট (status/matches) + অর্ডার + হিসাব |
| `GET` | `/api/v1/accounting` | ইউজারের নিখুঁত হিসাব: মোট bots / online / playing / matches / glory_gained / guild_total_glory + প্রতি গিল্ডের লাইন |
| `GET` | `/api/v1/admin/overview` | (admin) পুরো সার্ভারের ওভারভিউ |
| `GET` | `/api/v1/admin/users` | (admin) সব ইউজার (role + api_key সহ) |
| `POST` | `/api/v1/admin/users` | (admin) নতুন ইউজার বানানো — `{username,password,role}` |
| `GET` | `/api/v1/admin/users/{username}` | (admin) ওই ইউজারের সব কিছু (stats + guilds + orders + logs) |
| `POST` | `/api/v1/admin/users/{username}` | (admin) `active`, `role`, `password`, `rotate_key` |
| `DELETE` | `/api/v1/admin/users/{username}` | (admin) ইউজার মুছে ফেলা |
| `GET` | `/api/v1/admin/orders` | (admin) সবার অর্ডার (`?owner=&status=&limit=`) |
| `GET` | `/api/v1/admin/guilds` | (admin) সবার গিল্ড (`?owner=&active=&limit=`) |

`/api/v1/me`, `/api/v1/users/login`, `/api/v1/users/register` এখন `role` ও `admin` রিটার্ন করে — আপনার অ্যাপে লগইনের পর ওই দুটো দেখেই ইউজার/অ্যাডমিন প্যানেল আলাদা করতে পারবেন।
`/api/v1/snapshot`-এ এখন `guilds` ও `role`-ও আছে।
প্রতিটা অর্ডারে `matches`, `last_match_at`, `restarts` যোগ হয়েছে; গিল্ডের ম্যাচ কাউন্ট শেয়ার্ড অর্ডারে দুইবার গোনা হয় না।

### ১২.৪ নতুন ফাইল

```
store.py                  # debounced + atomic JSON store (সব ডেটার জন্য)
```

### ১২.৫ নতুন env (সব অপশনাল — ডিফল্টই ৫০০০ গিল্ডের জন্য টিউন করা)

```bash
SH_MAX_ORDER_SLOTS=5000
SH_MAX_LIVE_BOTS=25000
SH_GEN_WORKERS=24
SH_GEN_TIMEOUT=120
SH_ROTATE_AFTER=1800
SH_GUILD_REFRESH_CONCURRENCY=24
SH_GUILD_REFRESH_BATCH=150
SH_SQUAD_FILL_TIMEOUT=90
SH_MEMBER_DROP_GRACE=8
SH_STALL_RESTART=1200
SH_NO_MATCH_RESTARTS=8
SH_SQUAD_REPAIR_GRACE=90
SH_RELAUNCH_MAX_FAILS=3
SH_LOG_PER_SEC=25
SH_ORDERS_SAVE_INTERVAL=2
SH_API_USERNAME_AUTH=1
```

> ৫০০০ গিল্ড = ~২০,০০০ বট। VPS-এ RAM/CPU বেশি লাগবে (কমপক্ষে ৪ vCPU / ৮GB RAM, ভালো নেটওয়ার্ক)। দুর্বল VPS হলে `SH_MAX_LIVE_BOTS`, `SH_GEN_WORKERS`, `SH_MAX_ORDER_SLOTS` কমিয়ে দিন — বাকি সব ফিচার একই থাকবে।


---

## V11 — Bot Stock (প্রি-জেনারেটেড বট + আলাদা হিসাব)

- অর্ডার আসার আগেই রেট-লিমিটের ফাঁকে ফাঁকে বট বানিয়ে **একটা স্টকে** রাখা হয় (`bot_stock.py`)।
- অর্ডার এলে স্টক থেকে সাথে সাথে বট নেওয়া হয় -> অপেক্ষা কম, রেট-লিমিটে আটকায় না।
- **দিনে 150-200 বট** টার্গেট (`SH_STOCK_DAILY_TARGET`, ডিফল্ট 180)। পিছিয়ে থাকলে নিজে থেকেই ক্যাচ-আপ করে।
- তিনটা আলাদা হিসাব, নাম সহ:
  - `available` — স্টকে রেডি বট (POOL)
  - `joined` — এখন গিল্ডে জয়েন করা বট (`bot_stock.json`)
  - `failed` — ফেইল করা বট (retry/dead আলাদা) -> ট্রাই সফল হলে আবার স্টকে ফিরে আসে।
- ফাইল: `bot_stock.json` (debounced store)।
- API: `GET /api/v1/stock`, `GET /api/v1/admin/stock`; ওয়েব প্যানেলে **Bot Stock** কার্ড।
-.env: `SH_STOCK_*` ভেরিয়েবলগুলো দেখুন (`.env.example`)।


---

## V12 — স্কোয়াড পেয়ারিং API · দ্রুত স্টক · অটো স্টার্ট

- **কে কার সাথে খেলবে (অ্যাডমিন API)**: `pairing.py` + `/api/v1/admin/pairing*` এন্ডপয়েন্ট।
  বট চেনাতে uid / account_id / nickname (বা নামের শুরু) চলে; টিম ফাইল নতুন করে লেখা হয়,
  বট নতুন গ্রুপে সাথে সাথে রিস্টার্ট হয়। (বিস্তারিত: `API_DOCS.md` শেষ অংশ, `V12_CHANGES.md`)
- **অর্ডারের সাথেই পেয়ারিং**: `POST /api/v1/orders`-এ `teams` + `name_prefix` + `auto_pair`।
  পেয়ারিং সেভ থাকলে বট ঢুকলেই টিম বসে যায় আর ম্যাচ সার্চ শুরু — আলাদা `/apply` লাগে না।
- **দ্রুত স্টক**: `SH_STOCK_PARALLEL` (ডিফল্ট 6) প্যারালাল জেনারেশন + আন-জয়েন্ড বট
  নিজে থেকেই স্টকে ফিরে আসে (`SH_STOCK_RECLAIM_EVERY`, এবং `POST /api/v1/admin/stock/reclaim`)।
  `POST /api/v1/admin/stock/fill` দিয়ে এখনই N টা বট বানানো যায়।
- **দ্রুত স্টার্ট / গ্লোরি**: ম্যাচ শেষ হওয়ার সাথে সাথে গিল্ড গ্লোরি রিফ্রেশ হয়,
  চলতি ম্যাচ `MATCH_MAX_PLAY`-এ কেটে যায় না; `SH_NEW_MATCH_DELAY` (ডিফল্ট 2.0s)।
- নতুন ফাইল: `pairing.py`, `selftest_v12.py`, `V12_CHANGES.md`; ডেটা: `pairing.json`।

নিজে যাচাই:

```bash
python3 selftest_v12.py
```


---

## V13 — Bypass Engine (proxy lanes · device fingerprint · storm brake)

V12-এ তিনটা বড় দুর্বলতা ছিল: প্রোক্সি সাপোর্ট **নেই** (সব রিকোয়েস্ট VPS IP দিয়ে),
একটাই গ্লোবাল গেট (`REG_GATE`) সব ওয়ার্কার শেয়ার করত, আর `DEVICES`-এ মাত্র **একটা**
ডিভাইস (samsung SM-E135F) ছিল — `device_profile` পাস হলেও MajorLogin-এ বসত না।

V13-এ নতুন মডিউল `bypass_engine.py`:

- **ProxyPool** — `proxies.txt` / `SH_PROXIES` থেকে অনেক এক্সিট IP (HTTP / SOCKS5),
  রিজিয়ন ট্যাগ সাপোর্ট (`BD|socks5://u:p@h:p`)। একটা অ্যাকাউন্টের পুরো ফ্লো
  (register → token → MajorRegister → MajorLogin → GetLoginData) **একই লেন/একই IP** দিয়ে যায়
  (sticky)। 429 হলে ওই লেন কুলডাউনে যায় (`Retry-After` মানে), ব্যাকগ্রাউন্ড হেলথ-চেকে
  আসল exit IP বের করে payload-এর `client_ip`-তে বসায়।
- **LaneGate + StormBrake** — প্রতি প্রোক্সি লেনের আলাদা অ্যাডাপ্টিভ পেস (২০ প্রোক্সি = ২০ লেন),
  আর 429-এর অনুপাত বাড়লে সব লেন মিলে সাময়িক ব্রেক (429 ঝড় থামায়)।
- **DevicePool** — ৩৩টা রিয়েলিস্টিক ডিভাইস (Samsung/Xiaomi/Redmi/vivo/OPPO/realme/OnePlus/
  motorola/TECNO/Infinix/itel/HUAWEI/Nokia) — মডেল, Android ভার্সন, build, GPU, OpenGL,
  CPU ABI, RAM, DPI, রেজোলিউশন, রিজিয়ন-ম্যাচড ক্যারিয়ার। শেষ ৫০০০ অ্যাকাউন্টের মধ্যে
  একই কম্বো রিপিট হয় না। `apply_device_to_profile()` দিয়ে MajorLogin-এর ফিল্ড
  ৮/২৫/১৭/১৮/১৫/১৬/১৪/১২/১৩/১০/৪১/১৯ আসলেই বসে।
- **generate_batch** এখন `SH_GEN_PARALLEL` (ডিফল্ট 16) ওয়ার্কার — আগে হার্ডকোড 4 ছিল।
- **নতুন অ্যাডমিন API**:
  - `GET  /api/v1/admin/bypass` — লেন, গেট, স্টর্ম ব্রেক, ডিভাইস পুল
  - `POST /api/v1/admin/bypass/reload` — `proxies.txt` / `SH_PROXIES` আবার পড়ে
  - `POST /api/v1/admin/bypass/check` — এখনই সব প্রোক্সি হেলথ-চেক

সেটআপ:

```bash
cp proxies.txt.example proxies.txt   # তারপর লেন বসান (4G SOCKS5 সবচেয়ে ভালো)
python3 bypass_engine.py --status
python3 bypass_engine.py --check
python3 selftest_v13.py
```

বিস্তারিত: `V13_CHANGES.md` · সব env অপশন: `.env.example`

> প্রোক্সি না দিলে V13 আগের মতোই (একই গ্লোবাল গেট) চলবে — একা VPS IP দিয়ে Garena-র
> লিমিটের চেয়ে জোরে যাওয়া যায় না। লেন যত বেশি + মোবাইল IP, 429 তত কম।

---

## V14 — কেন ব্যর্থ হলো, সেটাই দেখায়

`Bot generation failed` লগে কারণ ছিল না — শুধু 120s টাইমআউট। V14-এ:

- `diag_gen.py` — ধাপে ধাপে ডাক্তার: env → proxy lane → DNS/TCP/TLS → HTTP handshake →
  (`--full`) একটা আসল অ্যাকাউন্ট। `FAIL` লাইনই কারণ।
- order লগ / `order.error`-এ এখন আসল কারণ: `generate timeout 120s (BD) | register: HTTP 403 …`
- `scheduler.snapshot()` → `recent_errors`; `GET /api/v1/admin/gen/diag[?quick=1]`
- dead proxy lane আর 120s হ্যাং করবে না (`lease()` ফিক্স + `SH_GEN_BUDGET`)
- স্টার্টআপে `PROXY AUDIT: 0/5 lane(s) answer …`

```bash
python3 diag_gen.py            # প্রথমে এটাই
python3 selftest_v14.py        # ১৯টা চেক
```

বিস্তারিত: `V14_CHANGES.md`

---

## V18 — `429 error_too_many_requests` মানে IP ব্লক, কোডের বাগ না

লগে `lane=http://?:` দেখলে বুঝবে `proxies.txt` খালি — সব ওয়ার্কার একটাই IP দিয়ে
যাচ্ছে, আর Garena সেই IP-কে `429 {"code":1006,"error":"error_too_many_requests"}`
দিচ্ছে। V18-এ:

- **একটা IP-লেভেল ব্রেকার**: direct lane-এ 429 খেলে পুরো পুল থেমে যায়
  (backoff 30s → 60 → 120 → 240 → 300, `SH_DIRECT_COOLDOWN_BASE/MAX`)।
  আগে প্রতি ওয়ার্কার আলাদা ১৮s ঘুমিয়ে আবার 429 খেত, একটা order-এর ৩টা wave
  ৪০ সেকেন্ডেই শেষ হয়ে যেত।
- direct 429 হলে flow সাথে সাথে থামে (৩ বার রিট্রাই করে বাজেট নষ্ট করে না)।
- `SH_DIRECT_MIN_GAP=6` — এক IP-তে রেজিস্টারের মিনিমাম গ্যাপ।
- wave / fill লুপ এখন কোডাউনটাইম শেষ হওয়া পর্যন্ত অপেক্ষা করে
  (`SH_WAVE_WAIT_MAX=300`), লগে লেখে: `#1 IP rate-limited (429) — waiting 30s`.
- `diag_gen.py` STAGE 4-এ এখন **সাইন করা** `guest:register` প্রোব দেয় (আগের খালি
  বডির প্রোব সবসময় 400 দিত, 429 কখনো দেখাত না)।
- `/api/v1/health` ও `/api/v1/admin/bypass`-এ `direct_cooldown`, `direct_limited`;
  `VERSION = 3.5.0`.

```bash
cp proxies.txt.example proxies.txt   # আসল 4G/residential লেন বসাও
python3 bypass_engine.py --check
python3 diag_gen.py                  # STAGE 4 "signed guest:register" 200 না 429?
python3 selftest_v18.py              # ১৩টা চেক
```

**বাস্তবে মাপা (প্রোক্সি ছাড়া):** ~0.4s ফাঁক দিয়ে ৫টা 200, তারপর 429 — এবং
সেই 429 ৩ মিনিটের বেশি স্থায়ী হয়। মানে IP বদল না করলে কোড বদলে কিছু
হবে না — `proxies.txt`-এ লেন দিলেই সাথে সাথে কাজ করে।

বিস্তারিত: `V18_CHANGES.md`
