# Fixes applied
1. info.py: hard-coded bot token, API hash, MongoDB URIs and shortener key removed — set them as environment variables. Bot now stops with a clear message if required ones are missing. **Rotate the old token / DB password / API key — they were public.**
2. info.py: all `bool(environ.get(...))` flags replaced with `is_enabled(...)` so "False"/"0" really mean off. PUBLIC_FILE_STORE default fixed to False.
3. plugins/index.py: Accept/Reject buttons now check the person pressing (must be in ADMINS); malformed callbacks rejected.
4. plugins/index.py: Cancel no longer gets overwritten by "Successfully saved".
5. plugins/index.py: forwarded message without channel no longer crashes; /setskip handles extra spaces.
6. database/Imdbposter.py: Pillow LANCZOS fix + RGB conversion (transparent posters no longer crash JPEG save).
7. database/ia_filterdb.py: send_msg errors are now logged instead of silently ignored.

Not changed (need your decision): branded-archive pipeline wiring, double plugin loading in bot.py, dependency pinning.

## Round 2
8. Movie delivery (util/cover_send.py): user ko movie bhejte waqt branded TMDB cover lagta hai, aur user ko progress bar dikhta hai: Preparing → Creating branded cover → Sending; bhejne ke baad bar khud delete ho jata hai.
9. bot.py: plugins ab sirf ek baar load hote hain (Pyrogram ka loader); manual double loading hata di.
10. requirements.txt: saare packages fixed versions par pin (cinemagoer ek fixed commit par).

## Round 3
11. Must-join: set FORCE_SUB_CHANNELS="-100111:normal -100222:request". "request" chats: user just sends a join request, bot records it (never approves) and gives the movie. Normal chats still need real membership. Works on /start, Try Again and inline.
12. Force-sub check no longer depends on per-user settings (it was silently skipped before).
13. Search result: single TMDB poster + spoiler + buttons, caption kept under 1024 chars, auto-delete after 7 min (DELETE_TIME=420) in background; user msg deleted only in groups.
14. /start message (PM + group) auto-deletes after 10 min (START_DELETE_TIME=600).
15. TMDB title match more forgiving ("Pushpa 2" -> "Pushpa 2: The Rule").

## Round 4 – API key shop
16. "Earn Money" button/pages/commands removed; "🔑 Buy API Key" added (start menu + /buyapi + deep link `?start=buyapi`).
17. New: database/api_db.py (api_movies / api_keys / api_orders), plugins/api_plans.py (shop, owner commands, watchers),
    plugins/api_routes.py (/api/v1/*, /site), util/payment_gateway.py, template/api_site.html. See SETUP_API.md.

## Round 5 – API key upgrade (security + speed)
18. Key format ab `SHIV` + 32 random + `MOVIE` (41 chars). Purani `...beta` keys optional chalti hain (`API_ACCEPT_LEGACY_KEYS`).
19. Security: brute-force IP block, per-key burst limit, `?api_key=` default OFF, CORS allow-list, security headers, strict input validation, one-key-per-user unique index.
20. Speed: valid-key RAM cache, daily counter 1 atomic call, indexed prefix search (`tokens`), search RAM cache, gzip.
21. Naye tests: key format, cache invalidation, daily reset, prefix search, HTTP tests (`test_api_http.py`).

## Round 6
22. Key format badla: `SHIV` + 15 random (digits, `-`, `_`) + `MOVIE` (24 chars). Purani lambi keys optional chalti hain.
23. IP brute-force block hata diya (`API_BAD_KEY_LIMIT/WINDOW/API_TRUST_PROXY` hataye). Burst limit aur daily limit rahe.
24. Sales post screenshot style: 'New API Purchase!' (ID hidden) + footer links + `• Buy Now •` button -> t.me/Movie_box_xbot. Owner ko detailed PM alag.
