"""HTTP-level tests for /api/v1 (auth, brute-force block, burst limit, headers). Needs aiohttp. Run: python3 test_api_http.py"""
import asyncio, os, sys, types, unittest
sys.argv = sys.argv[:1]
import test_api_system as base            # installs the fake Mongo + env
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.modules.setdefault('utils', types.SimpleNamespace(temp=types.SimpleNamespace(U_NAME='bot')))
from plugins import api_routes as ar      # noqa: E402


class HttpTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        ar.api_db.__init__('mongodb://x', 'httptest')
        ar._bursts.clear()
        self.key, _, _ = await ar.api_db.grant(1, 'beta')
        await ar.api_db.upsert_movie('F1', 'Pushpa 2 The Rule 2024 1080p Hindi', None, 10, 'video', 'video/mp4')
        app = web.Application(middlewares=[ar.cors_middleware]); app.add_routes(ar.api_routes)
        self.c = TestClient(TestServer(app)); await self.c.start_server()

    async def asyncTearDown(self): await self.c.close()

    async def test_auth_and_headers(self):
        r = await self.c.get('/api/v1/movies?q=pushpa', headers={'X-API-Key': self.key})
        self.assertEqual(r.status, 200); j = await r.json(); self.assertEqual(j['total'], 1)
        self.assertEqual(r.headers['Cache-Control'], 'no-store'); self.assertEqual(r.headers['X-Content-Type-Options'], 'nosniff')
        self.assertIn('X-RateLimit-Remaining', r.headers); self.assertNotIn('file_id', str(j))
        r = await self.c.get('/api/v1/movies', headers={'Authorization': 'Bearer ' + self.key}); self.assertEqual(r.status, 200)

    async def test_query_key_disabled_by_default(self):
        r = await self.c.get('/api/v1/me?api_key=' + self.key); self.assertEqual(r.status, 401)

    async def test_burst_limit(self):
        codes = [(await self.c.get('/api/v1/me', headers={'X-API-Key': self.key})).status for _ in range(ar.API_BURST_PER_SEC + 3)]
        self.assertEqual(codes.count(200), ar.API_BURST_PER_SEC); self.assertIn(429, codes)

    async def test_bad_movie_id(self):
        r = await self.c.get("/api/v1/movies/../../etc", headers={'X-API-Key': self.key}); self.assertIn(r.status, (404,))
        r = await self.c.get("/api/v1/movies/zzzz", headers={'X-API-Key': self.key}); self.assertEqual(r.status, 404)

if __name__ == '__main__':
    unittest.main(verbosity=2)
