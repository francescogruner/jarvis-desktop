from dialogo_locale import Dialogo
from duplex_locale import Duplex
from voce_portatile import Voce
import asyncio as A
import re

_VOCATIVO=r'(?:(?:ehi )?(?:jarvis|giarvis|jervis)[, ]+)?'
_FRENO=r'(?:stop|ferma(?:ti)?|basta|aspetta|annulla|pausa|lascia stare|interrompi|non farlo)'
STOP=re.compile(
    r'(?i)^'+_VOCATIVO+r'(?:(?:anzi )?no(?:[, ]+'+_FRENO+r')?|'+_FRENO+r')'
    r'(?: tutto| il lavoro| la richiesta| un momento| un attimo)?(?:,? per favore)?[.?! ]*$')
_RETTIFICA=re.compile(
    r'(?i)^'+_VOCATIVO+r'(?:aspetta(?: un (?:attimo|momento))?|fermati|stop|no)'
    r'[, .!]+(?:(?:anzi|invece|piuttosto)[, ]+)(.{3,380})$')

# Il riconoscitore locale di solito non produce punteggiatura.
_CAMBIO=re.compile(r'(?i)\b(?:anzi|(?:no|aspetta|fermati)[, .!]+invece)\b')
_CODA_STOP=re.compile(
    r'(?i)(?:^|[\s,;.!])(?:anzi[, ]+no|(?:no[, ]+)?(?:fermati|annulla tutto|lascia stare|non farlo|aspetta un attimo))'
    r'(?:,? per favore)?[.?! ]*$')
_FRASE_NUOVA=re.compile(
    r'(?i)^(?:in questa finestra|nella finestra (?:attiva|in primo piano)|'
    r'(?:apri|chiudi|mostra|porta|vai|cerca|leggi|spiega|racconta|dimmi|descrivi|scorri|seleziona|premi|clicca|'
    r'controlla|trova|prepara|crea|fai|fammi|cambia|aumenta|riduci|metti|passa|torna|guarda|scrivi|avvia|'
    r'cosa|come|quanto|dove)(?:mi)?)\s+\S')
_CITAZIONE=re.compile(
    r'(?i)["«»“”]|\b(?:scrivi|digita|detta|trascrivi|copia|incolla|ripeti|traduci|citazione|esempio|'
    r'frase|testo|messaggio|email|lettera|significa|ipotizza|immagina|se dicessi|non|mai)\b')


def revisione_interna(frase):
    """None mantiene l'originale. Una stringa vuota annulla senza inviare testo."""
    s=frase.strip()
    if _CODA_STOP.search(s):return ''
    marcatori=list(_CAMBIO.finditer(s))
    if not marcatori:return None
    m=marcatori[-1]
    prima=s[:m.start()].strip(' \t,;.!?')
    if not prima:return None  # «anzi, una pagina» è un seguito di turno.
    if _CITAZIONE.search(prima) or len(marcatori)>1:return ''
    prima=re.sub(r'(?i)^'+_VOCATIVO, '', prima).strip()
    if not (_FRASE_NUOVA.match(prima) or STOP.fullmatch(prima)):
        return ''
    nuova=re.sub(r'(?i)^no(?:[,.! ]+|$)','',s[m.end():].lstrip(' \t,;.!?')).strip()
    if not _FRASE_NUOVA.match(nuova) or STOP.fullmatch(nuova):return ''
    return nuova


def rettifica(frase):
    """Una correzione esplicita apre un nuovo turno. Mai recuperare il comando scartato."""
    m=_RETTIFICA.fullmatch(frase.strip())
    if not m:return ''
    nuova=m[1].strip()
    if _CAMBIO.search(nuova) or _CODA_STOP.search(nuova) or STOP.fullmatch(nuova) or re.match(r'(?i)^(?:no|non|mai|annulla|basta|aspetta)\b',nuova):
        return ''
    return nuova


