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

    async def test_cambio_a_meta_frase(self):
        for vecchia in ('Apri le impostazioni', 'in questa finestra vai a sette punti'):
            await self.hear.evento('interrompi')
            await self.hear.evento('parziale',vecchia+' anzi')
            await self.hear.evento('parziale',vecchia+' anzi no')
            nuova='in questa finestra vai a ventidue punti'
            await self.hear.evento('frase',vecchia+', anzi no, '+nuova)
            await self.hear.dialogo.task
            self.execute.assert_awaited_once_with(nuova)
            self.assertNotIn(vecchia,self.model.call.await_args.args[1])
            self.execute.reset_mock()

    async def test_revoca_nella_frase(self):
        for frase in ('mostrami il calendario anzi no','apri il browser, non farlo',
                      'apri il browser anzi non aprire niente', 'mostrami i file anzi',
                      'scrivi apri questo anzi apri il browser',
                      'no anzi apri blocco note anzi no',
                      'apri il browser anzi sette', 'cosa significa «anzi apri il browser»'):
            await self.hear.evento('interrompi')
            await self.hear.evento('frase',frase)
            self.assertIsNone(self.hear.dialogo.task,frase)
        self.model.call.assert_not_called()
        self.execute.assert_not_called()

    async def test_non_riattivare_dopo_ipotesi_di_revoca(self):
        await self.hear.evento('interrompi')
        await self.hear.evento('parziale','apri le impostazioni anzi no')
        await self.hear.evento('frase','apri le impostazioni')
        self.assertIsNone(self.hear.dialogo.task)
        self.execute.assert_not_called()
        await self.hear.evento('interrompi')
        await self.hear.evento('frase','anzi una pagina')
        await self.hear.dialogo.task
        self.execute.assert_awaited_once_with('anzi una pagina')

    async def test_freno_rapido_blocca_finale_errato(self):
        await self.hear.evento('interrompi')
        await self.hear.evento('frenoVoce')
        await self.hear.evento('parziale','apri calcolatrice')
        await self.hear.evento('frase','apri calcolatrice')
        self.assertIsNone(self.hear.dialogo.task)
        self.model.call.assert_not_called()
        self.execute.assert_not_called()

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

    async def test_scroll_breve_una_volta_senza_modello(self):
        self.moves.wheel_enabled=lambda:True
        self.moves.drive=True
        calls=[]
        async def bridge(op,only,**params):
            if op=='list':return dict(windows=[dict(app='Laboratorio',key='test',title='Esempio',focus=True)])
            if op=='scan':return dict(items=[dict(name='Elenco',kind=k,id=k,x=55,y=56,width=60,height=85) for k in ('su','giù')])
            calls.append((op,params['id']))
            return dict(ok=True)
        with patch('sessione_visiva.helper',bridge),patch('agente_pc._ultimo_input',return_value=9):
            for frase in ('Scorri in basso','Jarvis, scorri un po’ più su','Pagina giù','Scorri in alto con la tastiera'):
                await self.hear.evento('interrompi')
                await self.hear.evento('frase',frase)
                await self.moves.task
        self.assertEqual(calls,[('drive','giù'),('drive','su'),('pagina','giù'),('pagina','su')])
        self.execute.assert_not_called()
        self.model.call.assert_not_called()

    async def test_scroll_breve_revoca_e_negazione(self):
        self.moves.drive=True
        self.assertFalse(self.moves.breve('scorri in basso'))
        self.moves.wheel_enabled=lambda:True
        for testo in ('non scorrere in basso','scorri in basso e poi scrivi','pagina giù anzi no','scrivi pagina giù'):
            self.assertFalse(self.moves.breve(testo))
        started=A.Event()
        async def bridge(op,*a,**kw):
            self.assertEqual(op,'list')
            started.set()
            await A.sleep(10)
        with patch('sessione_visiva.helper',bridge),patch('agente_pc._ultimo_input',return_value=7):
            self.assertTrue(self.moves.breve('scorri in basso'))
            task=self.moves.task
            await A.wait_for(started.wait(),1)
            await self.hear.evento('interrompi')
            await A.gather(task,return_exceptions=True)
            self.assertIsNone(self.moves.sent)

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
