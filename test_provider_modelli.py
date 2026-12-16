"""Solo dati sintetici e trasporto simulato. Nessuna richiesta HTTP."""
import asyncio
import base64
import io
import json
import types
import unittest
from unittest.mock import patch, AsyncMock

from PIL import Image

import provider_modelli as pm

_DECISIONE = '{"azione":"ferma"}'


def jpeg(colore):
    buf = io.BytesIO()
    Image.new('RGB', (4, 3), colore).save(buf, 'JPEG')
    return buf.getvalue()


def locale(testo=_DECISIONE, fine='stop'):
    return {'choices': [{'finish_reason': fine, 'message': {'role': 'assistant', 'content': testo}}]}


def cloud(testo=_DECISIONE, stato='completed'):
    return dict(status=stato, output=[{'type': 'reasoning'},
                dict(type='message', role='assistant', content=[dict(type='output_text', text=testo)])])


class Risposta:
    def __init__(self, dati, stato=200):
        self.status = stato
        self.content = self
        self.dati = dati if isinstance(dati, bytes) else json.dumps(dati).encode()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def iter_chunked(self, n):
        for i in range(0, len(self.dati), n):
            yield self.dati[i:i+n]


class Prove(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.env = {}
        self.enterContext(patch.object(pm, 'os', types.SimpleNamespace(getenv=self.env.get)))
        self.crea = self.enterContext(patch.object(pm.aiohttp, 'ClientSession'))
        self.http = self.crea.return_value
        self.http.closed = False
        self.http.close = AsyncMock()
        self.http.post.return_value = Risposta(locale())

    def modello(self, modo='locale', **kw):
        m = pm.Modello.da_ambiente(modo, **kw)
        self.addAsyncCleanup(m.close)
        return m

    async def test_testo_locale(self):
        self.env.update(OPENAI_API_KEY='non-usare', JARVIS_OPENAI_OPT_IN='1')
        m = self.modello()
        self.assertFalse(m.cloud)
        self.http.post.return_value = Risposta(locale('Va bene.'))
        await m.open()
        self.assertEqual(await m.call('testo', 'Prova'), 'Va bene.')
        args, kw = self.http.post.call_args
        self.assertEqual(args, ('http://127.0.0.1:11434/v1/chat/completions',))
        self.assertFalse(kw['headers'])
        self.assertFalse(kw['allow_redirects'])
        self.assertFalse(self.crea.call_args.kwargs['trust_env'])
        self.assertEqual(kw['json']['messages'][0]['content'], 'Prova')
        self.assertNotIn('non-usare', repr(kw))
        await m.close()
        await m.close()
        self.http.close.assert_awaited_once()

    async def test_scelta_locale(self):
        self.http.get.return_value = Risposta({'data':[
            {'id':'via:cloud'}, {'id':'gemma3:12b'}, {'id':'../../fuori'},
            {'id':'gemma3:12b'}, {'id':'gruppo/modello:4b'}]})
        self.assertEqual(await pm.Modello.elenco_locale(), ['gemma3:12b','gruppo/modello:4b'])
        self.assertEqual(self.http.get.call_args.args[0], 'http://127.0.0.1:11434/v1/models')
        self.assertFalse(self.http.get.call_args.kwargs['allow_redirects'])
        self.assertEqual(self.modello(nome='gemma3:12b').nome, 'gemma3:12b')
        with self.assertRaises(ValueError):
            self.modello('openai',consenso=True,chiave='mock',nome='gemma3:12b')

    async def test_json_ollama(self):
        m = self.modello()
        await m.call('testo', 'Prossimo passo', 300, True)
        req = self.http.post.call_args.kwargs['json']
        self.assertEqual(req['response_format'], {'type':'json_object'})

    async def test_sequenza_locale(self):
        self.env.update(JARVIS_LOCAL_BASE_URL='http://localhost:1234/v1/',
                        JARVIS_LOCAL_MODEL='sviluppatore/nome:4b', JARVIS_LOCAL_API_KEY='locale')
        m = self.modello()
        frames = [jpeg('red'), jpeg('blue')]
        self.assertEqual(await m.sequenza('Azione?', 256, frames), _DECISIONE)
        args, kw = self.http.post.call_args
        self.assertEqual(args[0], 'http://127.0.0.1:1234/v1/chat/completions')
        self.assertEqual(kw['headers']['Authorization'], 'Bearer locale')
        contenuto = kw['json']['messages'][0]['content']
        self.assertIn('ultimo fotogramma', contenuto[0]['text'])
        self.assertEqual([base64.b64decode(x['image_url']['url'].split(',')[1]) for x in contenuto[1:]], frames)

    async def test_openai_immagine(self):
        self.env.update(OPENAI_BASE_URL='https://invalid.example/', OPENAI_API_KEY='di-ambiente')
        self.http.post.return_value = Risposta(cloud())
        m = self.modello('openai', consenso=True, chiave='solo-sessione')
        self.assertTrue(m.cloud)
        self.assertEqual(await m.visual('Cosa vedi?', 260, jpeg('green')), _DECISIONE)
        args, kw = self.http.post.call_args
        self.assertEqual(args, ('https://api.openai.com/v1/responses',))
        self.assertEqual(kw['headers'], {'Authorization':'Bearer solo-sessione'})
        self.assertFalse(kw['allow_redirects'])
        body = kw['json']
        self.assertIs(body['store'], False)
        self.assertEqual(body['text']['format']['type'], 'json_object')
        self.assertEqual(body['max_output_tokens'], 260)
        parti = body['input'][0]['content']
        self.assertEqual([p['type'] for p in parti], ['input_text', 'input_image'])
        self.assertIn('JSON', parti[0]['text'])
        self.assertTrue(parti[1]['image_url'].startswith('data:image/jpeg;base64,'))
        self.assertNotIn('solo-sessione', repr(body))
        await m.close()
        self.assertEqual(m._chiave, '')
        with self.assertRaises(PermissionError):
            await m.call('testo', 'Prova')
        self.http.post.assert_called_once()

    async def test_consentimento_da_ambiente_e_revoca(self):
        self.env.update(JARVIS_OPENAI_API_KEY='prova')
        with self.assertRaises(PermissionError):
            self.modello('openai')
        self.env['JARVIS_OPENAI_OPT_IN'] = '1'
        with self.assertRaises(PermissionError):
            self.modello('openai', consenso=False)
        m = self.modello('openai')
        self.http.post.return_value = Risposta(cloud('Risposta'))
        self.assertEqual(await m.call('testo', 'Domanda'), 'Risposta')
        self.assertNotIn('text', self.http.post.call_args.kwargs['json'])
        del self.env['JARVIS_OPENAI_OPT_IN']
        with self.assertRaises(PermissionError):
            await m.call('testo', 'Stop')
        self.http.post.assert_called_once()

    async def test_parametri_non_validi(self):
        with self.assertRaises(ValueError):
            self.modello('openai', consenso=True)
        for kw in [dict(modo='esterno'), dict(modo='openai', consenso=1, chiave='test'),
                   dict(chiave='privata'), dict(modo='openai', consenso=True, chiave='a\nb')]:
            with self.assertRaises(ValueError):
                self.modello(**kw)
        for url in ['https://localhost.invalid/v1','http://127.0.0.1@invalid.example',
                    'http://localhost:65536/v1','http://127.0.0.1:0','http://127.0.0.1/v1/?s=1',
                    'file:///v1', 'http://192.0.2.90:11434', 'http://localhost:1234/altro']:
            self.env['JARVIS_LOCAL_BASE_URL'] = url
            with self.assertRaises(ValueError):
                self.modello()
        self.env.clear()
        self.env['JARVIS_LOCAL_MODEL'] = 'nome:cloud'
        with self.assertRaises(ValueError):
            self.modello()
        self.crea.assert_not_called()

    async def test_ingresso_controllato_prima_della_rete(self):
        m = self.modello()
        for arg in [('codice','x'), ('testo',''), ('testo','x',True), ('testo','x',60000)]:
            with self.assertRaises(ValueError):
                await m.call(*arg)
        for frames in [[], [b'no'], [b'\xff\xd8bad\xff\xd9'], [jpeg('yellow')]*7, [bytes(4*1024*1024)]]:
            with self.assertRaises(ValueError):
                await m.sequenza('Che cosa vedi?', 260, frames)
        self.crea.assert_not_called()

    async def test_nessuna_azione_da_una_risposta_ambigua(self):
        m = self.modello()
        for invalid in ['{"a":1,"a":2}', '[]', '{"x":NaN}', 'testo', 'prefisso {}']:
            self.http.post.return_value = Risposta(locale(invalid))
            with self.assertRaises(ValueError):
                await m.call('testo', 'Prova', 300, True)
        self.http.post.return_value = Risposta(locale(fine='length'))
        with self.assertRaises(pm.ErroreModello):
            await m.call('testo', 'Prova')
        m = self.modello('openai', consenso=True, chiave='test')
        for risposta in [cloud(stato='incomplete'), dict(status='completed',output=[dict(type='function_call')])]:
            self.http.post.return_value = Risposta(risposta)
            with self.assertRaises(pm.ErroreModello):
                await m.call('testo', 'Prova')

    async def test_errori_senza_dettagli_e_stop(self):
        m = self.modello()
        self.http.post.return_value = Risposta(b'privato', 302)
        with self.assertRaises(pm.ErroreModello) as errore:
            await m.call('testo', 'Privato')
        self.assertNotIn('privato', str(errore.exception).lower())
        self.http.post.return_value = Risposta(b'x'*(2*1024*1024+1))
        with self.assertRaises(pm.ErroreModello):
            await m.call('testo', 'Prova')
        self.http.post.side_effect = pm.aiohttp.ClientError('privato')
        with self.assertRaises(pm.ErroreModello) as errore:
            await m.call('testo', 'Prova')
        self.assertNotIn('privato', str(errore.exception))
        self.http.post.side_effect = asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            await m.call('testo', 'Stop')


if __name__ == '__main__':
    unittest.main()
