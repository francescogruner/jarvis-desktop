"""Solo dati sintetici. Il ponte desktop e il modello non vengono attivati."""
import asyncio
import base64
import io
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from PIL import Image, ImageDraw, ImageFont, ImageOps
from agente_pc import Agente, Interrotto, VIETATO
from clic_visivo import RISCHIO, rapido
from navigazione_visiva import intento, trova, parole
from sessione_visiva import Piano, Occhi


GOAL = 'Jarvis, clicca su pagina successiva.'


def esempio(tipo='pagina', valore='2'):
    im = Image.new('RGB',(950,560),'white')
    d = ImageDraw.Draw(im)
    lines = {'pagina':('Pagina precedente', 'Pagina '+valore+' di 7', 'Pagina successiva'),
             'zoom':('Zoom -',valore+'%', 'Zoom +'),
             'media':('Precedente',valore, 'Successivo')}
    words = []
    for x,label in zip((160,475,790),lines[tipo]):
        d.rectangle((x-135,430,x+135,500),fill='#214781')
        d.text((x-45,455),label,fill='white')
        words.append((label,x-60,455,120,20))
    if tipo=='media':
        words.append(('01:10 / 03:11',400,375,150,20))
    return im,words


def video(im):
    stream = io.BytesIO()
    im.save(stream,'JPEG',quality=76)
    return stream.getvalue()


def schermata(im,lettera):
    b = io.BytesIO()
    im.save(b,'PNG')
    return dict(ok=True,image=base64.b64encode(b.getvalue()).decode(),left=-2000,top=11,
                width=950,height=560,clientWidth=1900,clientHeight=1120,fingerprint=lettera*64)


def seleziona(esempio,goal=GOAL,dopo=False):
    return trova(*esempio,intento(goal),VIETATO,RISCHIO,dopo=dopo)


