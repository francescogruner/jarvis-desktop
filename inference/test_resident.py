import asyncio
from pathlib import Path
import sys
import tempfile
import unittest

from resident import line, Resident

FAKE = r"""
import sys
print('R {"load_ms": 0}', flush=True)
sys.stdin.readline()
for header in sys.stdin:
    n=int(header[1:])
    for i in range(n):
        msg=sys.stdin.readline().rstrip()
        if msg == 'fail':
            sys.exit(2)
        for b in (msg+'è').encode():
            print('T', i, bytes([b]).hex())
    print('M {"lanes":%d}' % n, flush=True)
"""


class Client(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        script = Path(tmp.name)/'stub.py'
        script.write_text(FAKE, encoding='utf8')
        self.worker = Resident(sys.executable, script, 'test', lanes=3, timeout=5)

    def test_control(self):
        for s in ('', 'bad\n@2', '\x1a', '\0', '<|im_end|>', '<think>'):
            with self.assertRaises(ValueError):
                line(s)

    async def test_parallel(self):
        async with self.worker as w:
            x = await asyncio.gather(*(w.complete(v) for v in ['a', 'bb', 'ccc']))
            self.assertEqual(x, ['aè', 'bbè', 'cccè'])
            self.assertEqual(w.metrics['lanes'], 3)
            self.assertEqual(await w.complete('solo'), 'soloè')
            self.assertEqual(w.metrics['lanes'], 1)

    async def test_cancel(self):
        async with self.worker as w:
            it = w.stream('cancel')
            self.assertEqual(await anext(it), 'c')
            await it.aclose()
            self.assertEqual(await w.complete('next'), 'nextè')

    async def test_error(self):
        async with self.worker as w:
            with self.assertRaises(RuntimeError):
                await w.complete('fail')
            with self.assertRaises(RuntimeError):
                await w.complete('next')
