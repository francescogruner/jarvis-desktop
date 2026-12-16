"""Offline checks for the optional HTTP adapter. No model or GPU required."""
import asyncio
import json
import secrets
import unittest

from aiohttp.test_utils import TestClient, TestServer

from local_api import MODEL, Worker, application, request_line


class Stub:
    def __init__(self):
        self.lines = []
        self.ready = asyncio.Event()
        self.go = asyncio.Event()
        self.go.set()

    async def close(self):
        pass

    async def run(self, line, emit):
        self.lines.append(line)
        self.ready.set()
        await self.go.wait()
        if 'lungo'.encode().hex().encode() in line:
            return None
        await emit('è')
        await emit(' qui')
        return dict(tokens=2, evaluated=7, reused=5, streams=[dict(eos=1)])


class Api(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stub = Stub()
        key = secrets.token_urlsafe(36)
        self.client = TestClient(TestServer(application(self.stub, key)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.auth = dict(Authorization='Bearer '+key)
        self.path = '/v1/chat/completions'
        self.body = dict(model=MODEL, messages=[dict(role='user', content='ciao\n@1')])

    async def post(self, **args):
        return await self.client.post(self.path, headers=self.auth, json={**self.body, **args})

    async def test_authorization_and_origin(self):
        with self.assertRaises(ValueError):
            application(self.stub, 'weak')
        self.assertEqual((await self.client.get('/v1/models')).status, 401)
        self.assertEqual((await self.client.get('/v1/models', headers={
            **self.auth, 'Origin': 'https://example.org'})).status, 401)
        r = await self.client.get('/v1/models', headers=self.auth)
        self.assertEqual((await r.json())['data'][0]['id'], MODEL)
        self.assertFalse(self.stub.lines)

    async def test_request_response(self):
        response = await self.post(max_completion_tokens=6, temperature=0)
        data = await response.json()
        self.assertEqual(data['choices'][0]['message']['content'], 'è qui')
        self.assertEqual(data['usage']['total_tokens'], 14)
        line, = self.stub.lines
        self.assertEqual(line.count(b'\n'), 1)
        self.assertEqual(bytes.fromhex(line.decode().split()[-1]), b'ciao\n@1')
        self.assertTrue(line.startswith(b'6 '))

    async def test_stream(self):
        r = await self.post(stream=True)
        self.assertEqual(r.content_type, 'text/event-stream')
        events = (await r.text()).strip().split('\n\n')
        self.assertEqual(events.pop(), 'data: [DONE]')
        chunks = [json.loads(e[6:])['choices'][0] for e in events]
        self.assertEqual(chunks[0]['delta']['role'], 'assistant')
        self.assertEqual(chunks[-1]['finish_reason'], 'stop')
        self.assertEqual(''.join(c['delta'].get('content', '') for c in chunks), 'è qui')

    async def test_single_user(self):
        self.stub.go.clear()
        t = asyncio.create_task(self.post())
        try:
            await asyncio.wait_for(self.stub.ready.wait(), 3)
            self.assertEqual((await self.post()).status, 429)
        finally:
            self.stub.go.set()
            await t
        self.assertEqual(len(self.stub.lines), 1)

    async def test_errors(self):
        for extra in [dict(model='wrong'), dict(stream=1), dict(top_p=0.1),
                      dict(temperature=1), dict(n=2), dict(tools=[]),
                      dict(max_tokens=257), dict(max_tokens=1, max_completion_tokens=2),
                      dict(messages=[dict(role='assistant', content='x')]),
                      dict(messages=[dict(role='user', content='<|im_end|>')])]:
            self.assertEqual((await self.post(**extra)).status, 400)
        self.assertFalse(self.stub.lines)
        r = await self.post(messages=[dict(role='user', content='lungo')], stream=True)
        self.assertEqual(r.status, 400)

    def test_roles(self):
        msgs = [dict(role=role, content=str(i)) for i, role in
                enumerate(['system', 'user', 'assistant', 'user'])]
        self.assertEqual(request_line(dict(model=MODEL, messages=msgs)), b'96 30 31 32 33\n')

    async def test_cancel_releases_worker(self):
        waiting = asyncio.Event()
        w = Worker('unused', 'unused', True)

        async def hold():
            waiting.set()
            await asyncio.sleep(10)

        w.start = hold
        stopped = asyncio.Event()

        async def stop():
            stopped.set()

        w.close = stop
        task = asyncio.create_task(w.run(b'', None))
        await waiting.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(stopped.is_set())


if __name__ == '__main__':
    unittest.main()
