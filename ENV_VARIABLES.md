# Saare Environment Variables

**Z = Zaroori (bina iske bot start nahi hoga)**, baaki optional (default diya hai).

## 1. Bot / Telegram
| Variable | Default | Kaam |
|---|---|---|
| `API_ID` **Z** | – | my.telegram.org se |
| `API_HASH` **Z** | – | my.telegram.org se |
| `BOT_TOKEN` **Z** | – | @BotFather se |
| `SESSION` | Media_search | Pyrogram session naam |
| `SESSION_NAME` | BETABBOTS | bot session naam |
| `name` | BETABOT | bot naam |
| `USERBOT_SESSION` | – | auto-index userbot ka string session |
| `WORKERS` | 4 | Pyrogram workers |
| `SLEEP_THRESHOLD` | 60 | FloodWait auto-sleep seconds |

## 2. Database
| Variable | Default | Kaam |
|---|---|---|
| `DATABASE_URI` **Z** | – | MongoDB URI |
| `DATABASE_URI2` | = DATABASE_URI | doosra MongoDB (storage bharne par) |
| `DATABASE_NAME` | shiv | DB naam |
| `COLLECTION_NAME` | meher | files collection |

## 3. Admin / Channels
| Variable | Default | Kaam |
|---|---|---|
| `ADMINS` | (code mein) | admin ids, space se alag |
| `OWNERID` | (code mein) | owner id (API owner commands) |
| `AUTH_USERS` | – | allowed users |
| `CHANNELS` | (code mein) | index hone wale channels |
| `LOG_CHANNEL` | (code mein) | log + stream cache channel (bot admin) |
| `BIN_CHANNEL` | (code mein) | bin channel |
| `SALES_LOG_CHANNEL` | = LOG_CHANNEL | har API sale ki detail yahan |
| `UPDATE_CHANNEL` | (code mein) | movie update channel id |
| `UPDATE_CHANNEL_LNK` | – | uska link |
| `DELETE_CHANNELS` | (code mein) | auto-delete channels |
| `SUPPORT_CHAT_ID` | (code mein) | support group id |
| `REQST_CHANNEL_ID` | (code mein) | request channel id |
| `AUTH_CHANNEL` | (code mein) | force-sub channel |
| `AUTH_GROUP` | (code mein) | allowed group |
| `MULTI_FSUB` | (code mein) | extra force-sub list |
| `FORCE_SUB_CHANNELS` | (code mein) | `id:normal id:request` format |
| `FILE_STORE_CHANNEL` | (code mein) | file store channels |
| `INDEX_REQ_CHANNEL` | = LOG_CHANNEL | index request channel |

## 4. Links / Text
`GRP_LNK`, `CHNL_LNK`, `OWNER_LNK`, `SUPPORT_CHAT`, `MSG_ALRT`, `TUTORIAL`, `HOW_TO_VERIFY`, `CUSTOM_FILE_CAPTION`, `BATCH_FILE_CAPTION`, `IMDB_TEMPLATE`, `IMDBSEARCH_TEMPLATE`

## 5. Images
`PICS`, `DEFAULT_PIC`, `NOR_IMG`, `MELCOW_VID`, `SPELL_IMG`, `FSUB_PICS`

## 6. Features on/off (True/False)
`USE_CAPTION_FILTER`, `IMDB`, `TMDB_POSTER`, `POSTER_SPOILER`, `FTMBOTZX_MOVIE_UPDATE_NOTIFICATION`, `FTMBOTZX_IMAGE_FETCH`, `VERIFY`, `IS_SHORTLINK`, `IS_TUTORIAL`, `NO_RESULTS_MSG`, `MAX_BTN`, `P_TTI_SHOW_OFF`, `AUTO_FFILTER`, `AUTO_DELETE`, `AUTO_DELETE_ENABLED`, `SINGLE_BUTTON`, `LONG_IMDB_DESCRIPTION`, `SPELL_CHECK_REPLY`, `MELCOW_NEW_USERS`, `PROTECT_CONTENT`, `PUBLIC_FILE_STORE`, `PM_SEARCH`, `EMOJI_MODE`, `FTM_GAMMA_MODE`, `STREAM_MODE`, `BRANDING_ENABLED`

