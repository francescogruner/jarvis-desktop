"""Jarvis Desktop. Una sessione, una scheda locale, nessun accesso in rete al PC."""
from pathlib import Path
import asyncio as A
import ctypes
from ctypes import wintypes
import json
import re
import secrets
import os
import webbrowser
import importlib.util
from aiohttp import web,WSMsgType
from agente_pc import Agente
from puntatore_pc import Puntatore
from provider_modelli import Modello
from motore_c import MotoreC, stato as stato_motore
from sessione_visiva import Occhi,Piano,Anticipo,Contesto
from ascolto_pc import Ascolto
import openai_live
import diagnostica

BASE=Path(__file__).resolve().parent
FILES={'/uscita_locale.js':'uscita_locale.js','/':'index.html','/app.js':'app.js','/app.css':'app.css','/voce_portatile.js':'voce_portatile.js'}
STOP=re.compile(
    r'(?i)^(?:jarvis[, ]+)?(?:stop|ferma(?:ti)?|basta|aspetta|annulla|pausa|lascia stare|interrompi)'
    r'(?: tutto| il lavoro| la richiesta| un momento| un attimo)?(?:,? per favore)?[.?! ]*$')

async def arresto_globale(session,rev,user=None):
    """Registra solo la scorciatoia di arresto per la durata della sessione."""
    if user is None:
        if os.name!='nt':return
        user=ctypes.windll.user32
    ident=0x5355
    for key,label in ((0x78,'F9'),(0x79,'F10'),(0x7A,'F11')):
        if user.RegisterHotKey(None,ident,0x4003,key):break
    else:
        await session.emit('hotkey','Scorciatoia globale occupata. Usa Esc in Jarvis.')
        return
    try:
        if rev!=session.rev or not session.configured:return
        await session.emit('hotkey','Ctrl + Alt + '+label+' da qualsiasi app. Esc in Jarvis.')
        msg=wintypes.MSG()
        while session.configured and rev==session.rev and not session.ws.closed:
            if user.PeekMessageW(ctypes.byref(msg),None,0x312,0x312,1) and msg.wParam==ident:
                session.pause()
                await session.emit('emergency','Arresto da tastiera.')
                if rev==session.rev:await session.stop()
                return
            await A.sleep(.05)
    finally:
        user.UnregisterHotKey(None,ident)

