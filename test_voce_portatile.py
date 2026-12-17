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
        self.assertEqual(self.events, [])
        await self.v.feed(ON * 2)
        self.assertEqual(self.events[0][0], "interrompi")

    async def test_assent_and_correction(self):
        self.v.speaking(True)
        self.fake.PartialResult = lambda: '{"partial":"va"}'
        self.fake.FinalResult = lambda: '{"text":"va bene"}'
        await self.v.feed(ON * 12 + OFF * 32)
        self.assertEqual(self.events, [])
        self.fake.PartialResult = lambda: '{"partial":"sì"}'
        await self.v.feed(ON * 12)
        self.assertEqual(self.events, [])
        self.fake.PartialResult = lambda: '{"partial":"sì però aspetta"}'
        await self.v.feed(ON * 3)
        self.assertEqual(self.events, [("interrompi", "Ti ascolto."), ("parziale", "sì però aspetta")])

    async def test_ambiguous_partial_does_not_interrupt(self):
        self.v.speaking(True)
        self.fake.PartialResult = lambda: '{"partial":"ho"}'
        self.fake.FinalResult = lambda: '{"text":"ok"}'
        await self.v.feed(ON * 18 + OFF * 32)
        self.assertEqual(self.events, [])

    async def test_unstable_partial_after_brief_sound(self):
        self.v.speaking(True)
        self.fake.PartialResult = lambda: '{"partial":"ho"}'
        self.fake.FinalResult = lambda: '{"text":""}'
        await self.v.feed(ON * 13 + OFF * 10)
        self.fake.PartialResult = lambda: '{"partial":"potrei"}'
        await self.v.feed(OFF * 22)
        self.assertEqual(self.events, [])

    async def test_short_stop_while_speaking(self):
        self.v.speaking(True)
        self.fake.PartialResult = lambda: '{"partial":"stop"}'
        self.fake.FinalResult = lambda: '{"text":"stop"}'
        await self.v.feed(ON * 5)
        self.assertEqual(self.events, [("interrompi", "Ti ascolto."), ("parziale", "stop")])
        await self.v.feed(OFF * 32)
        self.assertEqual(self.events[-1], ("frase", "stop"))
        self.assertEqual(sum(k == "interrompi" for k, _ in self.events), 1)

    async def test_no_partial_preserves_syllables(self):
        self.v.speaking(True)
        weak = struct.pack("<320h", *([160] * 320))
        chunks = []
        self.fake.AcceptWaveform = lambda b: chunks.append(b) or False
        self.fake.PartialResult = lambda: '{"partial":""}'
        self.fake.FinalResult = lambda: '{"text":"fermati"}'
        await self.v.feed(weak * 15 + ON * 5)
        self.assertEqual(self.events, [])
        self.assertEqual(b"".join(chunks), weak * 15 + ON * 5)
        await self.v.feed(OFF * 32)
        self.assertEqual(self.events, [("interrompi", "Ti ascolto."), ("frase", "fermati")])

    async def test_brake_has_no_authority_and_only_while_speaking(self):
        brake = Fake()
        brake.PartialResult = lambda: '{"partial":"fermati"}'
        self.fake.PartialResult = lambda: '{"partial":""}'
        self.fake.FinalResult = lambda: '{"text":"fermati"}'
        self.v.speaking(True)
        with patch("voce_portatile._brake", return_value=brake):
            await self.v.feed(ON * 18)
            self.assertEqual(self.events, [])
            await self.v.feed(ON * 18)
            self.assertEqual([k for k, _ in self.events], ["interrompi", "frenoVoce"])
            self.assertEqual(self.events[-1][1], "")
            await self.v.feed(OFF * 32)
            self.assertEqual(self.events[-1], ("frase", "fermati"))
            await self.v.feed(ON * 35 + OFF * 32)
            self.assertEqual(sum(k == "frenoVoce" for k, _ in self.events), 1)

    async def test_provisional_yes_does_not_cancel(self):
        self.v.speaking(True)
        self.fake.PartialResult = lambda: '{"partial":"sì va"}'
        self.fake.FinalResult = lambda: '{"text":"sì va bene"}'
        await self.v.feed(ON * 30 + OFF * 32)
        self.assertEqual(self.events, [])

    async def test_smart_question_vs_action(self):
        frames = []
        self.v._stream.smart = lambda b: frames.append(len(b)) or .95
        self.fake.PartialResult = lambda: '{"partial":"come funziona"}'
        await self.v.feed(ON * 25 + OFF * 19)
        self.assertEqual(self.events[-1][0], "frase")
        self.assertEqual(frames, [39 * 640])
        self.assertFalse(self.v._stream.audio)
        self.fake.PartialResult = lambda: '{"partial":"apri calendario"}'
        await self.v.feed(ON * 25 + OFF * 19)
        self.assertEqual(self.events[-1][0], "parziale")
        await self.v.feed(OFF * 13)
        self.assertEqual(self.events[-1][0], "frase")

    async def test_dangling_phrase_and_recovery(self):
        self.v._stream.smart = lambda b: .96
        self.fake.PartialResult = lambda: '{"partial":"come apri il"}'
        await self.v.feed(ON * 24 + OFF * 40)
        self.assertNotIn("frase", [k for k, _ in self.events])
        self.v._stream.smart = lambda b: 1/0
        await self.v.feed(ON * 20 + OFF * 32)
        self.assertEqual(self.events[-1][0], "frase")
        self.assertIsNone(self.v._stream.smart)

    async def test_short_noise_and_delayed_asr(self):
        self.v.speaking(True)
        self.fake.PartialResult = lambda: '{"partial":""}'
        self.fake.FinalResult = lambda: '{"text":""}'
        await self.v.feed(ON * 5 + OFF * 32)
        self.assertEqual(self.events, [])
        await self.v.feed(ON * 48)
        self.assertEqual(self.events, [("interrompi", "Ti ascolto.")])

    async def test_assent_allowed_in_silence(self):
        self.fake.PartialResult = lambda: '{"partial":"sì"}'
        self.fake.FinalResult = lambda: '{"text":"sì"}'
        await self.v.feed(ON * 10 + OFF * 32)
        self.assertEqual(self.events[-1], ("frase", "sì"))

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