class Riconoscimento(unittest.IsolatedAsyncioTestCase):
    def test_solo_griglia_di_navigazione_coerente(self):
        for tipo, comando, prima, dopo, sbagliato in (
            ('pagina','Pagina precedente','2','1','3'), ('pagina','Pagina successiva','6','7','5'),
            ('zoom','Zoom meno','100','90','110'),('zoom','Zoom +','100','125','90'),
            ('media','Riproduci','Riproduci','Pausa','Riproduci'), ('media','Pausa','Pausa','Riproduci','Pausa'),
        ):
            with self.subTest(comando=comando):
                goal = 'Premi il pulsante «'+comando+'»'
                a = seleziona(esempio(tipo,prima),goal)
                self.assertIsNotNone(a)
                self.assertTrue(a.verificato(seleziona(esempio(tipo,dopo),goal,True)))
                self.assertFalse(a.verificato(seleziona(esempio(tipo,sbagliato),goal,True)))
        self.assertIsNone(seleziona(esempio('pagina','7')))
        im,words = esempio('media','Riproduci')
        self.assertIsNone(seleziona((im,words[:-1]),'Premi Riproduci'))

    def test_azioni_rischiose_richieste_composte_e_ambiguita(self):
        for goal in ('Premi Invia','Tocca acquista','Premi OK','Clicca Annulla','Clicca elimina',
                     'Premi conferma','Scrivi avanti','Clicca aggiorna','Premi Avanti ed elimina',
                     'Non premere Zoom +','Clicca su pagina successiva due volte','Clicca su Play\nPausa'):
            self.assertIsNone(intento(goal))
        im,words = esempio()
        for testo in ('Conferma','Invia','Abbonati','Password','Firma','Sicurezza','Acquista',
                      'Elimina','Install','Pagina successiva','HTTPS','Pay'):
            self.assertIsNone(seleziona((im, words+[(testo,110,120,200,20)])))
        self.assertIsNone(seleziona((im,words[1:])))
        self.assertIsNone(seleziona((Image.new('RGB',im.size,'white'),words)))
        self.assertIsNone(seleziona((im,[('Indietro',100,455,120,20),('2 di 7',415,455,120,20),
                                      ('Avanti',730,455,120,20)]),'Premi Avanti'))

    @unittest.skipUnless(Path('C:/Windows/Fonts/segoeui.ttf').is_file(), 'Font Windows assente')
    async def test_ocr_windows_in_memoria_su_due_fotogrammi_sintetici(self):
        im = Image.new('RGB',(950,560),'white')
        d = ImageDraw.Draw(im)
        font = ImageFont.truetype('C:/Windows/Fonts/segoeui.ttf',25)
        d.text((480,80),'Atlante delle regioni',font=font,fill='black',anchor='mm')
        for x,label in ((160,'Pagina precedente'), (790,'Pagina successiva')):
            d.rounded_rectangle((x-135,430,x+135,500),radius=10,fill='#214781')
            d.text((x,465),label,font=font,fill='white',anchor='mm')
        d.text((475,465),'Pagina 2 di 7',font=font,fill='black',anchor='mm')
        try:
            a = await parole(im)
            b = await parole(ImageOps.autocontrast(im.convert('L')).convert('RGB'))
        except ImportError:
            self.skipTest('WinRT OCR opzionale assente')
        if not a:
            self.skipTest('Lingue OCR non disponibili')
        target = seleziona((im,a))
        self.assertIsNotNone(target)
        self.assertTrue(target.coerente(seleziona((im,b))))
        self.assertLessEqual(abs(target.x-790),4)
        for comando, left, middle, right in (
            ('Zoom +','Zoom -','Scala 100%','Zoom +'),
            ('Riproduci','Precedente','Riproduci','Successivo'),
            ('Pausa','Precedente','Pausa','Successivo'),
        ):
            with self.subTest(comando=comando):
                d.rectangle((0,350,949,559),fill='white')
                if left=='Precedente':
                    d.text((475,390),'01:10 / 03:11',font=font,fill='black',anchor='mm')
                for x,label in zip((160,475,790),(left,middle,right)):
                    if x==475 and '%' in label:
                        d.text((x,465),label,font=font,fill='black',anchor='mm')
                    else:
                        d.rounded_rectangle((x-135,430,x+135,500),radius=10,fill='#214781')
                        d.text((x,465),label,font=font,fill='white',anchor='mm')
                for frame in (im,ImageOps.autocontrast(im.convert('L')).convert('RGB')):
                    target = seleziona((im,await parole(frame)),'Premi '+comando)
                    self.assertIsNotNone(target)
                    self.assertLessEqual(abs(target.x-(790 if comando=='Zoom +' else 475)),4)


