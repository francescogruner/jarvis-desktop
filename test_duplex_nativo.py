"""Regressioni offline del motore nativo. Nessuna acquisizione o riproduzione."""
import asyncio as A
import base64
import io
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from ascolto_pc import Ascolto
from haru_locale import Haru


class TestInterruzione(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.events = []
        self.ready = A.Event()
        self.sent = A.Event()
        self.input_frames = []

        async def emit(kind, message, **data):
            self.events.append((kind, data))
            if kind == 'duplexPronto':
                self.ready.set()
            if kind == 'pcmLocale':
                self.sent.set()

        self.pc = AsyncMock()
        self.pause = Mock()
        self.session = Ascolto(emit, self.pc, self.pause, Mock())
        self.session.on = self.session.nativo = True
        self.session.voice.feed = AsyncMock()
        self.engine = self.session.duplex = Haru(self.session._audio)
        self.pipe = A.StreamReader()
        self.process = Mock(stdout=self.pipe, returncode=None, wait=AsyncMock())
        self.process.stdin.write = self.input_frames.append
        self.process.stdin.drain = AsyncMock()
        self.enterContext(patch.object(Path, 'is_file', return_value=True))
        self.enterContext(patch.object(A, 'create_subprocess_exec',
                                       AsyncMock(return_value=self.process)))
        self.addAsyncCleanup(self.session.close)
        self.engine.start()
        self.pipe.feed_data(b'HARU1')
        await A.wait_for(self.ready.wait(), 2)

    async def ascolta_risposta(self, frame):
        self.sent.clear()
        self.pipe.feed_data(frame)
        await A.wait_for(self.sent.wait(), 2)

    def parlato(self):
        return [base64.b64decode(data['b'])
                for kind, data in self.events if kind == 'pcmLocale']

    async def test_correzione_ascolta_mentre_zittisce_risposta_vecchia(self):
        first, stale, next_turn = (bytes([n, 8]) * 3200 for n in (1, 2, 3))
        await self.ascolta_risposta(first)
        self.assertTrue(self.engine.responding)
        # È il segnale di Vosk quando la nuova frase inizia, prima del testo finale.
        await self.session.evento('interrompi', 'Ti ascolto.')
        self.assertTrue(self.engine.blocked)
        self.assertEqual(self.events[-1][0], 'resetDialogo')
        self.pause.assert_called_once()
        correction = bytes([5, 6]) * 640
        await self.session.pcm(correction)
        self.session.voice.feed.assert_awaited_once_with(correction)
        # Una singola pausa di 133 ms dentro la vecchia frase non deve riaprirla.
        silence = bytes(6400)
        self.pipe.feed_data(stale + silence + stale + silence * 2)
        await self.ascolta_risposta(next_turn)
        self.assertEqual(self.input_frames, [correction[:640], correction[640:]])
        self.assertEqual(self.parlato(), [first, next_turn])
        self.assertFalse(self.engine.blocked)
        self.pc.assert_not_called()

    async def test_sovrapposizione_attenua_solo_la_voce_di_haru(self):
        frame = bytes([0, 8]) * 3200
        await self.ascolta_risposta(frame)
        await self.session.pcm(frame[:640])
        await self.ascolta_risposta(frame)
        self.assertEqual(self.parlato()[-1], frame)  # impulso isolato
        await self.session.pcm(bytes(640))
        for _ in range(2):
            await self.session.pcm(frame[:1280])
        await self.ascolta_risposta(frame)
        self.assertEqual(self.parlato()[-1][240:], bytes([0, 1]) * 3080)
        self.assertFalse(self.engine.blocked)
        for _ in range(8):
            await self.session.pcm(bytes(1280))
        await self.ascolta_risposta(frame)
        self.assertEqual(self.parlato()[-1][240:], frame[240:])
        self.pause.assert_not_called()
        self.pc.assert_not_called()

    async def test_comando_pc_senza_annunci_spontanei_e_nuovo_turno(self):
        modello = Mock(cloud=False)
        modello.call = AsyncMock(return_value='{"tipo":"pc"}')
        self.session.modello = modello
        frase = 'Cerca un documento'
        await self.session.evento('frase', frase)
        await self.session.dialogo.task
        self.pc.assert_awaited_once_with(frase)
        self.assertIn(('tagliaAudio', {}), self.events)
        await self.session._audio('pcmLocale', '', b='AAAA')
        self.assertFalse(self.parlato())
        await self.session.pcm(bytes(640))
        self.session.voice.feed.assert_awaited_once_with(bytes(640))
        await self.session.evento('interrompi')
        await self.session._audio('pcmLocale', '', b='AAAA')
        self.assertEqual(self.parlato(), [bytes(3)])

    async def test_freno_vocale_anche_se_annulla_diventa_a_nulla(self):
        await self.session.evento('interrompi')
        await self.session.evento('frenoVoce')
        await self.session._audio('pcmLocale', '', b='AAAA')
        await self.session.evento('frase', 'a nulla')
        await self.session._audio('pcmLocale', '', b='AAAA')
        self.assertFalse(self.parlato())
        self.pc.assert_not_called()
        await self.session.evento('interrompi')
        await self.session._audio('pcmLocale', '', b='AAAA')
        self.assertTrue(self.parlato())

    async def test_stop_confermato_blocca_anche_una_risposta_tardiva(self):
        await self.session.evento('frase', 'Fermati.')
        await self.session._audio('pcmLocale', '', b='AAAA')
        self.assertFalse(self.parlato())
        await self.session.evento('interrompi')
        await self.session.evento('parziale', 'aspetta')
        await self.session.evento('frase', 'aspetta parliamo di musica')
        await self.session._audio('pcmLocale', '', b='AAAA')
        self.assertTrue(self.parlato())
        self.pc.assert_not_called()

    async def test_nuovo_turno_mentre_si_svuota_la_coda_annulla_il_comando(self):
        async def cambia_turno(k, msg, **kwargs):
            if k == 'tagliaAudio':
                await self.session.evento('interrompi')
        self.session.emit = cambia_turno
        await self.session._azione_nativa('Cerca un documento')
        self.pc.assert_not_called()

    async def test_prima_frase_non_sopprime_risposta(self):
        await self.session.evento('interrompi')
        self.assertFalse(self.engine.blocked)
        frame = bytes([0, 10]) * 3200
        await self.ascolta_risposta(frame)
        self.assertEqual(self.parlato(), [frame])

    async def test_stop_chiude_e_non_accetta_audio_residuo(self):
        frame = bytes([0, 8]) * 3200
        await self.ascolta_risposta(frame)
        await self.session.evento('parziale', 'fermati')
        self.assertTrue(self.engine.blocked)
        await self.session.close()
        self.pipe.feed_data(frame)
        await self.session.pcm(bytes(640))
        self.assertEqual(self.parlato(), [frame])
        self.assertFalse(self.engine.ready)
        self.process.terminate.assert_called_once()
        self.process.wait.assert_awaited_once()
        self.assertFalse(self.input_frames)
        self.pc.assert_not_called()
        self.assertNotIn('duplexErrore', [kind for kind, data in self.events])


class TestRicampionamento(unittest.TestCase):
    def test_ingresso_continuo(self):
        # Eseguibile anche senza GPU nel Python facoltativo di Haru.
        try:
            import numpy as np
            from scipy.signal import resample_poly
            from haru_motore import ingressi
        except ModuleNotFoundError as e:
            self.skipTest(f'Ambiente Haru facoltativo assente ({e.name})')
        samples = np.random.default_rng(42).integers(-32000, 32001, 64000, dtype='<i2')
        expected = resample_poly(samples.astype('float32') / 32768, 3, 2)
        frames = list(ingressi(io.BytesIO(samples.tobytes())))
        self.assertEqual(len(frames), 29)
        self.assertTrue(all(frame.shape == (3200,) for frame in frames))
        result = np.concatenate(frames)
        np.testing.assert_allclose(result, expected[:len(result)], atol=1e-6, rtol=0)

class TestGateway(unittest.IsolatedAsyncioTestCase):
    async def gateway(self, rate):
        import asyncio
        import os
        import base64
        from unittest.mock import patch
        from aiohttp import web
        from duplex_locale import Duplex
        seen=[]
        async def handler(request):
            ws=web.WebSocketResponse()
            await ws.prepare(request)
            msg=await ws.receive_json()
            config=msg['session']
            config['audio']['input']['format']['rate']=rate
            await ws.send_json(dict(type='session.created'))
            await ws.send_json(dict(type='session.updated',session=config))
            if rate==16000:
                for i in ('a','b'):
                    await ws.send_json(dict(type='response.created',response={'id':i}))
                    if i=='b':
                        await ws.send_json(dict(type='response.done',response={'id':'a'}))
                    for src in ('a','b'):
                        await ws.send_json(dict(type='response.output_audio.delta',response_id=src,
                                                delta=base64.b64encode((i+src).encode()).decode()))
                    await ws.send_json(dict(type='input_audio_buffer.speech_started'))
                    await ws.send_json(dict(type='response.output_audio.delta',response_id=i,delta='AAAA'))
            await ws.close()
            return ws
        async def receive(k,msg,**args):
            if k=='pcmLocale':seen.append(base64.b64decode(args['b']))
            elif k!='duplexErrore':seen.append(k)
        server=web.Application()
        server.router.add_get('/v1/realtime',handler)
        runner=web.AppRunner(server,access_log=None)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        await web.TCPSite(runner,'127.0.0.1',0).start()
        port=runner.addresses[0][1]
        with patch.dict(os.environ,JARVIS_DUPLEX_PROFILE='sophon',JARVIS_DUPLEX_URL=f'ws://127.0.0.1:{port}/v1/realtime'):
            d=Duplex(receive)
            d.start()
            await asyncio.wait_for(d.task,3)
        return seen

    async def test_no_late_audio(self):
        self.assertEqual(await self.gateway(16000),['duplexPronto',b'aa','tagliaAudio',b'bb','tagliaAudio'])

    async def test_bad_rate_not_ready(self):
        self.assertEqual(await self.gateway(24000),[])


if __name__ == '__main__':
    unittest.main()
