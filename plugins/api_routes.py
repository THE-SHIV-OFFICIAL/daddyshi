"""
Public Movie API  (/api/v1/*)  +  docs/demo website (/site).

Auth     : header  X-API-Key: <key>   |   Authorization: Bearer <key>   |   ?api_key=<key>
Public   : /api/v1  /api/v1/plans  /site
Protected: /api/v1/me  /api/v1/movies  /api/v1/movies/{id}  /api/v1/stream/{id}
"""
import asyncio
import logging
import os
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta
from urllib.parse import quote_plus

from aiohttp import web

from database.api_db import api_db, utcnow
from info import (API_PLANS, API_PUBLIC_URL, LOG_CHANNEL, API_ALLOW_QUERY_KEY, API_ALLOWED_ORIGINS,
                  API_BURST_PER_SEC)
from util.api_utils import human_size

logger = logging.getLogger(__name__)
api_routes = web.RouteTableDef()

_SITE_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'template', 'api_site.html')
_stream_locks = {}
_MID_RE = __import__('re').compile(r'^[0-9a-f]{16}$')


# ------------------------------------------------------------------ helpers
class ApiError(Exception):
    def __init__(self, response):
        self.response = response


def _json(data, status=200, headers=None):
    return web.json_response(data, status=status, headers=headers)


def _error(status, code, message, headers=None):
    return _json({'success': False, 'error': {'code': code, 'message': message}}, status, headers)


def _iso(dt):
    return dt.replace(microsecond=0).isoformat() + 'Z' if dt else None


def _extract_key(request):
    auth = request.headers.get('Authorization', '')
    if auth.lower().startswith('bearer '):
        return auth[7:].strip()
    key = request.headers.get('X-API-Key') or (request.query.get('api_key') if API_ALLOW_QUERY_KEY else '')
    return (key or '').strip()


# ---- in-RAM limiter (no DB hit) ----
_bursts = defaultdict(deque)         # key -> timestamps of last second


def _burst_exceeded(key_id):
    q, now = _bursts[key_id], time.monotonic()
    while q and now - q[0] > 1.0:
        q.popleft()
    if len(q) >= API_BURST_PER_SEC:
        return True
    q.append(now)
    if len(_bursts) > 20000:
        _bursts.clear()
    return False


def _seconds_to_midnight_utc():
    now = utcnow()
    return int((datetime(now.year, now.month, now.day) + timedelta(days=1) - now).total_seconds())


async def _authenticate(request):
    """Returns (key_doc, rate_headers, used_today) or raises ApiError carrying a ready JSON response."""
    raw = _extract_key(request)
    if not raw:
        raise ApiError(_error(401, 'missing_api_key', 'API key do: header "X-API-Key" ya "Authorization: Bearer <key>".'))
    doc, err = await api_db.verify_key(raw)
    if err == 'invalid':
        raise ApiError(_error(401, 'invalid_api_key', 'Ye API key galat hai.'))
    if err == 'revoked':
        raise ApiError(_error(403, 'key_revoked', 'Ye API key band kar di gayi hai. Bot se contact karo.'))
    if err == 'expired':
        raise ApiError(_error(403, 'key_expired', 'API key ki validity khatam ho gayi. Bot mein /buyapi se renew karo.'))
    if _burst_exceeded(doc['_id']):
        raise ApiError(_error(429, 'slow_down', f'Ek second mein max {API_BURST_PER_SEC} requests. Thoda ruko.',
                              {'Retry-After': '1'}))
    allowed, used = await api_db.hit(doc)
    headers = {'X-RateLimit-Limit': str(doc['daily_limit']),
               'X-RateLimit-Remaining': str(max(doc['daily_limit'] - used, 0))}
    if not allowed:
        headers['Retry-After'] = str(_seconds_to_midnight_utc())
        raise ApiError(_error(429, 'rate_limited', f"Aaj ki limit ({doc['daily_limit']:,} requests) khatam. "
                                                   'UTC midnight ko reset hogi ya plan upgrade karo.', headers))
    return doc, headers, used


def protected(handler):
    """Key check + daily limit, phir handler(request, key_doc, rate_headers, used_today)."""
    async def wrapper(request):
        try:
            doc, headers, used = await _authenticate(request)
            return await handler(request, doc, headers, used)
        except ApiError as e:
            return e.response
    return wrapper


