# Movie API Key Shop – Setup (Hinglish)

Ye system bot mein **"Earn Money" ki jagah "Buy API Key"** deta hai. User UPI se plan kharidta hai,
key automatically bot PM mein aa jaati hai, aur API se movies (name + year + id) apni website/bot/app mein use ho sakti hain.

## 1. Plans
| Plan | Price | Time | Daily limit |
|------|-------|------|-------------|
| 🥉 Beta | ₹50 | 3 months (90 din) | 2,000 requests |
| 💼 Business | ₹110 | 9 months (270 din) | 20,000 requests |

Price / limit badalne ke liye env variables: `BETA_PLAN_PRICE`, `BUSINESS_PLAN_PRICE`, `BETA_DAILY_LIMIT`, `BUSINESS_DAILY_LIMIT`
(ya `info.py` mein `API_PLANS`).

## 2. Environment variables (naye)
| Variable | Kya daalna hai |
|----------|----------------|
| `PAYMENT_API_KEY` | **Zaroori.** https://betapaymentgateway.up.railway.app/dashboard par account banao → API key copy karo |
| `PAYMENT_CUSTOMER_EMAIL` | Apni email. Gateway "customerEmail" maangta hai, Telegram users ke paas email nahi hoti, isliye receipts aapko aayengi |
| `SALES_LOG_CHANNEL` | Channel id (bot admin ho). Khali = `LOG_CHANNEL` use hoga. **Yahin har sale ka post jaata hai (screenshot style)** |
| `FQDN` | Bot ka public domain, bina `https://` aur bina `/` ke (jaise `mybot.koyeb.app`). API/stream links isi se bante hain. `WEB_SERVER_BIND_ADDRESS` sirf FQDN ka backup naam hai, zaroori nahi |
| `PAYMENT_ORDER_TTL` | Payment ke liye seconds (default 900 = 15 min) |

Bot ko `SALES_LOG_CHANNEL` aur `LOG_CHANNEL` dono mein **admin** banao. `LOG_CHANNEL` mein streaming files cache hoti hain.

## 2b. API key format
Har user ki key alag hoti hai: `SHIV` + **15 random characters** + `MOVIE`  (jaise `SHIV482-193_7405261MOVIE`, total **24 chars**).
Beech ke 15 characters digits (0-9) aur `-` `_` se bante hain (CSPRNG, har character random).
Database mein key ka **SHA-256 hash** hi rehta hai, asli key sirf user ko ek baar dikhti hai. Galat format wali key DB tak pahunchti hi nahi.
Purani lambi keys (32 char) chalti rahengi (band karni ho to `API_ACCEPT_LEGACY_KEYS=false`).
DB mein `user_id` par unique index hai -> ek user = ek key.

### Security layers
| Layer | Kya karta hai |
|-------|---------------|
| Format check | `SHIV…MOVIE` shape na ho to DB call hi nahi hoti |
| Hash storage | DB leak ho jaye tab bhi asli key nahi milti |
| Burst limit | Ek key se max `API_BURST_PER_SEC` requests/second |
| Daily limit | Plan ke hisaab se, atomic counter |
| `?api_key=` band | URL/log mein key leak hoti hai, isliye default OFF (header use karo) |
| CORS allow-list | `API_ALLOWED_ORIGINS=https://tumhari-site.com` set karo (default `*`) |
| Response headers | `no-store`, `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` |
| Input validation | movie id sirf 16 hex, year 4 digit, query lengths capped |

### Speed
| Kya | Faayda |
|-----|--------|
| Valid key RAM cache (`API_KEY_CACHE_TTL`) | Har request par DB lookup nahi |
| Daily counter 1 atomic DB call (pehle 3) | ~3x kam DB load |
| Search `tokens` index (prefix match) | Bade catalog mein bhi fast; purani movies pehli start par auto-backfill |
| Search result RAM cache (`API_SEARCH_CACHE_TTL`) | Repeated search turant |
| gzip responses | Chhota payload |
| Revoke/renew par cache turant clear | Band ki hui key foran band |

> Search ab **word-prefix** par chalta hai (`push` -> Pushpa milta hai, `ushpa` nahi). Isi se index use hota hai.

