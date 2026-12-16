import asyncio
import base64
import io
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch,AsyncMock
from PIL import Image,ImageDraw
from agente_pc import Agente,Interrotto
from clic_visivo import clic,punto,possibile
from sessione_visiva import Occhi,Piano
from haru_locale import Haru

def scena():
    im=Image.new("RGB",(300,140),'white')
    ImageDraw.Draw(im).rectangle((95,30,205,110),fill='green')
    b=io.BytesIO()
    im.save(b,'PNG')
    return dict(ok=True,image=base64.b64encode(b.getvalue()).decode(),left=-1600,top=11,
                width=300,height=140,clientWidth=600,clientHeight=280,fingerprint='A'*64)

class Disegno(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.target=dict(x=500,y=500,nome='verde')
        self.w={'key':'test','title':'Forma','app':'Paint','focus':True}
        self.model=SimpleNamespace(visual=AsyncMock(return_value=json.dumps(self.target)))
        self.events=[]
        self.ops=[]
        async def emit(k,msg,**args):
            self.events.append(k)
            if k=='propostaPC':
                self.assertFalse(self.agent.approve('token-errato'))
                if len(self.events)==2:
                    self.assertTrue(base64.b64decode(args['preview']).startswith(b'\xff\xd8'))
                self.assertTrue(self.agent.approve(args['token']))
                self.assertFalse(self.agent.approve(args['token']))
        self.agent=Agente(Piano(self.model,Occhi()),emit,only=62)
        self.agent.drive=True

    async def prova(self,ok):
        async def bridge(op,only,**params):
            self.ops.append(op)
            self.assertEqual(only,62)
            if op=='snapshot':
                return scena()
            self.assertEqual(op,'visual')
            self.assertEqual(params,dict(x=-1300,y=151,win='test',since=3,fingerprint='A'*64))
            return ok if isinstance(ok,dict) else dict(ok=ok)
        with patch('clic_visivo.helper',bridge),patch('clic_visivo.attiva',AsyncMock(return_value=3)):
            self.agent.task=asyncio.create_task(clic(self.agent,'Clicca il rettangolo verde',self.w))
            return await self.agent.task

    async def test_un_solo_clic_con_anteprima(self):
        self.assertIn('Non posso verificarne',await self.prova(True))
        self.assertEqual(self.events,['propostaPC','propostaPC'])
        self.assertEqual(self.ops,['snapshot','visual','snapshot'])

    async def test_immagine_cambiata_nessun_retry(self):
        with self.assertRaises(Interrotto):await self.prova(False)
        self.assertEqual(self.ops,['snapshot','visual'])

    async def test_hover_bloccato_non_fa_retry(self):
        for reason,msg in (("hover","passaggio del mouse"),("unverified","non lo ripeterò")):
            self.ops.clear()
            self.events.clear()
            with self.assertRaisesRegex(Interrotto,msg):
                await self.prova(dict(ok=False,reason=reason))
            self.assertEqual(self.ops,['snapshot','visual'])

    async def test_interruzione_durante_il_movimento(self):
        for come in ('stop','revoca','modello'):
            self.events.clear()
            avvio=asyncio.Event()
            fermato=asyncio.Event()
            async def bridge(op,only,**params):
                if op=='snapshot':
                    return scena()
                self.assertEqual(op,'visual')
                avvio.set()
                try:
                    await asyncio.sleep(4)
                    self.fail("Il movimento non è stato interrotto")
                finally:
                    fermato.set()

            self.agent.drive=True
            with patch('clic_visivo.helper',bridge),patch('clic_visivo.attiva',AsyncMock(return_value=3)):
                task=asyncio.create_task(clic(self.agent,'Clicca il rettangolo verde',self.w))
                self.agent.task=task
                await asyncio.wait_for(avvio.wait(),1)
                if come=='stop':
                    self.agent.stop()
                elif come=='revoca':
                    self.agent.drive=False
                else:
                    self.agent.m.gen+=1
                with self.assertRaises(asyncio.CancelledError if come=='stop' else Interrotto):
                    await asyncio.wait_for(task,1)
                self.assertTrue(fermato.is_set())

    async def test_revoca_durante_modello(self):
        async def cambia(*args):
            self.agent.drive=False
            return json.dumps(self.target)
        self.model.visual.side_effect=cambia
        with self.assertRaises(Interrotto):await self.prova(True)
        self.assertEqual(self.ops,['snapshot'])

    async def test_limiti(self):
        for req in ('Che cosa vedi?', 'Premi Invia', 'Clicca elimina', 'Seleziona password'):
            self.assertFalse(possibile(self.agent,req))
        self.agent.m.alt=SimpleNamespace(cloud=True)
        self.assertFalse(possibile(self.agent,'Premi Verde'))
        self.agent.m.images=True
        self.assertTrue(possibile(self.agent,'Premi Verde'))
        self.agent.ponte=True
        self.assertFalse(possibile(self.agent,'Premi Verde'))
        for d in (dict(x=True),dict(y=-10),dict(x=1000),dict(nome='acquista'),dict(run='b')):
            with self.assertRaises(Interrotto):punto({**self.target,**d},scena())

    async def test_stop_attesa(self):
        self.agent.emit=AsyncMock()
        self.agent.task=asyncio.create_task(clic(self.agent,'Clicca il rettangolo verde',self.w))
        await asyncio.sleep(.01)
        self.assertIsNotNone(self.agent.pending)
        task=self.agent.task
        self.agent.stop()
        with self.assertRaises(asyncio.CancelledError):await task
        self.model.visual.assert_not_awaited()

    async def test_haru_modello_assente(self):
        events=AsyncMock()
        h=Haru(events,model="nessun-modello-del-test")
        h.start()
        await h.task
        self.assertFalse(h.ready)
        self.assertEqual(events.await_args.args[0],'duplexErrore')
