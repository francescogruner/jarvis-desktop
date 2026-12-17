"""Finestra e puntatore durante il parlato. Nessuna chiamata a Windows o alla rete."""
import asyncio as A
import unittest
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace
from sessione_visiva import Anticipo

class Parlato(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.z=Anticipo(AsyncMock(),42)
        self.z.drive=True
        self.win=dict(app='Esempio',title='Documento',key='test',focus=False)
        self.item=dict(name='Mostra anteprima',id='p',kind='premi',x=2,y=3,width=40,height=20)
        self.ops=[]
        async def bridge(op,only,**data):
            self.assertEqual(only,42)
            self.ops.append(op)
            if op=='list':return {'windows':[self.win.copy()]}
            if op=='scan':return {'items':[self.item]}
            if op=='focus':self.win['focus']=True
            if op=='hover':self.assertEqual(data,dict(win='test',id='p',since=88))
            return {'ok':True}
        for p in (patch('sessione_visiva.helper',bridge),patch('agente_pc._ultimo_input',return_value=88)):
            p.start()
            self.addCleanup(p.stop)

    async def parziali(self,s):
        self.z.part(s)
        self.z.part(s+' per favore')
        if self.z.task:await self.z.task

    async def test_puntatore_indipendente(self):
        self.z.indipendente=True
        self.z.preview=AsyncMock(return_value=True)
        await self.parziali('Jarvis puoi aprire Esempio e poi premi mostra anteprima')
        self.assertEqual(self.ops,['list','list','focus','list','scan'])
        self.z.preview.assert_awaited_once_with('test',self.item)

    async def test_apri_e_punta(self):
        await self.parziali('Jarvis puoi aprire Esempio e poi premi mostra anteprima')
        self.assertEqual(self.ops,['list','list','focus','list','scan','hover'])
        self.assertEqual(self.z.emit.await_count,2)

    async def test_revisione_di_una_congiunzione(self):
        for suffix in ('', ' ed', ' e dimmi', ' e dimmi quali appuntamenti'):
            self.z.part('Mostra Esempio e poi premi mostra anteprima'+suffix)
            if self.z.task:await self.z.task
        self.assertEqual(self.ops.count('hover'),1)
        self.assertEqual(self.ops.count('focus'),1)
        self.z.part('Anzi no')
        self.assertIsNone(self.z.task)

    async def test_linguaggio_libero(self):
        m=self.z.model=SimpleNamespace(cloud=False,call=AsyncMock(return_value='{"finestra":"esempio"}'))
        await self.parziali('Portami ora dentro esempio')
        self.assertEqual(self.ops,['list','list','focus'])
        self.assertNotIn('Documento',m.call.call_args.args[1])
        self.assertNotIn('anteprima',m.call.call_args.args[1])

    async def test_no_dati_cloud_o_inventati(self):
        for cloud,out in [(True,'{"finestra":"esempio"}'),(False,'{"finestra":"altro"}'),
                          (False,'{"premi":"esempio"}'),(False,'{"finestra":"esempio","clic":true}')]:
            self.z.reset()
            m=self.z.model=SimpleNamespace(cloud=cloud,call=AsyncMock(return_value=out))
            await self.parziali('Portami ora dentro esempio')
            if cloud:m.call.assert_not_called()
            self.assertEqual(self.ops,[])

    async def test_correzione(self):
        start=A.Event()
        async def late(*args):
            start.set()
            await A.sleep(6)
            return '{"finestra":"esempio"}'
        self.z.model=SimpleNamespace(cloud=False,call=late)
        self.z.part('Portami ora dentro esempio')
        self.z.part('Portami ora dentro esempio e leggi')
        await A.wait_for(start.wait(),.8)
        task=self.z.task
        self.z.part('Portami ora dentro esempio anzi lascia stare')
        await A.wait_for(task,.5)
        self.assertEqual(self.ops,[])

    async def test_finestra_errata(self):
        self.z.focused='altra'
        self.win['focus']=True
        await self.parziali('Apri Esempio e premi mostra anteprima')
        self.assertNotIn('hover',self.ops)
        self.assertNotIn('scan',self.ops)

    async def test_senza_mouse(self):
        self.z.drive=False
        await self.parziali('Apri Esempio e premi mostra anteprima')
        self.assertEqual(self.ops,['list','list','focus'])