class Session:
    def __init__(self,ws,only=0):
        self.english=False
        self.ws=ws
        self.occhi=Occhi()
        self.plan=Piano(None,self.occhi)
        self.pointer=Puntatore(only)
        self.early=Anticipo(self.emit,only)
        self.agent=Agente(self.plan,self.emit,only=only,visual=self.plan.visual,preview=self.pointer.preview)
        self.agent.hide_preview=self.pointer.hide
        from navigazione_visiva import PermessoRapido
        self.rapido=PermessoRapido(self.agent,self.emit,lambda: self.configured and not self.cloud_voice and self.plan.images)
        self.history=Contesto()
        self.ascolto=Ascolto(self.emit,self.command,self.pause,self.partial)
        self.voice=self.ascolto.voice
        self.ascolto.movimenti=self.early
        self.ascolto.dialogo.schermo=self.plan
        self.early.wheel_enabled=lambda: (self.early_enabled and self.local_voice and
            self.rapido.consentito() and self.occhi.fresco())
        self.stop_part=False
        self.init=None
        self.work=None
        self.configured=self.early_enabled=self.cloud_voice=self.local_voice=False
        self.rev=0
        self.hotkey=None

    async def emit(self,k,msg,**args):
        if k=='errorePC' and msg.endswith('?'):self.history.asking=True
        if not self.ws.closed:
            try:await self.ws.send_json(dict(k=k,msg=msg[:3000],**args))
            except ConnectionError:self.pause()

    def partial(self,text):
        if self.early_enabled:self.early.part(text)

    def pause(self):
        self.ascolto.dialogo.cancel()
        self.agent.stop()
        self.pointer.hide()
        self.early.reset()
        if self.work and not self.work.done():self.work.cancel()
        self.work=None

    async def stop(self):
        self.rapido.reset()
        self.agent.drive=self.early.drive=False
        self.early.model=None
        self.rev+=1
        self.pause()
        self.history.clear()
        shortcut,self.hotkey=self.hotkey,None
        if shortcut and shortcut is not A.current_task():
            shortcut.cancel()
            await A.gather(shortcut,return_exceptions=True)
        self.occhi.reset()
        self.configured=self.early_enabled=self.cloud_voice=self.local_voice=False
        if self.init and not self.init.done():
            self.init.cancel()
            await A.gather(self.init,return_exceptions=True)
        self.init=None
        await self.ascolto.close()
        self.stop_part=False
        await self.plan.switch()

    async def configure(self,d):
        await self.stop()
        self.english=d.get('lang')=='en'
        mode=d.get('mode')
        if mode not in ('locale','openai'):raise ValueError()
        cloud=mode=='openai'
        if cloud and d.get('consent') is not True:raise PermissionError()
        motore=d.get('motoreC',False)
        supporto=d.get('supporto',False)
        if (type(motore) is not bool or type(supporto) is not bool or
                (cloud and motore) or (supporto and not motore)):
            raise ValueError()
        provider=None
        if not motore or supporto:
            provider=Modello.da_ambiente(mode,consenso=cloud,nome=None if cloud else d.get('model') or None)
        if motore:
            provider=MotoreC(self.emit,provider)
        self.cloud_voice=cloud and d.get('voice') is True
        self.early.drive=self.agent.drive=d.get('drive') is True
        self.early.indipendente=self.agent.indipendente=self.agent.drive and d.get('indipendente') is True
        self.early.preview=self.pointer.preview
        self.early_enabled=d.get('early') is True and d.get('voice') is True
        self.early.model=None if cloud else provider
        immagini=(d.get('images') is True if cloud else not motore or supporto)
        await self.plan.switch(provider,images=immagini)
        await provider.open()
        self.configured=True
        await self.emit('ready',provider.nome)
        self.hotkey=A.create_task(arresto_globale(self,self.rev))
        if not cloud and d.get('voice') is True:
            self.local_voice=bool(await self.ascolto.avvia(provider,d.get('duplex') is True,() if d.get('haru') is True else None))
            if self.local_voice and self.configured:await self.emit('mic','Microfono disponibile.')

    async def signal(self,sdp,rev):
        try:
            answer=await openai_live.offer(sdp)
            if self.rev==rev and self.cloud_voice:await self.emit('answer','',sdp=answer)
        except Exception:
            if self.rev==rev:await self.emit('fatal','Voce OpenAI non disponibile. Controlla chiave e abilitazione.')

    async def on_voice(self,k,msg='',**args):
        if not self.configured:return
        if k=='interrompi':
            self.pause()
            await self.emit('reset','Ti ascolto.')
        elif k=='parziale':
            if STOP.fullmatch(msg.strip()):self.pause();self.stop_part=True
            elif self.early_enabled and not self.stop_part:self.early.part(msg)
            await self.emit(k,msg)
        elif k=='frase':
            await self.command(msg)
        else:
            await self.emit(k,msg)

    async def health(self,setup=False,english=False):
        try:
            if english:
                report=diagnostica.summary_en(await diagnostica.raccogli())
            else:
                report=await diagnostica.riepilogo()
            await self.emit('checkup' if setup else 'finePC',report)
        except Exception:
            await self.emit('checkup' if setup else 'errorePC',
                            'PC check unavailable.' if english else 'Diagnostica non disponibile.')

    async def command(self,text):
        if not self.configured or not isinstance(text,str) or not 1<=len(text.strip())<=430:return
        self.pause()
        text=text.strip()
        if STOP.fullmatch(text):
            self.history.clear()
            await self.emit('reset','Attività interrotta.')
            return
        await self.emit('goal',text)
        if re.fullmatch(r'(?i)(?:(?:run (?:a )?)?(?:system|pc) check|(?:fai |esegui )?(?:un )?check[ -]?up(?: (?:del|al) (?:sistema|pc|computer))?)[.?! ]*',text):
            self.history.clear()
            self.work=A.create_task(self.health(english=self.english))
        else:self.agent.start(self.history.goal(text))

    async def event(self,d):
        if not isinstance(d,dict):return
        k=d.get('k')
        if k=='stop':
            await self.stop()
            return await self.emit('stopped','Sessione chiusa.')
        if k=='checkup' and not self.configured:
            # Authenticated, local-only diagnostic. No model or desktop agent.
            if not self.work or self.work.done():
                self.work=A.create_task(self.health(setup=True,english=d.get('lang')=='en'))
            return
        if k=='models' and not self.configured:
            try:models=await Modello.elenco_locale()
            except Exception:models=[]
            return await self.emit('models','',names=models,default=os.getenv('JARVIS_LOCAL_MODEL',''),motoreC=stato_motore(),
                                   vosk=importlib.util.find_spec('vosk') is not None)
        if k=='start':
            try:await self.configure(d)
            except Exception:
                await self.stop()
                await self.emit('fatal','Configurazione non valida. Controlla il modello e le sue impostazioni.')
            return
        if not self.configured:return
        if k=='rapidoPC':
            await self.rapido.aggiorna(d.get('on') is True and self.agent.drive)
        elif k=='video':
            self.rapido.reset()
            if self.occhi.active:self.pause()
            on=d.get('on') is True
            if on and not self.plan.images:return await self.emit('errorePC','Consenso immagini assente.')
            self.occhi.reset(on)
            if on:await self.rapido.aggiorna(d.get('rapido') is True and self.agent.drive,monitor=d.get('desktop') is True)
        elif k=='sdp' and self.cloud_voice and not self.init:
            self.init=A.create_task(self.signal(d['sdp'],self.rev))
        elif k=='tts' and self.local_voice:self.voice.speaking(d.get('on') is True)
        elif k=='part' and self.cloud_voice:
            if isinstance(d.get('text'),str):await self.on_voice('parziale',d['text'][:430])
        elif k=='interrupt':
            self.stop_part=False
            self.pause()
            await self.emit('reset','Attività interrotta. Puoi correggere la richiesta.')
        elif k=='dialogoC' and isinstance(self.plan.alt,MotoreC):
            text=d.get('text')
            if not isinstance(text,str) or not text.strip() or len(text)>430:
                return await self.emit('errorePC','Scrivi una domanda tra 1 e 430 caratteri.')
            self.pause()
            self.ascolto.cut()
            self.history.clear()
            await self.emit('goal',text)
            if STOP.fullmatch(text.strip()):
                self.ascolto.dialogo.cancel(clear=True)
                return await self.emit('resetDialogo','Conversazione interrotta.')
            # Solo risposta. Nessun callback verso il pianificatore o il desktop.
            self.ascolto.dialogo.start(text,self.plan.alt,None)
        elif k=='goal':
            if self.stop_part and d.get('spoken') is True:
                self.stop_part=False
                return await self.command('stop')
            self.stop_part=False
            self.ascolto.cut()
            await self.command(d.get('text'))
        elif k=='approve':
            if not self.agent.approve(d.get('token')):
                self.pause()
                await self.emit('errorePC','Autorizzazione scaduta o già utilizzata.')

    async def media(self,buf):
        if not self.configured or not buf:return
        if buf[0]==1 and self.local_voice and len(buf)==641:
            await self.ascolto.pcm(buf[1:])
        if buf[0] in (3,4) and self.occhi.active and self.plan.images:
            if self.occhi.add(buf[1:],buf[0]==3) and self.rapido.richiesto:
                await self.rapido.aggiorna()
            if self.occhi.total%8==1:await self.emit('frame',str(self.occhi.total))

