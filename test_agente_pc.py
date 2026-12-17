"""Prove sintetiche. Nessuna chiamata al modello o a servizi di rete."""
import asyncio
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

import agente_pc as pc
from catalogo_pc import App, consentita, destinazione, url_web


class Modello:
    def __init__(self, *piani):
        self.piani = list(piani)
        self.richieste = []

    async def call(self, tipo, prompt, limite, json_mode):
        assert tipo == 'testo' and json_mode and len(prompt)<14800
        ctx = json.loads(prompt.rsplit('\n',1)[-1])
        self.richieste.append(ctx)
        p = self.piani.pop(0)
        return json.dumps(p(ctx) if callable(p) else p)


def azione(a,i=0,t=''):
    return {'azione':a,'indice':i,'testo':t}


class Finestre:
    def __init__(self):
        self.win = {'key':'a','title':'Alfa - contenuto privato',
                    'app':'Alfa','focus':True,'instance':'app1'}
        self.items = [{'kind':'premi','name':'Verde','id':'idA'},
                      {'kind':'premi','name':'Invia','id':'idB'},
                      {'kind':'scrivi','name':'Nome','id':'idC'}]
        self.text = 'Testo di prova'
        self.ops = []
        self.eseguiti = []
        self.cambia = True

    async def helper(self, op, only, **args):
        self.ops.append(op)
        if op == 'list':
            return {'windows':[dict(self.win)]}
        assert args['win']==self.win['key']
        if op == 'scan':
            return {'items': [dict(x) for x in self.items]}
        if op == 'read':
            return {'ok':True,'text':self.text}
        if op == 'act':
            self.eseguiti.append(dict(args))
            if self.cambia:
                self.text = 'Blu '+args.get('text','')
                self.items[0].update({'name':'Blu','id':'idD'})
            return {'ok':True}
        if op == 'focus':
            self.win['focus']=True
            return {'ok':True}
        raise AssertionError(op)


