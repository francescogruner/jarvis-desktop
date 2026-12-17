"""Test senza microfono, API reali o comandi sul desktop."""
import asyncio as A
import base64
import os
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from aiohttp import web
from ascolto_pc import Ascolto
from dialogo_locale import Dialogo
from duplex_locale import Duplex, indirizzo
from provider_modelli import Modello


class TestAscolto(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.events=[]
        self.pcm=A.Event()
        async def emit(k,msg,**args):
            self.events.append((k,msg,args))
            if k=='pcmLocale':self.pcm.set()
        self.emit=emit
        self.commands=[]
        async def action(text):self.commands.append(text)
        self.action=action
        self.voice=Ascolto(emit,action,lambda:None,lambda x:None)
        self.model=SimpleNamespace(cloud=False,call=AsyncMock(return_value='{"tipo":"pc"}'))
        with patch.object(self.voice.voice,'open',AsyncMock(return_value=True)):
            await self.voice.avvia(self.model,False)
        self.addAsyncCleanup(self.voice.close)

    async def start(self,app):
        runner=web.AppRunner(app,access_log=None)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        await web.TCPSite(runner,'127.0.0.1',0).start()
        return runner.addresses[0][1]

    async def test_no_model_instructions(self):
        for result in ('{"tipo":"pc","azione":"fai"}','{"tipo":"pc","destinazione":"cmd"}','non json'):
            self.model.call.return_value=result
            await self.voice.evento('frase','Mi serve un programma')
            await self.voice.dialogo.task
        self.assertEqual(self.commands,[])
        self.model.call.return_value='{"tipo":"pc"}'
        await self.voice.evento('frase','Mi serve il calendario aperto')
        await self.voice.dialogo.task
        self.assertEqual(self.commands,['Mi serve il calendario aperto'])

    async def test_stop_parziale(self):
        await self.voice.evento('parziale','annulla')
        await self.voice.evento('frase','a nulla')
        self.assertIsNone(self.voice.dialogo.task)
        self.model.call.assert_not_called()
        await self.voice.evento('frase','Mostra il programma')
        await self.voice.dialogo.task
        self.assertEqual(self.commands,['Mostra il programma'])

    async def test_conversazione(self):
        entered=A.Event()
        more=A.Event()
        async def answer(r):
            payload=await r.json()
            if payload['stream'] is False:
                return web.json_response({'choices':[{'message':{'role':'assistant','content':'{"tipo":"chat"}'},'finish_reason':'stop'}]})
            stream=web.StreamResponse(headers={'Content-Type':'text/event-stream'})
            await stream.prepare(r)
            await stream.write(b'data: {"choices":[{"delta":{"content":"La prima frase. "}}]}\n\n')
            entered.set()
            await more.wait()
            await stream.write(b'data: {"choices":[{"delta":{"content":"Poi la seconda."}}]}\n\ndata: [DONE]\n\n')
            return stream
        app=web.Application()
        app.router.add_post('/v1/chat/completions',answer)
        port=await self.start(app)
        with patch.dict(os.environ,{'JARVIS_LOCAL_BASE_URL':f'http://127.0.0.1:{port}/v1','JARVIS_LOCAL_API_KEY':''}):
            m=Modello.da_ambiente('locale')
            self.addAsyncCleanup(m.close)
            self.voice.modello=m
            await self.voice.evento('frase','Come nasce la neve?')
            await A.wait_for(entered.wait(),2)
            try:
                for _ in range(50):
                    if any(k=='frammento' for k,*_ in self.events):break
                    await A.sleep(.01)
                self.assertEqual(self.events[-1][:2],('frammento','La prima frase.'))
                self.assertFalse(self.voice.dialogo.task.done())
            finally:more.set()
            await self.voice.dialogo.task
            self.assertEqual(self.events[-1][:2],('fineDialogo','La prima frase. Poi la seconda.'))
            self.assertFalse(self.commands)

    async def test_risposta_superata(self):
        go=A.Event()
        async def delayed(*args):
            go.set()
            try:await A.sleep(20)
            except A.CancelledError:return '{"tipo":"pc"}'
        self.model.call=delayed
        task=self.voice.dialogo.start('Prima frase',self.model,self.action)
        await go.wait()
        self.voice.dialogo.cancel()
        await task
        self.assertFalse(self.commands)

    async def test_solo_loopback(self):
        for addr in ('ws://192.0.2.1:8080/v1/realtime','ws://localhost:90000/v1/realtime',
                     'ws://localhost:8780/v1/realtime?x','ws://localhost@altro:8080/v1/realtime'):
            with patch.dict(os.environ,{'JARVIS_DUPLEX_URL':addr}),self.assertRaises(ValueError):
                indirizzo()

    async def test_redirect_negato(self):
        received=[]
        async def redirect(r):raise web.HTTPFound('/altro')
        async def alt(r):
            received.append('bad')
            return web.Response()
        app=web.Application()
        app.router.add_get('/v1/realtime',redirect)
        app.router.add_get('/altro',alt)
        port=await self.start(app)
        with patch.dict(os.environ,{'JARVIS_DUPLEX_URL':f'ws://localhost:{port}/v1/realtime'}):
            d=Duplex(self.emit)
            d.start()
            await A.wait_for(d.task,2)
            self.assertFalse(received)
            self.assertFalse(d.ready)
            self.assertEqual(self.events[-1][0],'duplexErrore')

    async def test_ricezione_mentre_invio(self):
        received=[]
        final=A.Event()
        async def server(r):
            ws=web.WebSocketResponse()
            await ws.prepare(r)
            received.append(await ws.receive_json())
            await ws.send_json(dict(type='session.created'))
            await ws.send_json(dict(type='session.updated',session=received[0]['session']))
            received.append(await ws.receive_json())
            await ws.send_json(dict(type='response.function_call_arguments.done',name='usa'))
            await ws.send_json(dict(type='response.output_audio.delta',delta=base64.b64encode(b'a'*3840).decode()))
            received.append(await ws.receive_json())
            final.set()
            async for _ in ws:pass
            return ws
        app=web.Application()
        app.router.add_get('/v1/realtime',server)
        port=await self.start(app)
        for profile in ('sophon','voicechat'):
            final.clear()
            self.pcm.clear()
            received.clear()
            with patch.dict(os.environ,{'JARVIS_DUPLEX_URL':f'ws://127.0.0.1:{port}/v1/realtime','JARVIS_DUPLEX_PROFILE':profile}):
                d=self.voice.duplex
                d.start()
                for _ in range(60):
                    if d.ready:break
                    await A.sleep(.01)
                self.assertTrue(d.ready)
                d.input(b'x'*640)
                await A.wait_for(self.pcm.wait(),2)
                d.input(b'y'*640)
                await A.wait_for(final.wait(),2)
                self.assertEqual(received[0]['type'],'session.update')
                self.assertEqual(received[0]['session']['audio']['input']['format']['rate'],16000)
                self.assertEqual(received[0]['session']['audio']['output']['format']['rate'],24000)
                self.assertEqual(base64.b64decode(received[2]['audio']),b'y'*640)
                self.assertFalse(self.commands)
                old=d.stop()
                if old:await A.gather(old,return_exceptions=True)
                self.assertFalse(d.ready)
                self.assertTrue(d.queue.empty())
