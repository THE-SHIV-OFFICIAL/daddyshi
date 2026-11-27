"""MongoDB layer for the Movie API: movies (name/year/id), API keys and payment orders."""
import logging
import re
import time
from collections import OrderedDict
from datetime import datetime, timedelta

import motor.motor_asyncio
from pymongo import UpdateOne

from info import (DATABASE_URI, DATABASE_NAME, API_PLANS, API_ACCEPT_LEGACY_KEYS,
                  API_KEY_CACHE_TTL, API_SEARCH_CACHE_TTL)
from util.api_utils import movie_doc, hash_key, movie_id_for, generate_key, key_hint, key_format_ok

logger = logging.getLogger(__name__)


def utcnow():
    return datetime.utcnow()


class TTLCache:
    """Tiny in-RAM cache (bounded + expiring). Keeps hot API calls off MongoDB."""
    def __init__(self, ttl, maxsize=1024):
        self.ttl, self.maxsize, self._d = ttl, maxsize, OrderedDict()

    def get(self, key):
        item = self._d.get(key)
        if not item:
            return None
        if item[0] < time.monotonic():
            self._d.pop(key, None)
            return None
        return item[1]

    def set(self, key, value):
        if self.ttl <= 0:
            return
        self._d[key] = (time.monotonic() + self.ttl, value)
        self._d.move_to_end(key)
        while len(self._d) > self.maxsize:
            self._d.popitem(last=False)

    def pop(self, key):
        self._d.pop(key, None)

    def clear(self):
        self._d.clear()