def _movie_json(m, full=False):
    out = {
        'id': m['_id'],
        'name': m.get('name'),
        'year': m.get('year'),
        'quality': m.get('quality'),
        'languages': m.get('languages') or [],
        'size': m.get('file_size', 0),
        'size_text': human_size(m.get('file_size', 0)),
        'type': m.get('file_type'),
    }
    if full:
        out['file_name'] = m.get('file_name')
        out['mime_type'] = m.get('mime_type')
        out['added_at'] = _iso(m.get('added_at'))
    return out


def _int(value, default, lo, hi):
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


# --------------------------------------------------------------------- CORS
@web.middleware
async def cors_middleware(request, handler):
    """CORS allow-list + security headers + gzip for /api/*  (name kept: plugins/__init__.py imports it)."""
    is_api = request.path.startswith('/api/')
    if is_api and request.method == 'OPTIONS':
        resp = web.Response(status=204)
    else:
        try:
            resp = await handler(request)
        except web.HTTPException as e:
            if not is_api:
                raise
            resp = _error(e.status, 'http_error', e.reason)
    if is_api:
        origin = request.headers.get('Origin', '').rstrip('/')
        if '*' in API_ALLOWED_ORIGINS:
            resp.headers['Access-Control-Allow-Origin'] = '*'
        elif origin and origin in API_ALLOWED_ORIGINS:
            resp.headers['Access-Control-Allow-Origin'] = origin
            resp.headers['Vary'] = 'Origin'
        resp.headers['Access-Control-Allow-Headers'] = 'Authorization, X-API-Key, Content-Type'
        resp.headers['Access-Control-Allow-Methods'] = 'GET, OPTIONS'
        resp.headers['Access-Control-Max-Age'] = '86400'
        resp.headers['Access-Control-Expose-Headers'] = 'X-RateLimit-Limit, X-RateLimit-Remaining, Retry-After'
        resp.headers['Cache-Control'] = 'no-store'
        resp.headers['X-Content-Type-Options'] = 'nosniff'
        resp.headers['Referrer-Policy'] = 'no-referrer'
        resp.headers['X-Frame-Options'] = 'DENY'
        try:
            if 'gzip' in request.headers.get('Accept-Encoding', '') and resp.body and len(resp.body) > 512:
                resp.enable_compression()
        except Exception:
            pass
    elif request.path.startswith('/site'):
        resp.headers['X-Content-Type-Options'] = 'nosniff'
        resp.headers['Referrer-Policy'] = 'no-referrer'
    return resp


# ------------------------------------------------------------ public routes
@api_routes.get('/api/v1')
@api_routes.get('/api/v1/')
async def api_index(request):
    return _json({
        'success': True, 'name': 'Movie API', 'version': 'v1', 'docs': f'{API_PUBLIC_URL}site',
        'auth': 'X-API-Key header',
        'endpoints': {
            'GET /api/v1/me': 'key info + aaj ka usage',
            'GET /api/v1/movies?q=&year=&quality=&language=&page=&limit=': 'search / list movies (name, year, id)',
            'GET /api/v1/movies/{id}': 'single movie',
            'GET /api/v1/stream/{id}': 'play / download links',
            'GET /api/v1/plans': 'plans & prices (no key needed)',
        }})


@api_routes.get('/api/v1/plans')
async def api_plans(request):
    from utils import temp
    bot = getattr(temp, 'U_NAME', None)
    return _json({'success': True, 'currency': 'INR',
                  'buy_url': f'https://t.me/{bot}?start=buyapi' if bot else None,
                  'plans': [{'id': k, 'name': v['name'], 'price': v['price'], 'months': v['months'],
                             'days': v['days'], 'daily_limit': v['daily_limit']} for k, v in API_PLANS.items()]})


@api_routes.get('/site')
@api_routes.get('/site/')
@api_routes.get('/api/docs')
async def site_page(request):
    try:
        with open(_SITE_FILE, encoding='utf-8') as f:
            html = f.read()
    except OSError:
        return web.Response(status=404, text='site template missing')
    return web.Response(text=html, content_type='text/html')


