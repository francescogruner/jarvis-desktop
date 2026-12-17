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


def rettifica(frase):
    """Una correzione esplicita apre un nuovo turno. Mai recuperare il comando scartato."""
    m=_RETTIFICA.fullmatch(frase.strip())
    if not m:return ''
    nuova=m[1].strip()
    if STOP.fullmatch(nuova) or re.match(r'(?i)^(?:no|non|mai|annulla|basta|aspetta)\b',nuova):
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
            if STOP.fullmatch(msg.strip()):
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
            arresto=STOP.fullmatch(msg.strip()) is not None
            if correzione:
                self.fermato=False
                self.solo_ascolto=False
                msg=correzione
            elif self.fermato or arresto:
                # Anche un finale incerto dopo uno stop parziale deve restare inerte.
                self.solo_ascolto=self.nativo and arresto
                self.fermato=False
                self.interrompi()
                self.cut()
                self.dialogo.cancel(clear=True)
                return await self.emit('resetDialogo','Attività interrotta.')
            self.interrompi()
            if not msg.strip() or len(msg)>430:return
            await self.emit('finale',msg)
            await self.emit('dialogoAttesa','Interpreto la frase sul PC…')
            esegui=self._azione_nativa if self.nativo else self.esegui
            self.dialogo.start(msg,self.modello,esegui,solo_intento=self.nativo)
