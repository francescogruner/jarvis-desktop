"""python -B -m unittest test_voce_portatile. Nessuna dipendenza o ingresso audio reale."""
import asyncio
import math
import struct
import threading
import unittest
from unittest.mock import patch

from voce_portatile import Voce

ON = struct.pack("<320h", *(int(4000 * math.sin(i * 0.1)) for i in range(320)))
OFF = bytes(640)


class Fake:
    def __init__(self):
        self.reset = 0
        self.n = 0

    def AcceptWaveform(self, block):
        self.n += 1
        return False

    def PartialResult(self):
        return '{"partial":"prova"}'

    def FinalResult(self):
        return '{"text":"  prova   locale  "}'

    def Reset(self):
        self.reset += 1


class TestVoce(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.events = []
        self.fake = Fake()
        self.loader = patch("voce_portatile._load", return_value=(object(), self.fake))
        self.load = self.loader.start()
        self.addCleanup(self.loader.stop)

        async def emit(k, msg, **args):
            self.events.append((k, msg))

        self.v = Voce(emit)
        self.assertTrue(await self.v.open())

    async def asyncTearDown(self):
        await self.v.close()

    async def test_silence(self):
        await self.v.feed(OFF * 90)
        self.assertEqual(self.events, [])
        self.assertEqual(self.fake.n, 0)

    async def test_segments(self):
        await self.v.feed(ON[:134])
        await self.v.feed(ON[134:] + ON * 19)
        self.assertEqual(self.events, [("interrompi", "Ti ascolto."), ("parziale", "prova")])
        await self.v.feed(OFF * 31)
        self.assertEqual(len(self.events), 2)
        await self.v.feed(OFF * 5)
        self.assertEqual(self.events[-1], ("frase", "prova locale"))
        self.assertEqual(self.fake.reset, 1)
        await self.v.feed(ON * 8 + OFF * 32)
        self.assertEqual(self.fake.reset, 2)

    async def test_speaking(self):
        self.v.speaking(True)
        await self.v.feed(ON * 2)
        self.assertEqual(self.events, [])
        await self.v.feed(ON)
        self.assertEqual(self.events[0][0], "interrompi")

    async def test_invalid(self):
        await self.v.feed(b"x")
        await self.v.feed(OFF * 101)
        self.assertEqual([k for k, _ in self.events], ["erroreVoce"] * 2)

    async def test_no_flush_after_stop(self):
        await self.v.feed(ON * 10)
        await self.v.close()
        await self.v.feed(OFF * 40)
        await self.v.open()
        await self.v.feed(OFF * 40)
        self.assertNotIn("frase", [k for k, _ in self.events])

    async def test_missing_package_and_model(self):
        await self.v.close()
        for err, expected in [(ImportError, "vosk"), (FileNotFoundError, "JARVIS_VOSK_MODEL")]:
            self.load.side_effect = err
            self.assertFalse(await self.v.open())
            self.assertEqual(self.events[-1][0], "erroreVoce")
            self.assertIn(expected, self.events[-1][1])

    async def test_close_while_decoding(self):
        started = threading.Event()
        end = threading.Event()

        def hang(block):
            started.set()
            end.wait(3)
            return False

        self.fake.AcceptWaveform = hang
        job = asyncio.create_task(self.v.feed(ON * 12 + OFF * 40))
        self.assertTrue(await asyncio.to_thread(started.wait, 2))
        await self.v.close()
        end.set()
        await job
        self.assertEqual(self.events, [])

    async def test_too_long(self):
        for _ in range(16):
            await self.v.feed(ON * 100)
        self.assertIn("erroreVoce", [k for k, _ in self.events])
        self.assertNotIn("frase", [k for k, _ in self.events])


if __name__ == "__main__":
    unittest.main()