# --------------------------------------------------------- protected routes
@api_routes.get('/api/v1/me')
@protected
async def api_me(request, doc, headers, used):
    p = API_PLANS.get(doc['plan'], {})
    return _json({'success': True, 'plan': doc['plan'], 'plan_name': p.get('name'), 'status': doc['status'],
                  'expires_at': _iso(doc['expires_at']), 'daily_limit': doc['daily_limit'],
                  'used_today': used, 'total_requests': doc.get('total_requests', 0) + 1},
                 headers=headers)


@api_routes.get('/api/v1/movies')
@protected
async def api_movies(request, doc, headers, used):
    q = request.query
    page = _int(q.get('page'), 1, 1, 100000)
    limit = _int(q.get('limit'), 20, 1, 50)
    year = q.get('year') if (q.get('year') or '').isdigit() and len(q.get('year')) == 4 else None
    items, total = await api_db.search_movies(q=(q.get('q') or q.get('search') or '')[:80], year=year,
                                              quality=(q.get('quality') or '')[:10] or None, language=(q.get('language') or '')[:20] or None,
                                              page=page, limit=limit)
    return _json({'success': True, 'page': page, 'limit': limit, 'total': total,
                  'total_pages': (total + limit - 1) // limit, 'results': [_movie_json(m) for m in items]},
                 headers=headers)


@api_routes.get('/api/v1/movies/{id}')
@protected
async def api_movie(request, doc, headers, used):
    mid = request.match_info['id']
    m = await api_db.get_movie(mid) if _MID_RE.match(mid) else None
    if not m:
        return _error(404, 'movie_not_found', 'Is id ki movie nahi mili.', headers)
    return _json({'success': True, 'movie': _movie_json(m, full=True)}, headers=headers)


async def _ensure_stream_message(movie, refresh=False):
    """Movie ko LOG_CHANNEL mein cache karke stream hash/msg id deta hai (ek baar, phir reuse)."""
    from ftmbotzx_botz import FtmbotzxBot
    from util.file_properties import get_hash, get_name
    mid = movie['_id']
    if movie.get('stream_msg_id') and not refresh:
        return movie['stream_msg_id'], movie['stream_hash'], movie['stream_name']
    lock = _stream_locks.setdefault(mid, asyncio.Lock())
    async with lock:
        fresh = await api_db.get_movie(mid)
        if fresh and fresh.get('stream_msg_id') and not refresh:
            return fresh['stream_msg_id'], fresh['stream_hash'], fresh['stream_name']
        msg = await FtmbotzxBot.send_cached_media(chat_id=LOG_CHANNEL, file_id=movie['file_id'])
        name, secure_hash = get_name(msg) or movie.get('file_name') or 'movie', get_hash(msg)
        await api_db.set_stream(mid, msg.id, secure_hash, name)
        return msg.id, secure_hash, name


@api_routes.get('/api/v1/stream/{id}')
@protected
async def api_stream(request, doc, headers, used):
    mid = request.match_info['id']
    m = await api_db.get_movie(mid) if _MID_RE.match(mid) else None
    if not m:
        return _error(404, 'movie_not_found', 'Is id ki movie nahi mili.', headers)
    try:
        msg_id, secure_hash, name = await _ensure_stream_message(m, refresh=request.query.get('refresh') == '1')
    except Exception as e:
        logger.exception('stream link failed for %s', m['_id'])
        if 'FILE_REFERENCE' in str(e) or 'MEDIA_EMPTY' in str(e):
            await api_db.delete_movie(m['file_id'])
            return _error(410, 'file_gone', 'Ye file ab available nahi hai.', headers)
        return _error(502, 'stream_unavailable', 'Stream link abhi nahi ban paya, thodi der baad try karo.', headers)
    safe = quote_plus(name)
    stream = f'{API_PUBLIC_URL}{msg_id}/{safe}?hash={secure_hash}'
    return _json({'success': True, 'id': m['_id'], 'name': m.get('name'), 'year': m.get('year'),
                  'mime_type': m.get('mime_type'),
                  'watch_url': f'{API_PUBLIC_URL}watch/{msg_id}/{safe}?hash={secure_hash}',
                  'stream_url': stream, 'download_url': stream}, headers=headers)


@api_routes.get('/api/{tail:.*}')
async def api_not_found(request):
    return _error(404, 'not_found', 'Ye endpoint nahi hai. Docs: ' + API_PUBLIC_URL + 'site')
