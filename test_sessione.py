from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch,AsyncMock
import asyncio as A
import aiohttp
from sessione_visiva import Occhi,Piano,Anticipo,Contesto
from jarvis import serve, Session, arresto_globale, STOP
from types import SimpleNamespace
import json

JPEG=b'\xff\xd8'+b'0'*28+b'\xff\xd9'

class Flusso(IsolatedAsyncioTestCase):
    def test_interruzioni(self):
        for phrase in ('Fermati.', 'Aspetta un momento', 'Jarvis, stop', 'Annulla il lavoro', 'Basta, per favore'):
            self.assertTrue(STOP.fullmatch(phrase))
        self.assertFalse(STOP.fullmatch('Cerca fermati'))

    async def test_tasto_globale(self):
        calls=[]
        class Simulato:
            def RegisterHotKey(self,_,ident,mode,key):
                calls.append(key)
                self.code=ident
                return key==0x79
            def PeekMessageW(self,msg,*args):
                msg._obj.wParam=self.code
                return True
            def UnregisterHotKey(self,_,ident):
                calls.append(ident)
        session=Session(SimpleNamespace(closed=False,send_json=AsyncMock()))
        session.configured=True
        session.occhi.reset(True)
        await A.wait_for(arresto_globale(session,session.rev,Simulato()),2)
        self.assertFalse(session.configured or session.occhi.active)
        self.assertEqual(calls, [0x78,0x79,0x5355])
        self.assertEqual([x.args[0]['k'] for x in session.ws.send_json.await_args_list],
                         ['hotkey','emergency'])

    async def test_video_expiry(self):
        now=[0.0]
        o=Occhi(lambda:now[0])
        self.assertFalse(o.add(JPEG))
        o.reset(True)
        m=SimpleNamespace(visual=AsyncMock(return_value='{}'),sequenza=AsyncMock(return_value='{}'))
        for _ in range(10):o.add(JPEG)
        self.assertEqual(len(o.frames),3)
        await o.decide(m,'dati',100)
        self.assertEqual(len(m.sequenza.await_args.args[-1]),2)
        now[0]+=3
        self.assertIsNone(await o.decide(m,'altro',100))
        o.reset()
        self.assertFalse(o.frames)
        self.assertFalse(o.add(JPEG))

    async def test_opt_in_and_release(self):
        o=Occhi();o.reset(True);o.add(JPEG)
        local=SimpleNamespace(visual=AsyncMock(return_value='locale'))
        alt=SimpleNamespace(visual=AsyncMock(return_value='esterno'),cloud=True,close=AsyncMock())
        p=Piano(local,o)
        await p.switch(alt,False)
        self.assertIsNone(await p.visual('schermo',24))
        local.visual.assert_not_awaited();alt.visual.assert_not_awaited()
        await p.switch(alt,True)
        self.assertEqual(await p.visual('schermo',24),'esterno')
        await p.switch()
        alt.close.assert_awaited_once()
        self.assertEqual(await p.visual('schermo',24),'locale')

    async def test_revoca_durante_analisi(self):
        o=Occhi();o.reset(True);o.add(JPEG)
        async def late(*args):
            o.reset();return 'stale'
        with self.assertRaises(A.CancelledError):
            await o.decide(SimpleNamespace(visual=late),'schermo',100)

    async def test_due_parziali(self):
        ev=AsyncMock()
        async def helper(op,only,**kwargs):
            if op=='list':return {'windows':[dict(title='Prova',app='Campione',key='unico',focus=False)]}
            self.assertEqual((op,kwargs),('focus',{'win':'unico'}))
            self.assertEqual(only,10)
            return {'ok':True}
        with patch('sessione_visiva.helper',helper):
            z=Anticipo(ev,10)
            z.part('Apri campione')
            self.assertIsNone(z.task)
            z.part('Apri campione e controlla')
            await z.task
            ev.assert_awaited_once()
            z.reset()
            z.part('Apri campione');z.part('Apri campione anzi no')
            self.assertIsNone(z.task)

    async def test_puntatore_senza_clic(self):
        z=Anticipo(AsyncMock(),10)
        state=dict(title='Prova',app='Campione',key='unico',focus=True)
        btn=dict(kind='premi',name='Verde',id='verde',x=2,y=3,width=40,height=20)
        items=[btn]
        ops=[]
        async def helper(op,only,**kwargs):
            ops.append((op,only,kwargs))
            if op=='list':return {'windows':[state]}
            if op=='scan':return {'items':items}
            return {'ok':True}
        async def parziali():
            z.reset()
            ops.clear()
            z.part('Premi il pulsante verde')
            self.assertIsNone(z.task)
            z.part('Premi il pulsante verde nel laboratorio')
            if z.task:await z.task
            return [x[0] for x in ops]
        with patch('sessione_visiva.helper',helper),patch('agente_pc._ultimo_input',return_value=9):
            self.assertEqual(await parziali(),[])
            z.drive=True
            self.assertEqual(await parziali(),['list','scan','hover'])
            self.assertEqual(ops[-1],('hover',10,dict(win='unico',id='verde',since=9)))
            items.append(dict(btn,id='altro'))
            self.assertEqual(await parziali(),['list','scan'])
            items.pop()
            with patch('agente_pc._ultimo_input',side_effect=[9,10]):
                self.assertEqual(await parziali(),['list','scan'])
            state['focus']=False
            self.assertEqual(await parziali(),['list'])
            z.emit.assert_awaited_once()

    async def test_cambio_idea_durante_analisi(self):
        z=Anticipo(AsyncMock(),10)
        z.drive=True
        started=A.Event()
        async def helper(op,only,**params):
            started.set()
            await A.sleep(10)
        with patch('sessione_visiva.helper',helper),patch('agente_pc._ultimo_input',return_value=42):
            z.part('Premi Verde')
            z.part('Premi Verde e poi')
            await A.wait_for(started.wait(),1)
            task=z.task
            z.part('Premi Verde anzi no')
            await A.wait_for(task,1)
            self.assertIsNone(z.task)
            z.emit.assert_not_awaited()

    async def test_consenso_al_mouse_solo_per_sessione(self):
        session=Session(SimpleNamespace(closed=False,send_json=AsyncMock()))
        with patch('jarvis.arresto_globale',new_callable=AsyncMock):
            try:
                await session.configure(dict(mode='locale',drive='false'))
                self.assertFalse(session.agent.drive or session.early.drive)
                await session.configure(dict(mode='locale',drive=True))
                self.assertTrue(session.agent.drive and session.early.drive)
            finally:await session.stop()
            self.assertFalse(session.agent.drive or session.early.drive)

    def test_contesto(self):
        c=Contesto()
        self.assertEqual(c.goal('Test A'),'Test A')
        self.assertIn('Test A',c.goal('Anzi, prosegui'))
        c.clear()
        self.assertEqual(c.goal('Nuovo'),'Nuovo')
        c.asking=True
        self.assertIn('Nuovo',c.goal('Risposta'))
        self.assertEqual(c.goal('Esterno'),'Esterno')

    async def test_loopback(self):
        url,runner,closed=await serve()
        origin,token=url.split('/#')
        try:
            async with aiohttp.ClientSession() as c:
                async with c.get(origin+'/') as r:
                    self.assertNotIn(token,await r.text())
                    self.assertEqual(r.headers.get('Cache-Control'),'no-store')
                async with c.get(origin+'/jarvis.py') as r:self.assertEqual(r.status,404)
                with self.assertRaises(aiohttp.WSServerHandshakeError):
                    await c.ws_connect(origin+'/session',origin='https://invalid.example')
                async with c.ws_connect(origin+'/session',origin=origin) as ws:
                    await ws.send_str(token)
                    self.assertEqual((await ws.receive_json())['k'],'hello')
                    await ws.send_json(dict(k='start',mode='openai',consent=False))
                    self.assertEqual((await ws.receive_json())['k'],'fatal')
                    # Il collaudo di rete non riserva una scorciatoia sulla macchina dei test.
                    self.enterContext(patch('jarvis.arresto_globale',new_callable=AsyncMock))
                    await ws.send_json(dict(k='start',mode='locale',voice=False))
                    self.assertEqual((await ws.receive_json())['k'],'ready')
                    await ws.send_json(dict(k='stop'))
                    self.assertEqual((await ws.receive_json())['k'],'stopped')
                await A.wait_for(closed.wait(),3)
                with self.assertRaises(aiohttp.WSServerHandshakeError):
                    await c.ws_connect(origin+'/session',origin=origin)
        finally:await runner.cleanup()
