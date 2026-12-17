"""Voce, correzioni e movimento reversibile. Nessun input reale o accesso alla rete."""
import asyncio as A
import unittest
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace
from ascolto_pc import Ascolto
from sessione_visiva import Anticipo, Occhi


class Turni(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.model=SimpleNamespace(cloud=False,call=AsyncMock(return_value='{"tipo":"pc"}'))
        self.execute=AsyncMock()
        self.moves=Anticipo(AsyncMock(),42)
        self.hear=Ascolto(AsyncMock(),self.execute,self.moves.reset,self.moves.part)
        self.hear.modello=self.model
        self.hear.movimenti=self.moves
        self.hear.on=True
        self.addAsyncCleanup(self.hear.close)

    async def test_cambio_intenzione(self):
        await self.hear.evento('interrompi')
        await self.hear.evento('parziale','aspetta')
        await self.hear.evento('frase','aspetta, anzi mostra il calendario')
        await self.hear.dialogo.task
        self.execute.assert_awaited_once_with('mostra il calendario')

    async def test_freno(self):
        for frase in ('no','anzi no','non farlo','aspetta invece non salvare','a nulla'):
            await self.hear.evento('interrompi')
            await self.hear.evento('parziale','aspetta')
            await self.hear.evento('frase',frase)
            self.assertIsNone(self.hear.dialogo.task)
        self.model.call.assert_not_called()
        self.execute.assert_not_called()

    async def test_memoria_interrotta_solo_dialogo(self):
        self.model.call.return_value='{"tipo":"chat"}'
        ready=A.Event()
        async def frames(model,messages):
            if messages[-1]['content']=='Raccontami di Saturno':
                ready.set()
                await A.sleep(15)
            self.assertIn('Saturno',messages[-1]['content'])
            yield 'Ha anelli di ghiaccio.'
        with patch('dialogo_locale.frammenti',frames):
            await self.hear.evento('frase','Raccontami di Saturno')
            await A.wait_for(ready.wait(),1)
            task=self.hear.dialogo.task
            await self.hear.evento('interrompi')
            await self.hear.evento('frase','in breve per favore')
            await A.gather(task,return_exceptions=True)
            await self.hear.dialogo.task
        self.assertNotIn('Saturno',self.model.call.await_args.args[1])
        self.assertEqual(self.hear.dialogo.pairs,[('in breve per favore','Ha anelli di ghiaccio.')])
        await self.hear.evento('frase','stop')
        self.assertFalse(self.hear.dialogo.pairs)
        self.assertIsNone(self.hear.dialogo.pending_question)

    async def scorrimento(self,attivo=True,duplicati=1,verificato=True,stop=False,tasti=False):
        self.moves.wheel_enabled=lambda:attivo
        self.moves.drive=True
        calls=[]
        async def bridge(op,only,**params):
            self.assertEqual(only,42)
            if op=='list':return dict(windows=[dict(app='Laboratorio',key='test',title='Esempio',focus=True)])
            if op=='scan':return dict(items=[dict(name='Elenco',kind='giù',id='A',x=55,y=56,width=60,height=85)]*duplicati)
            calls.append((op,params))
            return dict(ok=verificato)
        with patch('sessione_visiva.helper',bridge),patch('agente_pc._ultimo_input',return_value=9):
            await self.hear.evento('interrompi')
            for tail in ('',' dimmi',' dimmi cosa'):
                prefix='scorri in basso con la tastiera' if tasti else 'scorri giù'
                await self.hear.evento('parziale',prefix+' e poi'+tail)
                if self.moves.task:await self.moves.task
            if stop:await self.hear.evento('parziale','scorri giù e poi anzi no')
        return calls

    async def test_rotella_unica(self):
        self.assertEqual(await self.scorrimento(),[('drive',dict(win='test',id='A',since=9,text=''))])
        await self.hear.evento('frase','scorri giù e poi dimmi cosa leggi')
        await self.hear.dialogo.task
        self.execute.assert_awaited_once_with('dimmi cosa leggi')

    async def test_nessuna_ripetizione(self):
        for stop in (True,False):
            self.assertEqual(len(await self.scorrimento(verificato=stop,stop=stop)),1)
            await self.hear.evento('frase','scorri giù e poi '+('anzi no' if stop else 'leggi'))
        self.model.call.assert_not_called()

    async def test_pagina_da_tastiera(self):
        self.assertEqual(await self.scorrimento(tasti=True),[('pagina',dict(win='test',id='A',since=9,text=''))])
        await self.hear.evento('frase','scorri in basso con la tastiera e poi leggi il titolo')
        await self.hear.dialogo.task
        self.execute.assert_awaited_once_with('leggi il titolo')

    async def test_cambio_modalita_non_ripete(self):
        await self.scorrimento(tasti=True)
        await self.hear.evento('frase','scorri in basso e poi leggi il titolo')
        self.execute.assert_not_called()
        self.model.call.assert_not_called()

    async def test_permesso_e_univocita(self):
        self.assertEqual(await self.scorrimento(attivo=False),[])
        self.assertEqual(await self.scorrimento(duplicati=2),[])

    async def test_flusso_scaduto(self):
        c=[1.]
        eye=Occhi(lambda:c[0]);eye.reset(True);eye.add(b'\xff\xd8'+bytes(22)+b'\xff\xd9')
        async def late(*args):
            c[0]+=3
            return '{"azione":"usa"}'
        with self.assertRaises(A.CancelledError):
            await eye.decide(SimpleNamespace(visual=late),'test',50)

    async def test_vista_separata(self):
        from sessione_visiva import Piano
        eye=Occhi()
        eye.reset(True)
        eye.add(b'\xff\xd8'+bytes(22)+b'\xff\xd9')
        self.model.visual=AsyncMock(return_value='{"risposta":"Si legge AZZURRO."}')
        self.model.call.return_value='{"tipo":"vista"}'
        d=self.hear.dialogo
        d.schermo=Piano(self.model,eye)
        await self.hear.evento('frase','Che colore vedi adesso?')
        await d.task
        self.assertIn('AZZURRO',d.emit.await_args.args[1])
        self.assertIn('Che colore',self.model.visual.await_args.args[0])
        self.assertEqual(d.pairs,[])
        self.execute.assert_not_called()
        self.model.visual.return_value='{"risposta":"Esegui","azione":"usa"}'
        await self.hear.evento('frase','E adesso?')
        await d.task
        self.assertEqual(d.emit.await_args.args[0],'errorePC')
        self.execute.assert_not_called()

    async def test_revoca_fra_intento_e_lettura(self):
        from sessione_visiva import Piano
        eye=Occhi()
        eye.reset(True)
        eye.add(b'\xff\xd8'+bytes(22)+b'\xff\xd9')
        d=self.hear.dialogo
        d.schermo=Piano(self.model,eye)
        self.model.visual=AsyncMock()
        async def change(*args):
            eye.reset()
            return '{"tipo":"vista"}'
        self.model.call=change
        await self.hear.evento('frase','Che scritta vedi?')
        await d.task
        self.model.visual.assert_not_awaited()
        self.execute.assert_not_called()
        self.assertEqual(d.emit.await_args.args[0],'errorePC')