class Ascolto:
    """L'ingresso, il ragionamento e la riproduzione non si bloccano a vicenda."""
    def __init__(self,emit,esegui,interrompi,anticipa):
        self.emit=emit
        self.esegui=esegui
        self.interrompi=interrompi
        self.anticipa=anticipa
        self.movimenti=None
        self.voice=Voce(self.evento)
        self.dialogo=Dialogo(emit)
        self.duplex=Duplex(self._audio)
        self.nativo=self.on=self.fermato=False
        self.modello=None
        self.turn=0
        self.solo_ascolto=False

    async def _audio(self,k,msg,**args):
        if not self.on:return
        if k=='pcmLocale' and self.solo_ascolto:return
        if k=='duplexErrore':
            self.interrompi()
            await self.close()
        await self.emit(k,msg,**args)

    async def _azione_nativa(self,testo):
        # Una richiesta destinata al PC può far partire una seconda risposta
        # vocale anche dopo un silenzio. Solo il PC conosce l'esito dell'azione.
        # Mantieni il canale d'ingresso aperto per le correzioni dell'utente.
        if not self.on or not self.nativo:return
        turno=self.turn
        self.solo_ascolto=True
        await self.emit('tagliaAudio','')
        if self.on and self.turn==turno and self.solo_ascolto:
            await self.esegui(testo)

    async def avvia(self,modello,nativo,haru=None):
        await self.close()
        seq=self.turn
        if modello is None or modello.cloud:raise ValueError()
        if not await self.voice.open() or self.turn!=seq:return False
        self.modello=modello
        self.nativo=nativo is True
        self.on=True
        if self.nativo:
            if haru is not None:
                from haru_locale import Haru
                self.duplex=Haru(self._audio,*haru)
            else:
                self.duplex=Duplex(self._audio)
            self.duplex.start()
        return True

    async def close(self):
        self.turn+=1
        if self.movimenti:self.movimenti.nuova_frase()
        self.on=self.fermato=self.nativo=False
        self.solo_ascolto=False
        self.modello=None
        self.dialogo.cancel(clear=True)
        task=self.duplex.stop()
        await self.voice.close()
        if task:await A.gather(task,return_exceptions=True)

    def cut(self):
        self.dialogo.cancel()
        if self.duplex.ready and self.duplex.responding:self.duplex.blocked=True

    async def pcm(self,buf):
        if self.on:
            if self.nativo:
                if not self.duplex.ready:return
                self.duplex.input(buf)
            await self.voice.feed(buf)

    async def evento(self,k,msg='',**args):
        if k=='erroreVoce':
            if self.on:
                self.interrompi()
                await self.close()
            return await self.emit(k,msg)
        if not self.on:return
        if k=='frenoVoce':
            # Solo freno. Nessun testo del decoder rapido entra nel piano.
            # Il decoder generale resta attivo per «fermati, anzi ...».
            self.fermato=True
            self.solo_ascolto=self.nativo
            return await self.emit('resetDialogo','Attività interrotta.')
        if k=='interrompi':
            if self.movimenti:self.movimenti.nuova_frase()
            self.fermato=False
            self.solo_ascolto=False
            # Ferma anche i blocchi della risposta precedente ancora in arrivo.
            # L'ingresso PCM resta attivo per tutta la nuova frase.
            self.cut()
            self.interrompi()
            await self.emit('resetDialogo','Ti ascolto.')
        elif k=='parziale':
            cambio=_CAMBIO.search(msg.strip())
            if STOP.fullmatch(msg.strip()) or _CODA_STOP.search(msg) or (cambio and cambio.start()>0):
                if self.fermato:return await self.emit(k,msg)
                self.fermato=True
                self.interrompi()
                self.cut()
                await self.emit('resetDialogo','Attività interrotta.')
            elif not self.fermato:
                self.anticipa(msg)
            await self.emit(k,msg)
        elif k=='frase':
            if self.movimenti and not self.fermato and not STOP.fullmatch(msg.strip()):
                msg=self.movimenti.restante(msg)
                if not msg:
                    self.interrompi()
                    self.cut()
                    return await self.emit('resetDialogo','Controlla lo scorrimento. Non ripeto il gesto.')
            correzione=rettifica(msg)
            interna=revisione_interna(msg) if not correzione else None
            if interna:correzione=interna
            arresto=interna=='' or STOP.fullmatch(msg.strip()) is not None
            if correzione and self.movimenti and self.movimenti.sent:
                self.fermato=True
                correzione=''
            if correzione:
                self.fermato=False
                self.solo_ascolto=False
                msg=correzione
            elif self.fermato or arresto:
                # Anche un finale incerto dopo uno stop parziale deve restare inerte.
                self.solo_ascolto=self.nativo and (arresto or self.solo_ascolto)
                self.fermato=False
                self.interrompi()
                self.cut()
                self.dialogo.cancel(clear=True)
                return await self.emit('resetDialogo','Attività interrotta.')
            self.interrompi()
            if not msg.strip() or len(msg)>430:return
            await self.emit('finale',msg)
            if (self.movimenti and not self.nativo and self.on and not correzione
                    and self.movimenti.breve(msg)):return
            await self.emit('dialogoAttesa','Interpreto la frase sul PC…')
            esegui=self._azione_nativa if self.nativo else self.esegui
            self.dialogo.start(msg,self.modello,esegui,solo_intento=self.nativo)
