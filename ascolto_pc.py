from dialogo_locale import Dialogo
from duplex_locale import Duplex
from voce_portatile import Voce
import asyncio as A
import re

STOP=re.compile(
    r'(?i)^(?:jarvis[, ]+)?(?:stop|ferma(?:ti)?|basta|aspetta|annulla|pausa|lascia stare|interrompi)'
    r'(?: tutto| il lavoro| la richiesta| un momento| un attimo)?(?:,? per favore)?[.?! ]*$')


class Ascolto:
    """L'ingresso, il ragionamento e la riproduzione non si bloccano a vicenda."""
    def __init__(self,emit,esegui,interrompi,anticipa):
        self.emit=emit
        self.esegui=esegui
        self.interrompi=interrompi
        self.anticipa=anticipa
        self.voice=Voce(self.evento)
        self.dialogo=Dialogo(emit)
        self.duplex=Duplex(self._audio)
        self.nativo=self.on=self.fermato=False
        self.modello=None
        self.turn=0

    async def _audio(self,k,msg,**args):
        if not self.on:return
        if k=='duplexErrore':
            self.interrompi()
            await self.close()
        await self.emit(k,msg,**args)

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
        self.on=self.fermato=self.nativo=False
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
            self.fermato=False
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
            if self.fermato or STOP.fullmatch(msg.strip()):
                self.fermato=False
                self.interrompi()
                self.cut()
                self.dialogo.cancel(clear=True)
                return await self.emit('resetDialogo','Attività interrotta.')
            self.interrompi()
            if not msg.strip() or len(msg)>430:return
            await self.emit('finale',msg)
            await self.emit('dialogoAttesa','Interpreto la frase sul PC…')
            self.dialogo.start(msg,self.modello,self.esegui,solo_intento=self.nativo)
