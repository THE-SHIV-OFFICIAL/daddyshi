"""Offline tests for the API-key system (no MongoDB / network needed).

Run:  python3 test_api_system.py
Uses a tiny in-memory fake of Motor when the real packages are not installed.
"""
import asyncio, os, re, sys, types, unittest
from datetime import datetime, timedelta

os.environ.update({'API_ID': '1', 'API_HASH': 'x', 'BOT_TOKEN': 'x', 'DATABASE_URI': 'mongodb://x', 'PAYMENT_API_KEY': 'k'})
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


# ---------------------------------------------------------------- fake mongo
def _get(doc, path):
    return doc.get(path)


def _match(doc, flt):
    for k, cond in flt.items():
        if k == '$and':
            if not all(_match(doc, c) for c in cond):
                return False
            continue
        val = _get(doc, k)
        if isinstance(cond, dict) and any(x.startswith('$') for x in cond):
            for op, arg in cond.items():
                if op == '$ne' and not (val != arg): return False
                if op == '$lt' and not (val is not None and val < arg): return False
                if op == '$lte' and not (val is not None and val <= arg): return False
                if op == '$gt' and not (val is not None and val > arg): return False
                if op == '$gte' and not (val is not None and val >= arg): return False
                if op == '$in' and val not in arg: return False
                if op == '$exists' and (val is not None) != bool(arg): return False
                if op == '$regex':
                    flags = re.I if 'i' in cond.get('$options', '') else 0
                    items = val if isinstance(val, list) else [val]
                    if not any(isinstance(i, str) and re.search(arg, i, flags) for i in items): return False
        else:
            if isinstance(val, list) and not isinstance(cond, list):
                if cond not in val: return False
            elif val != cond:
                return False
    return True


class Cursor:
    def __init__(self, docs): self.docs = docs
    def sort(self, spec, d=None):
        if isinstance(spec, str): spec = [(spec, d or 1)]
        for k, direction in reversed(spec):
            self.docs.sort(key=lambda x: (x.get(k) is None, x.get(k)), reverse=direction == -1)
        return self
    def skip(self, n): self.docs = self.docs[n:]; return self
    def limit(self, n): self.docs = self.docs[:n]; return self
    async def to_list(self, length=None): return [dict(d) for d in self.docs[:length]]
    def __aiter__(self):
        self._it = iter([dict(d) for d in self.docs]); return self
    async def __anext__(self):
        try: return next(self._it)
        except StopIteration: raise StopAsyncIteration


class Res:
    def __init__(self, **kw): self.__dict__.update(kw)


class Col:
    def __init__(self): self.docs = []
    async def create_index(self, *a, **k): pass
    async def insert_one(self, d):
        d.setdefault('_id', len(self.docs) + 1); self.docs.append(dict(d)); return Res(inserted_id=d['_id'])
    async def find_one(self, flt, proj=None):
        for d in self.docs:
            if _match(d, flt): return dict(d)
    def find(self, flt=None, proj=None): return Cursor([d for d in self.docs if _match(d, flt or {})])
    async def count_documents(self, flt): return len([d for d in self.docs if _match(d, flt)])
    async def estimated_document_count(self): return len(self.docs)
    def _apply(self, d, upd):
        d.update(upd.get('$set', {}))
        for k, v in upd.get('$inc', {}).items(): d[k] = d.get(k, 0) + v
    async def update_one(self, flt, upd, upsert=False):
        for d in self.docs:
            if _match(d, flt):
                before = dict(d); self._apply(d, upd)
                return Res(matched_count=1, modified_count=int(before != d))
        if upsert:
            nd = {k: v for k, v in flt.items() if not isinstance(v, dict)}
            nd.update(upd.get('$setOnInsert', {})); self._apply(nd, upd); self.docs.append(nd)
            return Res(matched_count=0, modified_count=0)
        return Res(matched_count=0, modified_count=0)
    async def update_many(self, flt, upd):
        n = 0
        for d in self.docs:
            if _match(d, flt): self._apply(d, upd); n += 1
        return Res(modified_count=n)
    async def find_one_and_update(self, flt, upd, return_document=False):
        for d in self.docs:
            if _match(d, flt):
                old = dict(d); self._apply(d, upd); return dict(d) if return_document else old
    async def delete_one(self, flt):
        for i, d in enumerate(self.docs):
            if _match(d, flt): del self.docs[i]; return Res(deleted_count=1)
        return Res(deleted_count=0)
    async def delete_many(self, flt):
        keep = [d for d in self.docs if not _match(d, flt)]; n = len(self.docs) - len(keep); self.docs = keep
        return Res(deleted_count=n)
    async def bulk_write(self, ops, ordered=False):
        for op in ops: await self.update_one(op.f, op.u, upsert=True)
    def collection(self): return self


class FakeDB(dict):
    def __getitem__(self, k): return self.setdefault(k, Col())


class FakeClient:
    def __init__(self, *a, **k): self.dbs = {}
    def __getitem__(self, k): return self.dbs.setdefault(k, FakeDB())


class UpdateOne:
    def __init__(self, f, u, upsert=False): self.f, self.u = f, u


