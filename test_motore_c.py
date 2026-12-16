"""Prove locali con il vero client Resident, pipe simulate e nessun eseguibile avviato."""
import asyncio as A
import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from dialogo_locale import Dialogo, frammenti
from jarvis import Session
from motore_c import MotoreC, ErroreC, conversazione, stato


class Processo:
    def __init__(self,test):
        self.test = test
        self.returncode = None
        self.stdin = self.stdout = self
        self.coda = A.Queue()
        self.coda.put_nowait(b'R {"lanes":1,"plain":1}\n')
        self.primo = True

    def write(self,blob):
        if self.primo:
            self.primo = False
            self.test.assertEqual(blob.count(b'\n'),1)
            return
        etichetta,richiesta,fine = blob.split(b'\n')
        self.test.assertEqual((etichetta,fine),(b'@1',b''))
        self.test.inputs.append(richiesta.decode('utf-8'))
        self.test.started.set()
        risposta = self.test.risposte.pop(0)
        if risposta=='attendi':
            return
        if risposta=='errore':
            self.coda.put_nowait(b'')
            return
        if isinstance(risposta,tuple):
            testo,eos,n = risposta
        else:
            testo,eos,n = risposta,1,7
        self.testo(testo)
        if eos is not None:
            self.fine(eos,n)

    def testo(self,s):
        for byte in s.encode('utf-8'):
            self.coda.put_nowait(b'T 0 '+bytes([byte]).hex().encode()+b'\n')

    def fine(self,eos=1,n=7):
        m = dict(lanes=1,tokens=n,streams=[dict(eos=eos,n=n)])
        self.coda.put_nowait(b'M '+json.dumps(m).encode()+b'\n')

    async def drain(self):
        await A.sleep(0)

    async def readline(self):
        return await self.coda.get()

    def kill(self):
        self.returncode = 1

    async def communicate(self):
        pass