class Casi(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.ui = Finestre()
        self.events = []
        self.confirm = True
        self.approvati = []
        self.arrivato = asyncio.Event()
        patcher = patch('agente_pc.helper',self.ui.helper)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def notifica(self,k,msg,**args):
        self.events.append((k,msg,args))
        if k == 'propostaPC':
            self.arrivato.set()
            if self.confirm:
                self.approvati.append(self.agente.approve(args['token']))

    def crea(self,*scripts,only=123):
        self.m = Modello(*scripts)
        self.agente = pc.Agente(self.m,self.notifica,only=only)
        return self.agente

    async def test_finestra_attiva_senza_prima_inferenza(self):
        a=self.crea(azione('usa'),azione('fine',0,'Blu'))
        await a.start('In questa finestra seleziona Verde e controlla')
        self.assertEqual(self.events[-1][:2],('finePC','Blu'))
        self.assertEqual(len(self.m.richieste),2)
        self.assertEqual(self.m.richieste[0]['programmi'],[])
        self.assertEqual(self.m.richieste[1]['stato_iniziale'],'Testo di prova')
        self.assertEqual(self.approvati,[True,True])

    async def test_vincolo_attiva_non_sceglie_altra_app(self):
        a=self.crea(azione('apri',0))
        await a.start('In questa finestra scegli il colore')
        self.assertEqual(self.events[-1][0],'errorePC')
        self.assertFalse(self.ui.eseguiti)
        self.ui.win['focus']=False
        await a.start('In questa finestra scegli il colore')
        self.assertIn('Porta davanti',self.events[-1][1])
        self.assertEqual(len(self.m.richieste),1)

    async def test_notifica_lettura_solo_locale(self):
        a=self.crea(azione('usa'),azione('fine',0,'Blu'))
        async def consentita(agent,w):
            return await agent._leggi(w)
        a.lettura_locale=consentita
        a.drive=True
        self.ui.items[0].update(x=10,y=10,width=5,height=5)
        # Nessun input fisico. Ferma il lavoro alla prima proposta.
        self.confirm=False
        with patch.object(a,'_usa',side_effect=pc.Interrotto('Gesto bloccato')) as usa:
            await a.start('In questa finestra scegli Verde')
            usa.assert_awaited_once()
        self.assertFalse(self.approvati)
        self.assertFalse(self.arrivato.is_set())
        self.assertEqual(self.events[-1][1],'Gesto bloccato')
        self.m.cloud=True
        self.confirm=True
        await a.start('In questa finestra scegli Verde')
        self.assertEqual(self.approvati,[True])
        self.assertFalse(self.ui.eseguiti)

    async def test_ciclo(self):
        a = self.crea(azione('osserva'),azione('usa'),azione('fine',0,'Blu'))
        await a.start('Seleziona il colore e leggimi il risultato')
        self.assertEqual(self.events[-1][:2],('finePC','Blu'))
        self.assertFalse(a.busy)
        self.assertEqual(self.approvati,[True,True])
        self.assertNotIn('contenuto privato',str(self.m.richieste[0]))
        self.assertNotIn('Invia',str(self.m.richieste[1]))
        self.assertIn('Blu',self.m.richieste[-1]['contenuto'])
        self.assertEqual(self.ui.eseguiti,[dict(win='a',id='idA',text='')])
        self.assertGreaterEqual(self.ui.ops.count('read'),3)
        self.assertFalse(a.approve(next(e[2]['token'] for e in self.events if e[0]=='propostaPC')))

    async def test_transizione_raggiunta(self):
        a=self.crea(azione('osserva'),azione('usa'),dict(azione='fine',testo='Vedo Blu.',prova='Blu'))
        await a.start('Premi Verde nel laboratorio e controlla che diventi Blu')
        self.assertEqual(self.events[-1][0],'finePC')
        self.assertIn('Blu',self.events[-1][1])
        self.assertEqual(len(self.ui.eseguiti),1)
        self.assertEqual(len(self.m.richieste),3)
        self.assertEqual(self.m.richieste[-1]['fase'],'verifica')

    async def test_scrittura(self):
        a=self.crea(azione('osserva'),azione('usa',1,'Riviera'),azione('fine',0,'Riviera'))
        await a.start('Inserisci Riviera nel campo Nome')
        self.assertEqual(self.ui.eseguiti,[dict(win='a',id='idC',text='Riviera')])

    async def test_video_e_puntatore(self):
        self.ui.items[0].update(x=-500,y=205,width=45,height=21)
        calls=[]
        positions=[]
        async def visual(prompt,limit):
            ctx=json.loads(prompt.rsplit('\n',1)[-1])
            calls.append(ctx)
            if len(calls)==1:
                return None
            if len(calls)==2:
                return json.dumps(azione("usa"))
            return json.dumps(dict(azione='fine',testo='Ora la scelta è Blu',prova='Blu'))
        async def preview(window,item):
            positions.append((window,item.copy()))
            item.update(name='nessuna modifica',id='errato')
            return True
        m=Modello(azione('osserva'))
        self.agente=pc.Agente(m,self.notifica,only=123,visual=visual,preview=preview)
        await self.agente.start('Scegli il colore e controlla')
        self.assertEqual(len(calls),3)
        self.assertEqual(len(m.richieste),1)
        self.assertEqual([x[1]['x'] for x in positions],[-500,-500])
        self.assertEqual(self.ui.eseguiti,[dict(win='a',id='idA',text='')])
        self.assertEqual(self.events[-1][:2],('finePC','Ora la scelta è Blu'))

    async def test_risultato_assente(self):
        a=self.crea(azione('osserva'),azione('usa'),
                    dict(azione='fine',testo='Operazione terminata',prova='Magenta'))
        await a.start('Cambia opzione')
        self.assertEqual(self.events[-1][0],'errorePC')
        self.assertEqual(len(self.ui.eseguiti),1)

    async def test_nessun_clic_su_coordinate_del_modello(self):
        for raw in [dict(azione='usa',indice=0,x=10,y=30),dict(azione='click',x=.3,y=.6)]:
            a=self.crea(azione('osserva'),raw)
            await a.start('Seleziona il pulsante')
            self.assertEqual(self.events[-1][0],'errorePC')
        self.assertFalse(self.ui.eseguiti)

    async def test_controllo_coperto(self):
        self.ui.items[0].update(x=135,y=125,width=60,height=18)
        async def coperto(k,item):
            return False
        a=self.crea(azione('osserva'),azione('usa'))
        a.preview=coperto
        await a.start('Scegli')
        self.assertFalse(self.ui.eseguiti)
        self.assertIn('mostrare',self.events[-1][1])

    async def test_input_reale_ha_precedenza(self):
        with patch('catalogo_pc.applicazioni',return_value=[]),patch('agente_pc._ultimo_input',side_effect=[30,31]):
            a=self.crea(azione('osserva'),azione('usa'),only=0)
            await a.start('Scegli')
        self.assertFalse(self.ui.eseguiti)
        self.assertIn('ripreso',self.events[-1][1])

    async def test_vista_senza_controlli(self):
        self.ui.text=''
        self.ui.items=[]
        async def video(prompt,limit):
            if 'controlli' in json.loads(prompt.rsplit('\n',1)[-1]):
                return json.dumps(azione('indica',0,'Il titolo è in alto a sinistra.'))
            return None
        a=self.crea(azione('osserva'))
        a.visual=video
        await a.start('Mostrami il titolo')
        self.assertFalse(self.ui.eseguiti)
        self.assertIn('Non ho eseguito clic',self.events[-1][1])

    async def test_azione_composta_con_verifica(self):
        a=self.crea(azione('osserva'),azione('usa'),azione('continua'),azione('usa',1,'Riviera'),
                    dict(azione='fine',testo='Completato',prova='Riviera'))
        await a.start('Seleziona il controllo, scrivi Riviera e verifica')
        self.assertEqual(len(self.ui.eseguiti),2)
        self.assertEqual(sum(m.get('fase')=='verifica' for m in self.m.richieste),2)
        self.assertEqual(self.events[-1][:2],('finePC','Completato'))

    async def test_nessuna_azione_durante_la_verifica(self):
        a=self.crea(azione('osserva'),azione('usa'),azione('usa'))
        await a.start('Seleziona una volta sola')
        self.assertEqual(len(self.ui.eseguiti),1)
        self.assertEqual(self.events[-1][0],'errorePC')

    async def test_risposta_video_non_valida(self):
        a=self.crea(azione('osserva'))
        async def video(prompt,limit):return 'dato_non_valido'
        a.visual=video
        await a.start('Controlla il testo')
        self.assertFalse(self.m.richieste)
        self.assertFalse(self.ui.eseguiti)
        self.assertEqual(self.events[-1][0],'errorePC')

    async def test_azione_non_verificabile(self):
        self.ui.cambia=False
        a=self.crea(azione('osserva'),azione('usa'))
        await a.start('Cambia colore')
        self.assertEqual(self.events[-1][0],'errorePC')
        self.assertIn('vista non è cambiata',self.events[-1][1])
        self.assertEqual(len(self.ui.eseguiti),1)

    async def test_token_e_stop(self):
        self.confirm=False
        a=self.crea(azione('osserva'))
        a.start('Leggi il testo')
        await asyncio.wait_for(self.arrivato.wait(),1)
        self.assertTrue(a.busy)
        self.assertFalse(a.approve('token inventato'))
        t=a.pending.token
        a.stop()
        self.assertFalse(a.approve(t))
        await asyncio.gather(a.task,return_exceptions=True)
        self.assertFalse(a.busy)
        self.assertNotIn('read',self.ui.ops)

    async def test_nuovo_obiettivo(self):
        self.confirm=False
        a=self.crea(azione('osserva'),azione('chiarisci',0,'Quale finestra?'))
        first=a.start('Leggi il testo')
        await asyncio.wait_for(self.arrivato.wait(),1)
        t=a.pending.token
        await a.start('Invece apri altro')
        self.assertFalse(a.approve(t))
        await asyncio.gather(first,return_exceptions=True)
        self.assertNotIn('read',self.ui.ops)
        self.assertEqual(self.events[-1][:2],('errorePC','Quale finestra?'))

    async def test_token_scaduto(self):
        self.confirm=False
        a=self.crea(azione('osserva'))
        with patch.object(pc,'VALIDITA',.03):
            await a.start('Leggi il testo')
        self.assertEqual(self.events[-1][0],'errorePC')
        self.assertNotIn('read',self.ui.ops)
        self.assertFalse(a.pending)

    async def test_cambio_vista_o_controlli(self):
        for change in ('key','text','items'):
            with self.subTest(change=change):
                self.ui=Finestre()
                self.confirm=False
                self.arrivato.clear()
                with patch('agente_pc.helper',self.ui.helper):
                    a=self.crea(azione('osserva'),azione('usa'))
                    a.start('Scegli un colore')
                    await asyncio.wait_for(self.arrivato.wait(),1)
                    self.arrivato.clear()
                    a.approve(a.pending.token)
                    await asyncio.wait_for(self.arrivato.wait(),1)
                    if change=='key':self.ui.win['key']='b'
                    if change=='text':self.ui.text='Cambiato'
                    if change=='items':self.ui.items[0]['id']='altro'
                    a.approve(a.pending.token)
                    await a.task
                    self.assertFalse(self.ui.eseguiti)
                    self.assertEqual(self.events[-1][0],'errorePC')

    async def test_associazione_dinamica(self):
        app=App('App con altro nome','A_pacchetto!a','appx',immagine='tec')
        self.ui.win.update(app='tec',title='Documento')
        self.assertTrue(app.corrisponde(self.ui.win))
        self.assertFalse(app.corrisponde(dict(app='browser',title='App con altro nome')))
        with patch('catalogo_pc.applicazioni',return_value=[app]):
            a=self.crea(azione('osserva'),azione('fine',0,'Testo di prova'),only=0)
            await a.start('Leggi il testo in App con altro nome')
            self.assertEqual(self.m.richieste[0]['finestre'][0][1],'App con altro nome')
            self.assertEqual(self.events[-1][:2],('finePC','Testo di prova'))

    async def test_piano_non_consentito(self):
        for d in [azione('shell'),azione('usa',99),azione('usa',False),
                  azione('usa',1,'=formula'),azione('usa',1,'https://example.org'),
                  azione('usa',1,'password'),azione('apri',5),azione('web',0,'privato'),
                  dict(azione='usa',indice=0,comando='imprevisto')]:
            with self.subTest(decisione=d):
                a=self.crea(azione('osserva'),d)
                await a.start('Verifica')
                self.assertEqual(self.events[-1][0],'errorePC')
                self.assertFalse(self.ui.eseguiti)

    async def test_apri_piu_app(self):
        apps=[App('Esempio Uno','uno.exe'),App('Esempio Due','due.exe')]
        def apri(app,url):
            self.ui.win.update(key=app.identita,app=Path(app.identita).stem,title=app.nome)
        with patch('catalogo_pc.applicazioni',return_value=apps),patch('catalogo_pc.avvia',side_effect=apri) as launch:
            a=self.crea(azione('apri'),azione('apri',1),dict(azione='fine',testo='Le due finestre sono aperte.',prova='Esempio Due'),only=0)
            await a.start('Apri Esempio Uno ed Esempio Due')
            self.assertEqual(launch.call_count,2)
            self.assertEqual(self.events[-1][0],'finePC')

    async def test_ricerca_esplicita(self):
        app=App('Chrome','chrome.exe')
        def naviga(app,url):
            self.ui.win.update(key='web',app='chrome',title='Risultati')
        with patch('catalogo_pc.applicazioni',return_value=[app]),patch('catalogo_pc.avvia',side_effect=naviga) as launch:
            a=self.crea(only=0)
            await a.start('Apri Chrome e cerca aurore polari')
            self.assertEqual(self.events[-1][0],'finePC')
            self.assertEqual(launch.call_args.args[1],'https://www.google.com/search?q=aurore+polari')
            self.assertEqual(self.approvati,[True])
            self.assertFalse(self.m.richieste)

    async def test_pannello_ospitato_da_windows(self):
        apps=[App('Pannello di controllo','control.exe')]
        def apri(app,url):
            self.ui.win.update(key='controlli',app='explorer',title='Pannello di controllo')
        with patch('catalogo_pc.applicazioni',return_value=apps),patch('catalogo_pc.avvia',side_effect=apri):
            a=self.crea(only=0)
            await a.start('Apri il pannello di controllo')
            self.assertEqual(self.events[-1][0],'finePC')
            self.assertFalse(pc._finestra_utilizzabile(dict(app='explorer',title='Esempio')))
            self.assertFalse(pc._finestra_utilizzabile(dict(app='cmd',title='Pannello di controllo')))

    async def test_no_web_inventato(self):
        app=App('Chrome','chrome.exe')
        with patch('catalogo_pc.applicazioni',return_value=[app]),patch('catalogo_pc.avvia') as launch:
            a=self.crea(azione('web',0,'https://example.com'),only=0)
            await a.start('Apri un browser e cerca aurore')
            self.assertEqual(self.events[-1][0],'errorePC')
            self.assertFalse(launch.called)

    async def test_catalogo(self):
        for nome in ('PowerShell','Windows Terminal','Registro password','script host','cmd.exe','cmdkey.exe','Plancia'):
            self.assertFalse(consentita(nome))
        for url in ('https://localhost','https://server.local','https://127.0.0.1/','http://example.org/',
                    'https://x.example:8443/','https://user@x.org/','https://example.org/%0a','file:///c:/example'):
            self.assertFalse(url_web(url))
        self.assertTrue(url_web('https://example.org/'))
        self.assertFalse(destinazione('leggi le notizie','le notizie'))
        self.assertFalse(destinazione('cerca un luogo','dati dei controlli'))
        self.assertFalse(destinazione('cerca password','password'))
        self.assertFalse(destinazione('apri https://example.org/extra','https://example.org/'))
        self.assertEqual(destinazione('apri https://example.org','https://example.org'),'https://example.org')
        apps=[App('Pannello di controllo','control.exe'),App('Impostazioni','ms-settings:','impostazioni')]
        self.assertEqual(pc._app_esatta('Apri il pannello di controllo',apps),apps[0])
        self.assertEqual(pc._app_esatta('Apri le impostazioni di Windows',apps),apps[1])
        self.assertIsNone(pc._app_esatta('Apri un esempio e leggi i dati',apps))

    async def test_contesto_ampio(self):
        self.ui.items=[{'kind':'premi','name':'Esempio '+'X'*95+str(i),'id':str(i)} for i in range(220)]
        self.ui.text='Lorem ipsum '*450
        a=self.crea(azione('osserva'),azione('chiarisci',0,'Quale pulsante?'))
        await a.start('Cerca il pulsante giusto')
        self.assertTrue(self.m.richieste[-1]['controlli'])
        self.assertEqual(self.events[-1][1],'Quale pulsante?')


async def laboratorio():
    """Smoke test solo sul PID della finestra sintetica del progetto."""
    exe=Path(__file__).parent/'prove'/'Laboratorio.exe'
    proc=await asyncio.create_subprocess_exec(str(exe.resolve()),stdout=-1,creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        assert (await asyncio.wait_for(proc.stdout.readline(),8)).strip()==b'OK'
        await asyncio.sleep(.6)
        eventi=[]
        async def emit(k,msg,**args):
            eventi.append(k)
            if k=='propostaPC':
                assert a.approve(args['token'])
        def scegli(ctx):
            return azione('usa',next(i for i,_,n in ctx['controlli'] if n=='Verde'))
        def verifica(ctx):
            assert any(n=='Blu' for i,_,n in ctx['controlli'])
            return azione('fine',0,'Blu')
        geometrie=[]
        async def preview(win,item):
            assert pc._posizione(item)
            geometrie.append(item.copy())
        m=Modello(azione('osserva'),scegli,verifica)
        a=pc.Agente(m,emit,only=proc.pid,preview=preview)
        await asyncio.wait_for(a.start('Premi Verde nel laboratorio e controlla che diventi Blu'),18)
        assert eventi[-1]=='finePC',eventi
        assert eventi.count('propostaPC')==2
        assert len(geometrie)==2 and geometrie[0]==geometrie[1]
        print('Geometria letta e convalidata',pc._posizione(geometrie[0]))
        print('UIA nel processo di prova: lettura, autorizzazioni, azione e verifica OK.')
    finally:
        if proc.returncode is None:
            proc.terminate()
        await proc.wait()


if __name__=='__main__':
    unittest.main()
