"""Adattatore a una singola sessione Haru. Nessun indirizzo di rete."""
import asyncio as A
import base64
import os
import subprocess
import sys
from array import array
from pathlib import Path
from duplex_locale import Duplex


class Haru(Duplex):
    def __init__(self,emit,python=None,model=None):
        super().__init__(emit)
        self.python=python
        self.model=model
        self._sopra=0
        self._coda=0
        self._guadagno=1.0

    def stop(self):
        self._sopra=self._coda=0
        self._guadagno=1.0
        return super().stop()

    def input(self,pcm):
        super().input(pcm)
        if not self.ready or not self.responding or self.blocked:
            self._sopra=self._coda=0
            return
        if len(pcm) not in (640,1280):return
        # Quattro blocchi di parlato sovrapposto attenuano solo l'audio generato.
        # È Vosk a decidere se interrompere. Un rumore non annulla un lavoro.
        for i in range(0,len(pcm),640):
            power=sum(v*v for v in array('h',pcm[i:i+640]))
            self._sopra=self._sopra+1 if power>=320*700**2 else 0
            self._coda=16 if self._sopra>=4 else max(0,self._coda-1)

    def _uscita(self,pcm):
        target=0.125 if self._coda else 1.0
        old=self._guadagno
        if old==target==1.0:return pcm
        # Transizione di 5 ms a 24 kHz. Nessun accesso al volume del PC.
        samples=array('h',pcm)
        for i in range(120):
            samples[i]=round(samples[i]*(old+(target-old)*(i+1)/120))
        if target!=1.0:
            for i in range(120,len(samples)):
                samples[i]=samples[i]>>3
        self._guadagno=target
        return samples.tobytes()

    async def _run(self,epoch,queue):
        proc=sender=None
        await self.emit('dialogoAttesa','Avvio Haru 4B sulla GPU. Attendi il segnale di pronto prima di parlare.')
        try:
            python=self.python or os.getenv('JARVIS_HARU_PYTHON') or sys.executable
            model=Path(self.model or os.getenv('JARVIS_HARU_MODEL','modelli/Haru-4B'))
            if not all((model/n).is_file() for n in ('config.json','model.safetensors','tokenizer.json')):
                raise ValueError()
            env=os.environ.copy()
            proc=await A.create_subprocess_exec(str(python),'-I','-B','-u',str(Path(__file__).with_name('haru_motore.py')),
                str(model.resolve()),env=env,stdin=-1,stdout=-1,stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            if await A.wait_for(proc.stdout.readexactly(5),95)!=b'HARU1':
                raise ValueError()
            if epoch!=self.epoch:return
            self.ready=True
            await self.emit('duplexPronto','Haru 4B pronto. Ascolto e voce sulla GPU del PC. Italiano sperimentale.')
            async def send():
                while True:
                    proc.stdin.write(await queue.get())
                    await proc.stdin.drain()
            sender=A.create_task(send())
            quiet=0
            while epoch==self.epoch and not sender.done():
                pcm=await A.wait_for(proc.stdout.readexactly(6400),18)
                if epoch!=self.epoch:break
                if sum(v*v for v in array('h',pcm)) < 3200*55*55:
                    if not self.responding:continue
                    quiet+=1
                    if quiet>=2:
                        self.responding=self.blocked=False
                        self._sopra=self._coda=0
                        self._guadagno=1.0
                        continue
                else:
                    quiet=0
                    self.responding=True
                if not self.blocked:
                    await self.emit('pcmLocale','',b=base64.b64encode(self._uscita(pcm)).decode('ascii'))
        except (A.IncompleteReadError, A.TimeoutError, OSError, ValueError):
            pass
        finally:
            if sender:
                sender.cancel()
                await A.gather(sender,return_exceptions=True)
            if proc and proc.returncode is None:
                try:proc.terminate()
                except ProcessLookupError:pass
                await proc.wait()
            if epoch==self.epoch:
                self.stop()
                await self.emit('duplexErrore','Haru si è fermato. Verifica ambiente, file e memoria video o scegli la voce italiana standard.')