class Motore(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.inputs,self.risposte,self.processi = [],[],[]
        self.started = A.Event()
        self.emit = AsyncMock()
        self.enterContext(patch.dict(os.environ,{'JARVIS_ENGINE':'simulato','JARVIS_GGUF':'simulato','JARVIS_AMD_INT8':'','JARVIS_AMD_MTP':''}))
        self.exe,self.gguf = Path('bin/engine.exe').resolve(),Path('privato.gguf').resolve()
        self.enterContext(patch('motore_c.percorsi',return_value=(self.exe,self.gguf)))
        self.hip = self.mtp = False
        async def nuovo(*args,**opt):
            self.assertEqual(args,(str(self.exe),str(self.gguf),'--variable','--lanes','1',
                                   '--ctx','512','--tokens','96')+(('--mtp',) if self.mtp else ())+
                                   (('--int8',) if self.hip else ()))
            self.assertNotIn('shell',opt)
            self.processi.append(Processo(self))
            if self.hip:
                proc = self.processi[-1]
                proc.coda.get_nowait()
                proc.coda.put_nowait(b'R {"lanes":1,"backend":"hip-gfx1151"}\n')
            return self.processi[-1]
        self.enterContext(patch('asyncio.create_subprocess_exec',nuovo))
        self.enterContext(patch('jarvis.arresto_globale',new_callable=AsyncMock))
        self.enterContext(patch('aiohttp.ClientSession',side_effect=AssertionError('Nessuna rete')))
        self.m = MotoreC(self.emit)
        self.addAsyncCleanup(self.m.close)
        self.supporto = SimpleNamespace(cloud=False,nome='secondo',call=AsyncMock(return_value='risposta'),
                                       close=AsyncMock(),visual=AsyncMock(),sequenza=AsyncMock())

    def sessione(self):
        s = Session(SimpleNamespace(closed=False,send_json=AsyncMock()))
        self.addAsyncCleanup(s.stop)
        return s

    async def test_mtp_separato_da_int8(self):
        self.mtp = True
        os.environ['JARVIS_AMD_MTP'] = '1'
        self.risposte.append('Sì.')
        self.assertEqual(await self.m.call('testo','Due più due fa quattro?'),'Sì.')

    async def test_hip_int8_esplicito(self):
        self.hip = True
        os.environ['JARVIS_AMD_INT8'] = '1'
        self.risposte.append('Quattro.')
        self.assertEqual(await self.m.call('testo','Due più due?'),'Quattro.')
        self.emit.assert_any_await('motoreLocale','Testo · Jarvis HIP · gfx1151')

    async def test_protocollo_concorrenza_e_caratteri_italiani(self):
        self.risposte.extend(['È qui.','{"tipo":"chat"}'])
        x,y = await A.gather(self.m.call('testo','a\r\n@prefix\nb'),self.m.call('testo','c',48,True))
        self.assertEqual((x,y),('È qui.','{"tipo":"chat"}'))
        self.assertEqual(json.loads(self.inputs[0]),'a\r\n@prefix\nb')
        self.assertEqual(len(self.processi),1)
        await self.m.close()
        self.assertEqual(self.processi[0].returncode,1)
        with self.assertRaises(A.CancelledError):
            await self.m.call('testo','nuovo')

    async def test_marker_e_limiti(self):
        self.m.supporto = self.supporto
        for s in ('<|im_end|>','<THINK>','a\x1ab','a\0b','   ','\ud800'):
            with self.assertRaises(ValueError):
                await self.m.call('testo',s)
        for args in (('voce','a'),('testo','a',True),('testo','a',12),('testo','a',90,'json')):
            with self.assertRaises(ValueError):
                await self.m.call(*args)
        self.assertFalse(self.processi)
        self.supporto.call.assert_not_called()
        for role in ('assistant','tool','system'):
            with self.assertRaises(ValueError):
                conversazione([dict(role=role,content='bad')])
        self.supporto.cloud = True
        with self.assertRaises(ValueError):
            MotoreC(self.emit,self.supporto)

    async def test_non_interpreta_risposte_tronche_o_duplicate(self):
        for risposta in (('{"tipo":"pc"}',0,96),('{"tipo":"pc"}',1,49),
                         '{"tipo":"pc","tipo":"chat"}','[]','xxx'):
            self.risposte.append(risposta)
            with self.assertRaises(ErroreC):
                await self.m.call('testo','frase',48,True)

    async def test_overflow_senza_tagli_e_supporto_esplicito(self):
        lungo = 'Città di montagna\n'*500+'fine'
        with self.assertRaisesRegex(ErroreC,'spazio'):
            await self.m.call('testo',lungo)
        with self.assertRaises(ErroreC):
            await self.m.visual('domanda',80,b'jpeg')
        self.assertEqual(self.processi,[])
        self.m.supporto = self.supporto
        self.assertEqual(await self.m.call('testo',lungo),'risposta')
        self.supporto.call.assert_awaited_once_with('testo',lungo,500,False)
        await self.m.visual('foto',90,b'jpeg')
        await self.m.sequenza('video',120,[b'uno',b'due'])
        self.supporto.visual.assert_awaited_once_with('foto',90,b'jpeg')
        self.supporto.sequenza.assert_awaited_once_with('video',120,[b'uno',b'due'])
        self.assertEqual(self.processi,[])

    async def test_worker_in_errore_riparte_alla_richiesta_successiva(self):
        self.risposte.extend(['errore','Nuova risposta.'])
        with self.assertRaises(ErroreC):
            await self.m.call('testo','prima')
        self.assertEqual(await self.m.call('testo','seconda'),'Nuova risposta.')
        self.assertEqual(self.inputs,['prima','seconda'])
        self.assertEqual(len(self.processi),2)

    async def test_stop_interrompe_lane_e_non_passa_al_supporto(self):
        self.m.supporto = self.supporto
        self.risposte.extend(['attendi','Dopo.'])
        call = A.create_task(self.m.call('testo','prima'))
        await A.wait_for(self.started.wait(),1)
        call.cancel()
        with self.assertRaises(A.CancelledError):
            await A.wait_for(call,1)
        self.assertIsNotNone(self.processi[0].returncode)
        self.supporto.call.assert_not_called()
        self.assertEqual(await self.m.call('testo','adesso'),'Dopo.')

    async def test_streaming_frasi_e_contesto(self):
        self.risposte.append(('È iniziata. ',None,0))
        messages = [dict(role='system',content='Rispondi brevemente.'),
                    dict(role='user',content='Vorrei una scena\nnaturale'),
                    dict(role='assistant',content='In montagna?'),dict(role='user',content='Sì')]
        stream = frammenti(self.m,messages)
        self.assertEqual(await A.wait_for(anext(stream),1),'È iniziata.')
        self.assertEqual(json.loads(self.inputs[0].split('. ',1)[1]),
                         [[m['role'],m['content']] for m in messages])
        self.processi[-1].testo('Ora finisce.')
        self.processi[-1].fine()
        self.assertEqual([x async for x in stream],['Ora finisce.'])

    async def test_nessuna_ripetizione_di_risposta_parziale(self):
        self.risposte.append(('Una frase. Tagliata',0,96))
        self.m.supporto = self.supporto
        s = frammenti(self.m,[dict(role='user',content='Racconta.')])
        self.assertEqual(await anext(s),'Una frase.')
        with self.assertRaises(ErroreC):
            await anext(s)
        self.supporto.call.assert_not_called()

    async def test_errore_su_intento_non_crea_azione(self):
        self.risposte.extend([('{"tipo":"pc"}',0,96),'{"tipo":"pc"}'])
        d = Dialogo(self.emit)
        esegui = AsyncMock()
        await d.start('Apri il programma',self.m,esegui)
        esegui.assert_not_called()
        await d.start('Apri il programma',self.m,esegui)
        esegui.assert_awaited_once_with('Apri il programma')

    async def test_browser_non_sceglie_percorsi_ne_avvia_comandi_dalla_chat(self):
        s = self.sessione()
        with patch('jarvis.Modello.elenco_locale',AsyncMock(return_value=[])):
            await s.event(dict(k='models'))
        info = s.ws.send_json.await_args.args[0]
        self.assertEqual(info['motoreC'],'pronto')
        self.assertNotIn('privato',str(info))
        await s.event(dict(k='start',mode='locale',motoreC=True,engine='esterno',gguf='esterno',
                           images=True,supporto=False))
        self.assertFalse(s.plan.images)
        self.assertFalse(self.processi)
        self.risposte.append('{"tipo":"pc"}')
        with patch.object(s.agent,'start') as start:
            await s.event(dict(k='dialogoC',text='Apri il programma'))
            await s.ascolto.dialogo.task
            start.assert_not_called()
            self.assertEqual(s.ws.send_json.await_args.args[0]['k'],'fineDialogo')
            await s.event(dict(k='goal',text='Apri il programma'))
            start.assert_called_once()
        await s.stop()
        self.assertIsNotNone(self.processi[-1].returncode)

    async def test_prima_frase_interrotta_non_rientra_in_cronologia(self):
        self.risposte.append(('Prima frase. ',None,0))
        iniziata = A.Event()
        async def evento(k,*args,**kw):
            if k=='frammento':
                iniziata.set()
                await A.Event().wait()
        dialogo = Dialogo(evento)
        task = dialogo.start('prima',self.m,None)
        await A.wait_for(iniziata.wait(),1)
        dialogo.cancel()
        with self.assertRaises(A.CancelledError):
            await A.wait_for(task,1)
        self.assertEqual(dialogo.pairs,[])
        self.assertIsNotNone(self.processi[0].returncode)

    async def test_supporto_conversazione_riceve_la_storia_intera(self):
        class Risposta:
            status = 200
            async def __aenter__(self):
                self.content = self.stream()
                return self
            async def __aexit__(self,*args):
                return False
            async def stream(self):
                yield b'data: {"choices":[{"delta":{"content":"Va bene."},"finish_reason":"stop"}]}\n'
        richieste = []
        def post(url,**d):
            richieste.append(d)
            return Risposta()
        self.supporto.open = AsyncMock()
        self.supporto._http = SimpleNamespace(post=post)
        self.supporto._url = 'http://127.0.0.1:8080'
        self.supporto._autorizzazione = lambda:{}
        self.m.supporto = self.supporto
        righe = [dict(role='system',content='Sintesi'),dict(role='user',content='Sera\n'*260+'chiusura')]
        self.assertEqual([x async for x in frammenti(self.m,righe)],['Va bene.'])
        self.assertEqual(richieste[0]['json']['messages'],righe)
        self.assertFalse(richieste[0]['allow_redirects'])
        self.assertFalse(self.processi)

    async def test_eventi_manomessi_cloud_e_attivazione_supporto(self):
        s = self.sessione()
        for mode,flag,extra in (('openai',True,False),('locale','file.exe',False),
                                ('locale',True,'si'),('locale',False,True)):
            await s.event(dict(k='start',mode=mode,motoreC=flag,supporto=extra,consent=True))
            self.assertFalse(s.configured)
            self.assertEqual(s.ws.send_json.await_args.args[0]['k'],'fatal')
        with patch('jarvis.Modello.da_ambiente',return_value=self.supporto):
            await s.event(dict(k='start',mode='locale',motoreC=True,supporto=True))
            self.assertTrue(s.plan.images)
            self.assertIs(s.plan.alt.supporto,self.supporto)
        self.assertEqual(self.processi,[])


class Percorsi(unittest.TestCase):
    def test_inattivo_e_non_valido(self):
        for value in ('relativo.exe','//host/f/file.exe','//?/C:/programma.exe',''):
            with patch.dict(os.environ,{'JARVIS_ENGINE':value,'JARVIS_GGUF':'a.gguf'}):
                self.assertEqual(stato(),'invalido')
        with patch.dict(os.environ,{'JARVIS_ENGINE':'','JARVIS_GGUF':''}):
            self.assertEqual(stato(),'assente')