class Simulazione(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.events = AsyncMock()
        self.model = SimpleNamespace(visual=AsyncMock(),call=AsyncMock())
        a = self.agent = Agente(Piano(self.model,Occhi()),self.events,only=62)
        self.assertIs(a.rapido,False)
        a.drive = a.rapido = True
        a.m.occhi.reset(True)
        self.w = dict(key='abc',instance='def',title='Atlante',app='SumatraPDF',focus=True)
        a._finestre = AsyncMock(return_value=[self.w])
        a._approva = AsyncMock(side_effect=AssertionError('Conferma inattesa'))
        self.tick = 3
        self.ops = []
        self.pre,self.words = esempio()
        a.m.occhi.add(video(self.pre))
        self.post,self.after = esempio('pagina','3')
        self.items = []
        self.res = {'ok':True}
        self.frames = ['A','A','B']
        self.action = None
        self.ocr_count = 0

        async def finto(op,only,**args):
            self.ops.append(op)
            self.assertEqual(only,62)
            self.assertEqual(args['win'],'abc')
            if op=='snapshot':
                return schermata(self.post if 'visual' in self.ops else self.pre,self.frames.pop(0))
            if op=='scan':
                return dict(items=self.items)
            self.assertEqual(op,'visual')
            self.assertEqual(args,dict(win='abc',x=-420,y=941,since=3,fingerprint='A'*64))
            if self.action:
                await self.action()
            return self.res

        async def ocr(im):
            self.ocr_count += 1
            if self.ocr_count==2 and self.durante:
                self.durante()
            return self.after if 'visual' in self.ops else self.words
        self.durante = None
        for p in (patch('navigazione_visiva.monitor_windows',return_value=[(-2000,11,1900,1120)]),
                  patch('clic_visivo._ultimo_input',lambda:self.tick),
                  patch('clic_visivo.helper',finto),patch('navigazione_visiva.parole',ocr),
                  patch('agente_pc.helper',AsyncMock(side_effect=AssertionError('Ponte inatteso')))):
            p.start()
            self.addCleanup(p.stop)

    def task(self):
        self.agent.task = asyncio.create_task(rapido(self.agent,GOAL))
        return self.agent.task

    async def test_cliente_deve_comparire_sul_monitor_condiviso(self):
        from navigazione_visiva import condiviso
        target = seleziona((self.pre,self.words))
        snap = schermata(self.pre,'A')
        occhi = self.agent.m.occhi
        self.assertTrue(condiviso(occhi,snap,self.pre,target))
        with patch('navigazione_visiva.monitor_windows',return_value=[(0,0,1900,1120)]):
            self.assertFalse(condiviso(occhi,snap,self.pre,target))
        with patch('navigazione_visiva.monitor_windows',return_value=[(-2000,11,1900,1120),(0,0,1900,1120)]):
            doppio = Image.new('RGB',(1600,472),'white')
            doppio.paste(self.pre.resize((800,472)),(800,0))
            occhi.add(video(doppio))
            self.assertTrue(condiviso(occhi,snap,self.pre,target))
        occhi.add(video(Image.new('RGB',self.pre.size,'white')))
        self.assertFalse(condiviso(occhi,snap,self.pre,target))
        self.assertIsNone(await self.task())
        self.assertNotIn('visual',self.ops)

    async def test_routing_senza_popup_o_modello(self):
        await self.agent.start(GOAL)
        self.assertEqual([x.args[0] for x in self.events.await_args_list],['passoPC','finePC'])
        self.assertEqual(self.events.await_args.args[1],'Pagina 3 di 7.')
        self.assertEqual(self.ops,['snapshot','scan','snapshot','visual','snapshot'])
        self.agent._approva.assert_not_awaited()
        self.model.visual.assert_not_awaited()
        self.model.call.assert_not_awaited()

    async def test_sessione_remota_cloud_non_condivisa_o_spenta(self):
        a = self.agent
        for obj,key,value in ((a,'drive',False),(a,'rapido',False),(a,'ponte',True),
                              (a.m.occhi,'active',False),(a.m,'alt',SimpleNamespace(cloud=True)),
                              (a.m.local,'cloud',True)):
            with patch.object(obj,key,value,create=True):
                self.assertIsNone(await self.task())
        for cambio in (dict(app='Chrome'),dict(app='cmd'),dict(title='Conferma acquisto'),
                       dict(title='Login'),dict(focus=False),dict(app='vlc')):
            with patch.dict(self.w,cambio):
                self.assertIsNone(await self.task())
        self.assertEqual(self.ops,[])

    async def test_controllo_accessibile_o_ocr_mancante_rimanda_al_flusso_normale(self):
        self.items = [dict(x=-420,y=941,width=200,height=100)]
        self.assertIsNone(await self.task())
        with patch('navigazione_visiva.parole',AsyncMock(side_effect=ImportError)):
            self.assertIsNone(await self.task())
        self.assertNotIn('visual',self.ops)

    async def test_fotogramma_instabile(self):
        self.frames[1] = 'D'
        with self.assertRaises(Interrotto):
            await self.task()
        self.assertNotIn('visual',self.ops)

    async def test_seconda_lettura_diversa(self):
        self.durante = lambda:setattr(self,'words',self.after)
        self.assertIsNone(await self.task())
        self.assertNotIn('visual',self.ops)

    async def test_input_utente_o_revoca_sessione_durante_ocr(self):
        for change in (lambda:setattr(self,'tick',4),lambda:self.agent.m.occhi.reset(True),
                       lambda:setattr(self.agent,'ponte',True)):
            self.frames = ['A','A']
            self.ocr_count = 0
            self.agent.m.occhi.add(video(self.pre))
            self.durante = change
            with self.assertRaises(Interrotto):
                await self.task()
        self.assertNotIn('visual',self.ops)

    async def test_stop_e_revoca_interrompono_anche_il_movimento(self):
        for revoca in (False,True):
            self.ops.clear()
            self.frames = ['A','A']
            start, end = asyncio.Event(), asyncio.Event()
            async def azione():
                start.set()
                try:
                    await asyncio.sleep(4)
                finally:
                    end.set()
            self.action = azione
            task = self.task()
            await asyncio.wait_for(start.wait(),1)
            if revoca:
                self.agent.rapido = False
            else:
                self.agent.stop()
            with self.assertRaises(Interrotto if revoca else asyncio.CancelledError):
                await asyncio.wait_for(task,1)
            self.assertTrue(end.is_set())
            self.assertEqual(self.ops.count('visual'),1)

    async def test_nessuna_ripetizione_se_esito_dubbio_o_non_atteso(self):
        self.after = esempio('pagina','4')[1]
        self.assertIn('non lo ripeterò',await self.task())
        self.assertEqual(self.ops.count('visual'),1)
        self.frames = ['A','A']
        self.ops.clear()
        self.res = dict(ok=False,reason='hover')
        with self.assertRaises(Interrotto):
            await self.task()
        self.assertEqual(self.ops.count('visual'),1)


class Autorizzazione(unittest.IsolatedAsyncioTestCase):
    async def test_revoca_temporale_e_indisponibilita_ocr(self):
        from navigazione_visiva import PermessoRapido
        clock = [0.]
        occhi = Occhi(now=lambda:clock[0])
        occhi.reset(True)
        a = Agente(Piano(SimpleNamespace(),occhi), AsyncMock())
        a.drive = True
        p = PermessoRapido(a,a.emit,lambda:True)
        self.addCleanup(p.reset)
        with patch('navigazione_visiva.ocr_disponibile',return_value=False):
            occhi.add(b'\xff\xd8'+b'0'*28+b'\xff\xd9')
            await p.aggiorna(True,monitor=True)
            self.assertFalse(a.rapido)
            self.assertIn('OCR',a.emit.await_args.args[1])
            p.ocr = True
            await p.aggiorna()
            self.assertTrue(a.rapido)
            self.assertIsNotNone(p.timer)
            with patch.object(a,'stop') as stop:
                clock[0] += 2.6
                await p.aggiorna()
                stop.assert_called_once()
            self.assertFalse(a.rapido)
            self.assertIsNone(p.timer)

    async def test_consentimento_monitor_e_voce(self):
        from jarvis import Session
        session = Session(SimpleNamespace(closed=False,send_json=AsyncMock()))
        self.addAsyncCleanup(session.stop)
        session.configured = True
        session.plan.images = True
        session.agent.drive = True
        with patch('navigazione_visiva.ocr_disponibile',return_value=True):
            for monitor in (False,True):
                await session.event(dict(k='video',on=True,desktop=monitor,rapido=True))
                self.assertFalse(session.agent.rapido)
                await session.media(b'\x03\xff\xd8'+b'0'*28+b'\xff\xd9')
                self.assertEqual(session.agent.rapido,monitor)
            await session.event(dict(k='rapidoPC',on=False))
            self.assertFalse(session.agent.rapido)
            await session.event(dict(k='rapidoPC',on=True))
            self.assertTrue(session.agent.rapido)
            for obj,key in ((session,'cloud_voice'),(session.agent,'ponte')):
                with patch.object(obj,key,True,create=True):
                    await session.event(dict(k='rapidoPC',on=True))
                    self.assertFalse(session.agent.rapido)
            await session.event(dict(k='video',on=False))
            self.assertFalse(session.agent.rapido)
            await session.stop()
            self.assertFalse(session.agent.drive)

if __name__ == '__main__':
    unittest.main()