class ApiDB:
    def __init__(self, uri, database_name):
        self._client = motor.motor_asyncio.AsyncIOMotorClient(uri)
        self.db = self._client[database_name]
        self.movies = self.db['api_movies']
        self.keys = self.db['api_keys']
        self.orders = self.db['api_orders']
        self._key_cache = TTLCache(API_KEY_CACHE_TTL, 4096)      # key hash -> key doc (valid keys only)
        self._search_cache = TTLCache(API_SEARCH_CACHE_TTL, 512)  # query -> (items, total)

    async def ensure_indexes(self):
        await self.movies.create_index('file_id', unique=True)
        await self.movies.create_index('name_lc')
        await self.movies.create_index('tokens')            # fast prefix search
        await self.movies.create_index('year')
        await self.movies.create_index([('added_at', -1)])
        try:
            await self.keys.create_index('user_id', unique=True)  # one key per user, enforced by DB
        except Exception as e:  # old duplicate data -> fall back to normal index
            logger.warning('unique user_id index failed (%s); using normal index', e)
            await self.keys.create_index('user_id')
        await self.backfill_tokens()
        await self.keys.create_index('status')
        await self.orders.create_index('order_id', unique=True)
        await self.orders.create_index([('status', 1), ('created_at', 1)])

    async def backfill_tokens(self):
        """Old movie docs (before the search upgrade) get their `tokens` once, in batches."""
        from util.api_utils import name_tokens
        ops, n = [], 0
        async for d in self.movies.find({'tokens': {'$exists': False}}, {'name': 1}):
            ops.append(UpdateOne({'_id': d['_id']}, {'$set': {'tokens': name_tokens(d.get('name'))}}))
            if len(ops) >= 500:
                await self.movies.bulk_write(ops, ordered=False); n += len(ops); ops = []
        if ops:
            await self.movies.bulk_write(ops, ordered=False); n += len(ops)
        if n:
            logger.info('API: tokens backfilled for %s movies', n)

    # ------------------------------------------------------------------ movies
    async def upsert_movie(self, file_id, file_name, caption=None, file_size=0, file_type=None, mime_type=None):
        doc = movie_doc(file_id, file_name, caption, file_size, file_type, mime_type)
        mid = doc.pop('_id')
        doc['updated_at'] = utcnow()
        await self.movies.update_one(
            {'_id': mid},
            {'$set': doc, '$setOnInsert': {'added_at': utcnow()}},
            upsert=True,
        )
        self._search_cache.clear()
        return mid

    async def upsert_from_file(self, file):
        """`file` = umongo Media document right after commit()."""
        return await self.upsert_movie(file.file_id, file.file_name, file.caption,
                                       file.file_size, file.file_type, file.mime_type)

    async def delete_movie(self, file_id):
        self._search_cache.clear()
        return (await self.movies.delete_one({'file_id': file_id})).deleted_count

    async def get_movie(self, mid):
        return await self.movies.find_one({'_id': mid})

    async def search_movies(self, q=None, year=None, quality=None, language=None, page=1, limit=20):
        ck = (q or '').casefold().strip(), year, (quality or '').lower(), (language or '').lower(), page, limit
        hit = self._search_cache.get(ck)
        if hit:
            return hit
        flt = {}
        if q:
            tokens = [t for t in re.findall(r'[^\W_]+', q.casefold()) if t]
            if tokens:
                # anchored prefix regex on the indexed `tokens` array -> uses the index (fast)
                flt['$and'] = [{'tokens': {'$regex': '^' + re.escape(t)}} for t in tokens[:6]]
        if year:
            flt['year'] = int(year)
        if quality:
            flt['quality'] = quality.lower()
        if language:
            flt['languages'] = {'$regex': '^' + re.escape(language) + '$', '$options': 'i'}
        total = await self.movies.count_documents(flt)
        cur = self.movies.find(flt, {'file_id': 0}).sort([('added_at', -1)]).skip((page - 1) * limit).limit(limit)
        result = (await cur.to_list(length=limit), total)
        self._search_cache.set(ck, result)
        return result

    async def set_stream(self, mid, msg_id, secure_hash, name):
        await self.movies.update_one({'_id': mid}, {'$set': {
            'stream_msg_id': msg_id, 'stream_hash': secure_hash, 'stream_name': name}})

    async def sync_movies(self, *media_models, progress=None):
        """Backfill every Media/Media2 file into api_movies and drop orphans. Returns (upserted, removed)."""
        seen, ops, upserted = set(), [], 0
        for model in media_models:
            async for d in model.collection.find({}):
                fid = d['_id']
                if fid in seen:
                    continue
                seen.add(fid)
                doc = movie_doc(fid, d.get('file_name'), d.get('caption'), d.get('file_size'),
                                d.get('file_type'), d.get('mime_type'))
                mid = doc.pop('_id')
                doc['updated_at'] = utcnow()
                ops.append(UpdateOne({'_id': mid}, {'$set': doc, '$setOnInsert': {'added_at': utcnow()}}, upsert=True))
                if len(ops) >= 500:
                    await self.movies.bulk_write(ops, ordered=False)
                    upserted += len(ops)
                    ops = []
                    if progress:
                        await progress(upserted)
        if ops:
            await self.movies.bulk_write(ops, ordered=False)
            upserted += len(ops)
        self._search_cache.clear()
        removed = 0
        orphan_ids = []
        async for d in self.movies.find({}, {'file_id': 1}):
            if d['file_id'] not in seen:
                orphan_ids.append(d['_id'])
        for i in range(0, len(orphan_ids), 1000):
            removed += (await self.movies.delete_many({'_id': {'$in': orphan_ids[i:i + 1000]}})).deleted_count
        return upserted, removed

    # -------------------------------------------------------------------- keys
    async def grant(self, user_id, plan_key, days=None, username=None, granted_by='purchase', order_id=None):
        """Create a key (or extend the active one). Returns (raw_key|None, key_doc, is_renewal)."""
        plan = API_PLANS[plan_key]
        days = int(days or plan['days'])
        now = utcnow()
        old = await self.keys.find_one({'user_id': user_id})
        if old and old.get('status') == 'active' and old['expires_at'] > now:
            new_exp = old['expires_at'] + timedelta(days=days)
            upd = {'plan': plan_key, 'expires_at': new_exp, 'daily_limit': plan['daily_limit'],
                   'username': username or old.get('username'), 'expiry_notified': False}
            await self.keys.update_one({'_id': old['_id']}, {'$set': upd})
            old.update(upd)
            self._key_cache.clear()
            return None, old, True
        raw = await self._unique_key()
        doc = {
            '_id': hash_key(raw), 'user_id': user_id, 'username': username, 'plan': plan_key,
            'daily_limit': plan['daily_limit'], 'status': 'active', 'created_at': now,
            'expires_at': now + timedelta(days=days), 'hint': key_hint(raw), 'usage_date': None,
            'usage_count': 0, 'total_requests': 0, 'granted_by': granted_by, 'order_id': order_id,
            'expiry_notified': False,
        }
        await self.keys.delete_many({'user_id': user_id})
        await self.keys.insert_one(doc)
        self._key_cache.clear()
        return raw, doc, False

    async def _unique_key(self):
        """Every user gets a different key: regenerate if (astronomically unlikely) already used."""
        while True:
            raw = generate_key()
            if not await self.keys.find_one({'_id': hash_key(raw)}):
                return raw

    async def regenerate(self, user_id):
        old = await self.keys.find_one({'user_id': user_id, 'status': 'active'})
        if not old or old['expires_at'] <= utcnow():
            return None
        raw = await self._unique_key()
        new = dict(old)
        new['_id'] = hash_key(raw)
        new['hint'] = key_hint(raw)
        await self.keys.delete_one({'_id': old['_id']})
        await self.keys.insert_one(new)
        self._key_cache.clear()
        return raw

    async def get_by_user(self, user_id):
        return await self.keys.find_one({'user_id': user_id})

    async def verify_key(self, raw):
        """-> (doc, error_code). error_code in (None, 'invalid', 'revoked', 'expired').
        Wrong-shape keys are rejected before touching MongoDB; valid keys are cached a few seconds."""
        if not key_format_ok(raw, API_ACCEPT_LEGACY_KEYS):
            return None, 'invalid'
        h = hash_key(raw)
        doc = self._key_cache.get(h)
        if doc is None:
            doc = await self.keys.find_one({'_id': h})
            if not doc:
                return None, 'invalid'
            if doc['status'] == 'active' and doc['expires_at'] > utcnow():
                self._key_cache.set(h, doc)
        if doc['status'] == 'revoked':
            self._key_cache.pop(h)
            return doc, 'revoked'
        if doc['expires_at'] <= utcnow():
            self._key_cache.pop(h)
            return doc, 'expired'
        return doc, None

    async def hit(self, doc):
        """Count one request against the daily limit with ONE atomic DB call in the normal case.
        -> (allowed, used_today)"""
        today = utcnow().strftime('%Y-%m-%d')
        limit = doc['daily_limit']
        after = {'return_document': True}
        try:
            from pymongo import ReturnDocument
            after = {'return_document': ReturnDocument.AFTER}
        except Exception:
            pass
        r = await self.keys.find_one_and_update(
            {'_id': doc['_id'], 'usage_date': today, 'usage_count': {'$lt': limit}},
            {'$inc': {'usage_count': 1, 'total_requests': 1}}, **after)
        if r:
            return True, r.get('usage_count', 1)
        # first request of a new day -> reset counter
        r = await self.keys.find_one_and_update(
            {'_id': doc['_id'], 'usage_date': {'$ne': today}},
            {'$set': {'usage_date': today, 'usage_count': 1}, '$inc': {'total_requests': 1}}, **after)
        if r:
            return True, 1
        return False, limit

    async def revoke(self, user_id, reason='owner'):
        res = await self.keys.update_many({'user_id': user_id},
                                          {'$set': {'status': 'revoked', 'revoked_at': utcnow(), 'revoke_reason': reason}})
        self._key_cache.clear()
        return res.modified_count

    async def pop_expired(self):
        """Active keys whose time ran out and whose user is not yet notified."""
        cur = self.keys.find({'status': 'active', 'expires_at': {'$lte': utcnow()}, 'expiry_notified': {'$ne': True}})
        docs = await cur.to_list(length=200)
        for d in docs:
            await self.keys.update_one({'_id': d['_id']}, {'$set': {'expiry_notified': True}})
        return docs

    async def list_keys(self, page=1, per_page=10):
        total = await self.keys.count_documents({})
        cur = self.keys.find({}).sort('created_at', -1).skip((page - 1) * per_page).limit(per_page)
        return await cur.to_list(length=per_page), total

    # ------------------------------------------------------------------ orders
    async def create_order(self, **fields):
        fields.update({'status': 'PENDING', 'created_at': utcnow()})
        await self.orders.insert_one(fields)
        return fields

    async def get_order(self, order_id):
        return await self.orders.find_one({'order_id': order_id})

    async def claim_paid(self, order_id):
        """Atomically flip PENDING -> PAID. Only ONE caller ever gets the order back (no double key)."""
        return await self.orders.find_one_and_update(
            {'order_id': order_id, 'status': 'PENDING'},
            {'$set': {'status': 'PAID', 'paid_at': utcnow()}})

    async def set_order(self, order_id, **fields):
        await self.orders.update_one({'order_id': order_id}, {'$set': fields})

    async def close_if_pending(self, order_id, status):
        return await self.orders.find_one_and_update(
            {'order_id': order_id, 'status': 'PENDING'}, {'$set': {'status': status, 'closed_at': utcnow()}})

    async def pending_orders(self, max_age_seconds):
        since = utcnow() - timedelta(seconds=max_age_seconds)
        return await self.orders.find({'status': 'PENDING', 'created_at': {'$gte': since}}).to_list(length=200)

    async def stale_orders(self, max_age_seconds):
        since = utcnow() - timedelta(seconds=max_age_seconds)
        return await self.orders.find({'status': 'PENDING', 'created_at': {'$lt': since}}).to_list(length=200)

    async def sales_summary(self):
        pipe = [{'$match': {'status': {'$in': ['PAID', 'PAID_UNFULFILLED']}}},
                {'$group': {'_id': '$plan', 'count': {'$sum': 1}, 'amount': {'$sum': '$pay_amount'}}}]
        return await self.orders.aggregate(pipe).to_list(length=10)

    async def recent_sales(self, n=10):
        cur = self.orders.find({'status': {'$in': ['PAID', 'PAID_UNFULFILLED']}}).sort('paid_at', -1).limit(n)
        return await cur.to_list(length=n)

    async def counts(self):
        now = utcnow()
        return {
            'movies': await self.movies.estimated_document_count(),
            'keys_active': await self.keys.count_documents({'status': 'active', 'expires_at': {'$gt': now}}),
            'keys_total': await self.keys.count_documents({}),
        }


api_db = ApiDB(DATABASE_URI, DATABASE_NAME)


async def api_drop(file_id):
    """Call after a file is deleted from Media/Media2 so the API stops listing it (never raises)."""
    try:
        await api_db.delete_movie(file_id)
    except Exception as e:
        logger.warning('api_drop failed for %s: %s', file_id, e)