## 2c. Sales post (channel mein)
Har sale par `SALES_LOG_CHANNEL` mein ye post jaata hai (user ka ID hide rehta hai):
```
🛍 New API Purchase!

🆔 ID: **********
💰 Product: MOVIE API - BETA PLAN
🔢 Quantity: 1
📅 Time: 28 Nov 2026 09:54 AM IST

• @Movie_box_xbot || @BETABOT_HUB || @betabot_support
[ • Buy Now • ]   -> https://t.me/Movie_box_xbot
```
Owner ko alag se PM aata hai jisme user, user id, order id, amount, expiry aur `/revokeapi` command hoti hai.
Badalne ke variables: `SALES_BOT_USERNAME`, `SALES_FOOTER`, `SALES_BUTTON_TEXT`.

## 3. Payment flow
1. User `/buyapi` ya start ka **🔑 Buy API Key** button dabata hai → plan chunta hai.
2. Bot gateway par order banata hai (`POST /api/v1/payments/create`) → user ko **QR + Pay Now** milta hai (exact amount, paise ke saath).
3. Bot har 15 sec mein status check karta hai (`GET /api/v1/payments/ORDER_ID`). User "Check" button se bhi turant check kar sakta hai.
4. `PAID` hote hi: key user ko PM mein jaati hai (sirf ek baar dikhti hai), aur **sales logger** mein ye message jaata hai:
   user, user id, username, plan, amount, order id, validity, time, aur **owner ka mention** ("is user ne Beta Plan buy kiya hai").
   Owner ko direct PM bhi aata hai.
5. Double payment / restart safe: order ek hi baar claim hota hai, pending orders restart ke baad bhi watcher uthata hai.

## 4. Owner ke powers (OWNERID + ADMINS)
```
/giveapi USER_ID beta|business [days]   plan do (active ho to time badh jaata hai)
/revokeapi USER_ID [reason]             plan/key hata do (user ko notice jaata hai)
/apiinfo USER_ID                        user ki key detail
/apiusers [page]                        saari keys
/apisales                               sales + revenue + recent
/syncapi                                saari movies API DB mein dobara sync (+ deleted files hatao)
```
User commands: `/buyapi` (`/plan`), `/myapi` (status, New Key, Renew).

## 5. Movie database (name + year + id)
Har movie jab index/save hoti hai, `api_movies` collection mein bhi jaati hai:
`{_id: <public id>, name, year, quality, languages, file_name, file_size, ...}`.
Telegram ka asli file_id bahar nahi dikhta. Pehli baar bot start hone par purani movies apne aap sync hoti hain
(ya `/syncapi` chalao). `/delete`, auto-delete channel, `/deletefiles` se delete karne par API se bhi hat jaati hain.

## 6. API (base: `https://YOUR_DOMAIN/api/v1`)
Header: `X-API-Key: <key>` (ya `Authorization: Bearer <key>`; `?api_key=` default band)
```
GET /me                       plan, expiry, aaj ka usage
GET /movies?q=&year=&quality=&language=&page=&limit=
GET /movies/{id}
GET /stream/{id}              stream_url / download_url / watch_url   <- website mein play
GET /plans                    (bina key)
```
Errors: `401` key galat, `403` expired/revoked, `429` daily limit / burst (`Retry-After` header dekho), `404/410` movie nahi.
Website + docs + live player: `https://YOUR_DOMAIN/site`

Apni website mein play:
```js
const r = await fetch('https://YOUR_DOMAIN/api/v1/stream/MOVIE_ID', {headers:{'X-API-Key':KEY}});
document.querySelector('video').src = (await r.json()).stream_url;
```
> Public website par key browser code mein dikhti hai. Behtar hai ki apne server se API call karo.
> Browser mein MP4 sabse achha chalta hai; MKV/HEVC kuch browsers mein nahi chalta (watch page / VLC use karo).

## 7. Kya hataya gaya
"Earn Money" button, uske 3 info pages, `/shortlink`, `/shortlink_info`, `/setshortlinkon`, `/setshortlinkoff` commands
aur unke help text. (Internal shortener/verification code jo file delivery mein use hota hai, wo nahi chheda.)

## 8. Test
`python3 test_api_system.py` – DB/keys/plans/payment-claim/search/cache ke offline tests (MongoDB ki zaroorat nahi).
`python3 test_api_http.py` – HTTP level (auth, burst, headers); `pip install -r requirements.txt` ke baad chalao.

Saare environment variables: `ENV_VARIABLES.md` aur `.env.example`.
