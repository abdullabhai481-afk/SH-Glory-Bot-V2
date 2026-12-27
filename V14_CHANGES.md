# V14 — "Bot generation failed" এখন কারণসহ দেখাবে

V14-এ নতুন ফিচার নেই, শুধু **ডায়াগনসিস**। কারণ তোর প্যানেলে লগ ছিল:

```
[21:21:55] #1 order created — BD | Guild 3108791725 | SQUAD | bots 8
[21:23:55] #1 first wave failed (attempt 1/3) — retrying
```

লগ আর order card দুটোতেই কারণ নেই — শুধু "Bot generation failed"।
আর 21:21:55 → 21:23:55 = **ঠিক 120 সেকেন্ড** = `SH_GEN_TIMEOUT` (হার্ড টাইমআউট)।
মানে জেনারেশন আটকে ছিল, ভুল রেসপন্স দিয়ে ফেল হয়নি — তাই কোনো error লেখাও হয়নি।
V14 সেটাই ঠিক করে।

## ১. নতুন ফাইল `diag_gen.py` (মূল জিনিস)

VPS-এ প্রজেক্ট ফোল্ডারে:

```bash
python3 diag_gen.py                # ধাপ ১-৪, কোনো অ্যাকাউন্ট তৈরি করে না
python3 diag_gen.py --full         # + একটা আসল অ্যাকাউন্ট, প্রতিটা ধাপ প্রিন্ট
python3 diag_gen.py --full --json  # সাথে diag_report.json
```

এটা ধাপে ধাপে দেখায় কোথায় আটকাচ্ছে:

| ধাপ | কী দেখায় |
|-----|-----------|
| 1 environment | region, workers, timeout, proxy config, proxies.txt আছে কিনা |
| 2 proxy lanes | প্রতিটা lane জীবিত?, exit IP, latency, lane-এর error |
| 3 DNS/TCP/TLS | `connect.garena.com`, version host, `loginbp` host — কোনটা dead |
| 4 HTTP handshake | `guest:register` কী রিটার্ন করে (200/403/429), version config, MajorLogin |
| 5 full (--full) | একটা আসল অ্যাকাউন্ট, প্রতিটা step-এর নাম সহ |

শেষে `FAIL` লাইনটাই আসল কারণ। ওটা পাঠালেই বাকিটা বলা যায়।

## ২. প্যানেল/অ্যাপে এখন আসল কারণ দেখাবে

- `guest_generator.py`: প্রতিটা ব্যর্থ ধাপ (register / token:grant / MajorRegister /
  MajorLogin / server_url) `GEN_ERRORS`-এ লেখা হয় — lane লেবেল ও HTTP error সহ।
  আগে `except: continue` চুপচাপ গিলে ফেলত।
- `scheduler.py`: `LAST_ERRORS` রিং + `snapshot()`-এ `recent_errors`।
- `sh_weblab.py`: wave ফেল করলে order লগে কারণ:
  `first wave failed (attempt 1/3) — generate timeout 120s (BD) | register: HTTP 403 …`
  আর `order["error"] = "Bot generation failed — <কারণ>"`। অ্যাপ ওই ফিল্ডটাই দেখায়,
  তাই এখন স্ক্রিনে কারণ দেখা যাবে, শুধু "Bot generation failed" নয়।
- `SH_GEN_BUDGET` (ডিফল্ট 95s): 120s-এ হার্ড কিল হওয়ার আগেই নিজে থেমে কারণ লেখে।

## ৩. dead proxy আর 120s হ্যাং

`bypass_engine.ProxyPool.lease()`: সব lane dead হলে আগে dead lane-ই দিত → প্রতিটা
রিকোয়েস্ট 120s পর্যন্ত ঝুলে থাকত। এখন:

- dead lane বাদ, বাঁচানো lane-এর জন্য সর্বোচ্চ ৫s অপেক্ষা
- সব dead হলে `SH_PROXY_REQUIRED=1` থাকলে সরাসরি error, নাহলে direct lane + কারণ
- `snapshot()`-এ `last_lease_error`

## ৪. সার্ভার চালু হলেই সতর্কবার্তা

স্টার্টআপে lane থাকলে একবার হেলথ চেক হয়:

```
PROXY AUDIT: 0/5 lane(s) answer -> bot generation cannot work. Run: python3 diag_gen.py
```

lane না থাকলে:

```
bypass engine: NO proxy lanes -> requests leave from the VPS IP (403/429 is expected)
```

## ৫. নতুন অ্যাডমিন API

```
GET /api/v1/admin/gen/diag            # শেষ ব্যর্থতার কারণ + proxy সারাংশ
GET /api/v1/admin/gen/diag?quick=1    # + Garena হোস্টগুলোর DNS/TCP/TLS টেস্ট
```

`/api/v1/health`-এ নতুন `gen_errors` ফিল্ড (scheduler + step error)।

## ৬. টেস্ট

```
python3 selftest_v14.py     # ১৯টা চেক, সব PASS (নেটওয়ার্ক ছাড়া)
python3 selftest_v13.py     # ALL PASS
python3 selftest_v12.py     # ALL PASS
```

আসল নেটওয়ার্কে (VPS + প্রোক্সি) এখনো চালানো হয়নি — ওটা `diag_gen.py` দিয়ে তুই দেখবি।

## আপডেট করার ধাপ (VPS)

```bash
unzip -o SH-WEBLAB-GLORY-V14.zip
cd SH-Glory-Bot-V2-main
python3 selftest_v14.py                 # PASS দেখা উচিত
python3 diag_gen.py                     # প্রথমে এটাই — কারণ এখানেই দেখা যাবে
# এরপর সার্ভিস/টিমাক্স রিস্টার্ট, তারপর নতুন অর্ডার
```

`pool.json`, `bot_stock.json`, `orders.json`, `proxies.txt`, `.env` — এগুলো কপি করিস না,
পুরনো ফাইলই থাকবে (zip-এ ওগুলো নেই)।