async def serve(port=0,connected=None):
    state={'busy':False,'used':False}
    key=secrets.token_urlsafe(32)
    closed=A.Event()
    async def page(req):
        if req.host!=host:raise web.HTTPForbidden()
        return web.FileResponse(BASE/FILES[req.path],headers={
            'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer',
            'Content-Security-Policy':"default-src 'self'; connect-src 'self' ws://"+host+"; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; img-src 'self' data:; media-src 'self' blob:; worker-src 'self'"})
    async def connect(req):
        if req.host!=host or req.headers.get('Origin')!='http://'+host or state['busy'] or state['used']:
            raise web.HTTPForbidden()
        ws=web.WebSocketResponse(max_msg_size=850000,heartbeat=15,compress=False)
        state['busy']=True
        appstate=None
        try:
            await ws.prepare(req)
            try:first=await ws.receive(timeout=4)
            except A.TimeoutError:return ws
            if first.type!=WSMsgType.TEXT or not secrets.compare_digest(first.data.encode(),key.encode()):return ws
            state['used']=True
            appstate=Session(ws)
            if connected is not None:connected.set()
            await appstate.emit('hello','Sessione locale pronta.')
            async for msg in ws:
                if msg.type==WSMsgType.TEXT:
                    if len(msg.data)>68000:break
                    try:d=json.loads(msg.data)
                    except (ValueError,TypeError):break
                    if not isinstance(d,dict) or (len(msg.data)>2200 and d.get('k')!='sdp'):break
                    await appstate.event(d)
                elif msg.type==WSMsgType.BINARY:await appstate.media(msg.data)
        except ConnectionError:
            pass
        finally:
            state['busy']=False
            if appstate:
                try:await appstate.stop()
                finally:closed.set()
        return ws
    app=web.Application()
    for path in FILES:app.router.add_get(path,page)
    app.router.add_get('/session',connect)
    runner=web.AppRunner(app,access_log=None,shutdown_timeout=3)
    await runner.setup()
    site=web.TCPSite(runner,'127.0.0.1',port)
    await site.start()
    host='127.0.0.1:'+str(runner.addresses[0][1])
    return 'http://'+host+'/#'+key,runner,closed

async def main():
    if not (BASE/'DesktopBridge.exe').is_file():raise SystemExit('Prima esegui .\\build.ps1 per compilare il ponte Windows.')
    connected=A.Event()
    url,runner,closed=await serve(connected=connected)
    try:
        if not webbrowser.open(url,new=1):raise SystemExit('Nessun browser disponibile.')
        await A.wait_for(connected.wait(),120)
        print('Jarvis Desktop attivo sul PC. Chiudi la scheda per uscire.')
        await closed.wait()
    finally:await runner.cleanup()

if __name__=='__main__':
    try:A.run(main())
    except KeyboardInterrupt:pass