## 7. Numbers / timers
| Variable | Default |
|---|---|
| `CACHE_TIME` | 300 |
| `DELETE_TIME` | 420 (search result auto-delete) |
| `START_DELETE_TIME` | 600 |
| `FTMBOTZX_VERIFY_EXPIRE` | 48 (hours) |
| `PING_INTERVAL` | 1200 |
| `MAX_B_TN` | 8 |
| `MAX_LIST_ELM` | – |
| `SKIP` | 2 |

## 8. Shortener / Verification / TMDB / Branding
`SHORTLINK_URL`, `SHORTLINK_API`, `FTMBOTZX_VERIFIED_LOG`, `TMDB_API_KEY`, `BRANDING_TOP_TEXT`, `BRANDING_WATERMARK`, `WATERMARK_ALIASES`

## 9. Server / Hosting
| Variable | Default | Kaam |
|---|---|---|
| `FQDN` | = WEB_SERVER_BIND_ADDRESS | **Bot ka public domain**, bina `https://` aur `/` ke (jaise `mybot.koyeb.app`). API aur stream links isi se bante hain |
| `WEB_SERVER_BIND_ADDRESS` | shivamtv.koyeb.app | Sirf FQDN ka backup. FQDN set hai to ye chhod sakte ho. Server khud `0.0.0.0:PORT` par chalta hai |
| `PORT` | 8080 | web port |
| `NO_PORT` | False | port URL mein na dikhao |
| `HAS_SSL` | True | https |
| `APP_NAME`, `DYNO` | – | Heroku |
| `MULTI_TOKEN1, 2, …` | – | extra stream bots |

## 10. API key shop (naye)
| Variable | Default | Kaam |
|---|---|---|
| `PAYMENT_API_KEY` **Z (shop ke liye)** | – | gateway dashboard se |
| `PAYMENT_CUSTOMER_EMAIL` | – | gateway receipts email |
| `PAYMENT_BASE_URL` | betapaymentgateway.up.railway.app | gateway URL |
| `PAYMENT_ORDER_TTL` | 900 | payment time (sec) |
| `BETA_PLAN_PRICE` | 50 | ₹ |
| `BUSINESS_PLAN_PRICE` | 110 | ₹ |
| `BETA_DAILY_LIMIT` | 2000 | requests/din |
| `BUSINESS_DAILY_LIMIT` | 20000 | requests/din |

## 10b. Sales post (naye)
| Variable | Default | Kaam |
|---|---|---|
| `SALES_LOG_CHANNEL` | = LOG_CHANNEL | jis channel mein sale post jaaye |
| `SALES_BOT_USERNAME` | Movie_box_xbot | Buy Now button ka link `t.me/<ye>` |
| `SALES_FOOTER` | `@Movie_box_xbot \|\| @BETABOT_HUB \|\| @betabot_support` | post ke neeche links |
| `SALES_BUTTON_TEXT` | `• Buy Now •` | button ka text |

## 11. API security / speed (naye)
| Variable | Default | Kaam |
|---|---|---|
| `API_ACCEPT_LEGACY_KEYS` | True | purani lambi (32 char) keys chalne do |
| `API_ALLOW_QUERY_KEY` | False | `?api_key=` allow (insecure) |
| `API_ALLOWED_ORIGINS` | `*` | CORS, comma se alag: `https://a.com,https://b.com` |
| `API_BURST_PER_SEC` | 10 | ek key, per second limit |
| `API_KEY_CACHE_TTL` | 20 | key cache sec (0 = off) |
| `API_SEARCH_CACHE_TTL` | 30 | search cache sec (0 = off) |