motor = types.ModuleType('motor'); motor_asyncio = types.ModuleType('motor.motor_asyncio')
motor_asyncio.AsyncIOMotorClient = FakeClient; motor.motor_asyncio = motor_asyncio
pymongo = types.ModuleType('pymongo'); pymongo.UpdateOne = UpdateOne
sys.modules.update({'motor': motor, 'motor.motor_asyncio': motor_asyncio, 'pymongo': pymongo})

from database.api_db import ApiDB  # noqa: E402
from util.api_utils import parse_movie, movie_id_for  # noqa: E402


def run(coro): return asyncio.get_event_loop().run_until_complete(coro)


class MediaStub:
    def __init__(self, rows): self.collection = Col(); self.collection.docs = rows


class ApiSystemTests(unittest.TestCase):
    def setUp(self): self.db = ApiDB('mongodb://x', 'test')

    def test_parse_name_year(self):
        self.assertEqual(parse_movie('Pushpa 2 The Rule 2024 Hindi 1080p WEB-DL x264 mkv')[:2], ('Pushpa 2 The Rule', 2024))
        self.assertEqual(parse_movie('Liger 2022 UNCUT 720p HDRip Hindi.mp4')[:3], ('Liger', 2022, '720p'))

    def test_movie_saved_with_name_year_id(self):
        mid = run(self.db.upsert_movie('FILEID1', 'Kalki 2898 AD 2024 Telugu 4K mkv', None, 100, 'video', 'video/x-matroska'))
        m = run(self.db.get_movie(mid))
        self.assertEqual((m['name'], m['year'], m['_id']), ('Kalki 2898 AD', 2024, movie_id_for('FILEID1')))
        run(self.db.upsert_movie('FILEID1', 'Kalki 2898 AD 2024 Telugu 4K mkv', None, 100, 'video', 'x'))
        self.assertEqual(run(self.db.movies.estimated_document_count()), 1)  # no duplicates

    def test_search_filters(self):
        for i, n in enumerate(['Pushpa 2024 1080p', 'Pushpa The Rise 2021 720p', 'Liger 2022 720p']):
            run(self.db.upsert_movie(f'F{i}', n, None, 1, 'video', 'video/mp4'))
        self.assertEqual(run(self.db.search_movies(q='pushpa'))[1], 2)
        self.assertEqual(run(self.db.search_movies(q='pushpa', year=2021))[1], 1)
        self.assertEqual(run(self.db.search_movies(quality='720p'))[1], 2)

    def test_grant_verify_and_limit(self):
        raw, doc, renewal = run(self.db.grant(1, 'beta', username='u'))
        self.assertFalse(renewal); self.assertTrue(raw.startswith('SHIV') and raw.endswith('MOVIE') and len(raw) == 24)
        self.assertNotIn(raw, str(self.db.keys.docs))                     # key stored hashed only
        d, err = run(self.db.verify_key(raw)); self.assertIsNone(err)
        self.assertEqual(run(self.db.verify_key('bb_wrong'))[1], 'invalid')
        d['daily_limit'] = 2
        self.assertTrue(run(self.db.hit(d))[0]); self.assertTrue(run(self.db.hit(d))[0])
        self.assertFalse(run(self.db.hit(d))[0])                          # 3rd call blocked

    def test_renewal_stacks_time_same_key(self):
        raw, doc, _ = run(self.db.grant(2, 'beta'))
        first = doc['expires_at']
        raw2, doc2, renewal = run(self.db.grant(2, 'business'))
        self.assertTrue(renewal); self.assertIsNone(raw2)
        self.assertEqual(doc2['expires_at'] - first, timedelta(days=270)); self.assertEqual(doc2['plan'], 'business')
        self.assertEqual(run(self.db.verify_key(raw))[1], None)           # old key still valid

    def test_every_user_gets_different_key(self):
        keys = {run(self.db.grant(100 + i, 'beta'))[0] for i in range(50)}
        self.assertEqual(len(keys), 50)
        self.assertEqual(run(self.db.verify_key('SHIV' + '1' * 15 + 'MOVIE'))[1], 'invalid')  # right shape, not issued
        self.assertEqual(run(self.db.verify_key('bb_old_format_key'))[1], 'invalid')
        self.assertEqual(run(self.db.verify_key(''))[1], 'invalid'); self.assertEqual(run(self.db.verify_key(None))[1], 'invalid')

    def test_key_format_and_legacy(self):
        from util.api_utils import generate_key, key_format_ok, key_hint
        k = generate_key()
        self.assertTrue(k.startswith('SHIV') and k.endswith('MOVIE') and len(k) == 24)
        self.assertTrue(re.fullmatch(r'SHIV[0-9_-]{15}MOVIE', k))        # middle = 15 chars of digits / - / _
        self.assertEqual(key_hint(k), k[-9:-5])
        self.assertTrue(key_format_ok(k)); self.assertFalse(key_format_ok(k.replace('MOVIE', 'movie')))
        self.assertFalse(key_format_ok('SHIV' + '1' * 14 + 'MOVIE')); self.assertFalse(key_format_ok('SHIV' + '1' * 16 + 'MOVIE'))
        self.assertFalse(key_format_ok('SHIV' + 'a' * 15 + 'MOVIE'))      # letters not allowed in new keys
        self.assertFalse(key_format_ok('x' * 500)); self.assertFalse(key_format_ok("SHIV" + "1" * 15 + "MOVIE'; drop"))
        old = 'SHIV' + 'a' * 32 + 'MOVIE'                                 # older long key
        self.assertTrue(key_format_ok(old)); self.assertFalse(key_format_ok(old, accept_legacy=False))
        self.assertTrue(key_format_ok('SHIV' + 'a' * 32 + 'beta'))
        self.assertEqual(len({generate_key() for _ in range(5000)}), 5000)

    def test_key_cache_invalidated_on_revoke(self):
        raw, _, _ = run(self.db.grant(7, 'beta'))
        self.assertIsNone(run(self.db.verify_key(raw))[1])      # now cached
        run(self.db.revoke(7, 'abuse'))
        self.assertEqual(run(self.db.verify_key(raw))[1], 'revoked')   # cache must not hide the revoke

    def test_daily_counter_resets_next_day(self):
        raw, doc, _ = run(self.db.grant(8, 'beta'))
        d, _ = run(self.db.verify_key(raw)); d['daily_limit'] = 1
        self.assertEqual(run(self.db.hit(d)), (True, 1)); self.assertFalse(run(self.db.hit(d))[0])
        self.db.keys.docs[-1]['usage_date'] = '2000-01-01'      # pretend it is a new day
        self.assertEqual(run(self.db.hit(d)), (True, 1))

    def test_search_prefix_and_cache(self):
        run(self.db.upsert_movie('S1', 'Pushpa The Rise 2021 720p', None, 1, 'video', 'video/mp4'))
        self.assertEqual(run(self.db.search_movies(q='push ris'))[1], 1)   # word-prefix match
        self.assertEqual(run(self.db.search_movies(q='ushpa'))[1], 0)      # mid-word no longer matches (index-friendly)
        run(self.db.upsert_movie('S2', 'Pushpa 2 The Rule 2024 1080p', None, 1, 'video', 'video/mp4'))
        self.assertEqual(run(self.db.search_movies(q='pushpa'))[1], 2)     # cache cleared on new movie

    def test_plan_lengths_and_prices(self):
        from info import API_PLANS
        self.assertEqual((API_PLANS['beta']['price'], API_PLANS['beta']['months']), (50, 3))
        self.assertEqual((API_PLANS['business']['price'], API_PLANS['business']['months']), (110, 9))

    def test_revoke_expire_regenerate(self):
        raw, _, _ = run(self.db.grant(3, 'beta'))
        new = run(self.db.regenerate(3))
        self.assertEqual(run(self.db.verify_key(raw))[1], 'invalid'); self.assertIsNone(run(self.db.verify_key(new))[1])
        self.assertEqual(run(self.db.revoke(3, 'abuse')), 1)
        self.assertEqual(run(self.db.verify_key(new))[1], 'revoked')
        raw4, _, _ = run(self.db.grant(4, 'beta', days=1))
        self.db.keys.docs[-1]['expires_at'] = datetime.utcnow() - timedelta(seconds=5)
        self.assertEqual(run(self.db.verify_key(raw4))[1], 'expired')
        self.assertEqual(len(run(self.db.pop_expired())), 1); self.assertEqual(len(run(self.db.pop_expired())), 0)

    def test_order_claimed_only_once(self):
        run(self.db.create_order(order_id='O1', user_id=9, plan='beta', pay_amount=50.12))
        self.assertIsNotNone(run(self.db.claim_paid('O1')))
        self.assertIsNone(run(self.db.claim_paid('O1')))                  # watcher + button can't double-issue

    def test_sync_adds_and_removes_orphans(self):
        rows = [{'_id': 'A', 'file_name': 'Liger 2022 720p', 'file_size': 5, 'file_type': 'video', 'mime_type': 'video/mp4'}]
        run(self.db.upsert_movie('GONE', 'Old Movie 2001', None, 1, 'video', 'x'))
        up, removed = run(self.db.sync_movies(MediaStub(rows), MediaStub(list(rows))))
        self.assertEqual((up, removed), (1, 1))
        self.assertIsNotNone(run(self.db.get_movie(movie_id_for('A'))))


class PaymentParsingTests(unittest.TestCase):
    def test_gateway_responses(self):
        aio = types.ModuleType('aiohttp')
        aio.ClientTimeout = lambda **k: None; aio.ClientError = Exception
        sys.modules.setdefault('aiohttp', aio)
        from util import payment_gateway as pg
        flat = {'orderId': 'X', 'payAmount': 50.37, 'payUrl': '/pay/X'}
        self.assertEqual(pg._unwrap(flat)['orderId'], 'X')
        nested = {'verified': True, 'order': {'status': 'PAID', 'orderId': 'X'}}
        self.assertEqual(pg._unwrap(nested)['status'], 'PAID')


if __name__ == '__main__':
    unittest.main(verbosity=2)
