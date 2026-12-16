"""Adattatore locale per il processo C a una corsia, senza endpoint o comandi di shell."""
import asyncio
from contextlib import aclosing
import json
import os
from pathlib import Path
import re

from provider_modelli import ErroreModello, _oggetto


_CTX = 512
_TOKEN = 96
# Scarta subito le richieste molto lunghe. Solo il tokenizer del GGUF
# conosce il numero esatto di token per quelle più brevi.
_BYTES = 1100
_SISTEMA = 'Rispondi brevemente in italiano. Segui il formato richiesto.'
_MARCATORI = re.compile(r'<\||</?think>|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]',re.I)
_SPAZIO = ('La richiesta supera lo spazio del motore C. Nessun testo tagliato. '
           'Avvia la sessione con il modello locale di supporto o usa una richiesta più breve.')


class ErroreC(ErroreModello):
    """Solo messaggi fissi per l'interfaccia. Mai percorsi, prompt o stderr."""


def _percorso(nome, estensione):
    valore = os.getenv(nome,'')
    p = Path(valore)
    for passaggio in range(2):
        if not p.is_absolute() or str(p).replace('\\','/').startswith('//'):
            raise ValueError()
        if os.name == 'nt':
            import ctypes
            if (':' in str(p)[2:] or len(p.drive)!=2 or
                    ctypes.windll.kernel32.GetDriveTypeW(p.anchor) not in (2,3,6)):
                raise ValueError()
        if not passaggio:
            p = p.resolve(strict=True)
    if not p.is_file() or (estensione and p.suffix.lower()!=estensione):
        raise ValueError()
    return p


def percorsi():
    try:
        exe = _percorso('JARVIS_ENGINE','.exe' if os.name=='nt' else '')
        modello = _percorso('JARVIS_GGUF','.gguf')
        if exe==modello or not os.access(exe,os.X_OK):
            raise ValueError()
        return exe,modello
    except (ValueError,RuntimeError,OSError):
        raise ErroreC('Controlla i percorsi assoluti del motore C e del modello GGUF sul PC.') from None


def stato():
    if not (os.getenv('JARVIS_ENGINE') or os.getenv('JARVIS_GGUF')):
        return 'assente'
    try:
        percorsi()
    except ErroreC:
        return 'invalido'
    return 'pronto'


def _controlla(testo):
    if (not isinstance(testo,str) or not testo.strip() or len(testo)>120_000
            or _MARCATORI.search(testo)):
        raise ValueError('Testo non ammesso dal motore C.')
    testo.encode('utf-8',errors='strict')


def _riga(valore):
    # JSON conserva esattamente i ritorni a capo e separa ruoli e testo.
    return json.dumps(valore,ensure_ascii=False,separators=(',',':')).replace(
        '\u2028',r'\u2028').replace('\u2029',r'\u2029').replace('\x85',r'\u0085')


def conversazione(messaggi):
    if not isinstance(messaggi,(list,tuple)) or not 1<=len(messaggi)<=10:
        raise ValueError('Numero di messaggi non valido.')
    righe = []
    ruolo = 'user'
    for i,m in enumerate(messaggi):
        if type(m) is not dict or set(m)!={'role','content'}:
            raise ValueError('Messaggio non valido.')
        r,s = m['role'],m['content']
        if not i and r=='system':
            pass
        elif r==ruolo:
            ruolo = 'assistant' if r=='user' else 'user'
        else:
            raise ValueError('Ruolo non valido.')
        _controlla(s)
        righe.append([r,s])
    if righe[-1][0]!='user':
        raise ValueError('Manca la richiesta.')
    return 'Continua la conversazione. '+_riga(righe)


class MotoreC:
    cloud = False
    nome = 'C · GGUF'

    def __init__(self,emit,supporto=None):
        if supporto is not None and supporto.cloud is not False:
            raise ValueError('Il modello di supporto deve essere locale.')
        self._file = percorsi()
        self._lock = asyncio.Lock()
        self._worker = None
        self._closed = False
        self._emit = emit
        self.supporto = supporto

    async def open(self):
        # Caricamento differito: il WebSocket può ricevere Stop anche durante il load.
        if self._closed:
            raise asyncio.CancelledError
        return self

    async def _rilascia(self):
        worker,self._worker = self._worker,None
        if worker is not None:
            await worker.close()

    async def close(self):
        self._closed = True
        try:
            await self._rilascia()
        finally:
            if self.supporto is not None:
                await self.supporto.close()

    async def _avvia(self):
        from inference.resident import Resident
        worker = Resident(*self._file,_SISTEMA,lanes=1,ctx=_CTX,tokens=_TOKEN,timeout=90,
                          int8=os.getenv('JARVIS_AMD_INT8')=='1',
                          mtp=os.getenv('JARVIS_AMD_MTP')=='1')
        await worker.__aenter__()
        if self._closed:
            await worker.close()
            raise asyncio.CancelledError
        self._worker = worker
        if (not isinstance(worker.ready,dict) or worker.ready.get('lanes',1)!=1
                or worker.ready.get('plain',1)!=1):
            raise ErroreC('Il motore richiede un modello GGUF con ChatML semplice.')

    async def _stream(self,prompt,limite):
        await self.open()
        if len(prompt.encode('utf-8'))>_BYTES:
            raise ErroreC(_SPAZIO)
        # Una richiesta alla volta, compresa la lettura delle metriche finali.
        async with self._lock:
            await self.open()
            completo = False
            try:
                if self._worker is None:
                    await self._avvia()
                hip = self._worker.ready.get('backend')=='hip-gfx1151'
                await self._emit('motoreLocale','Testo · Jarvis HIP · gfx1151' if hip else 'Testo · motore C sul PC')
                await self.open()
                worker = self._worker
                worker.metrics = None
                size = 0
                async with aclosing(worker.stream(prompt)) as token:
                    async for parte in token:
                        if self._closed:
                            raise asyncio.CancelledError
                        if not isinstance(parte,str) or '\ufffd' in parte or '\x00' in parte:
                            raise ErroreC('Il motore C ha prodotto testo non valido.')
                        size += len(parte)
                        if size>100_000:
                            raise ErroreC('Risposta del motore C troppo lunga.')
                        yield parte
                if self._closed:
                    raise asyncio.CancelledError
                m = worker.metrics or {}
                n = m.get('tokens')
                ultimo, = m['streams']
                if (m.get('lanes')!=1 or ultimo.get('eos')!=1 or type(n) is not int
                        or not 0<n<=min(_TOKEN,limite) or ultimo.get('n',n)!=n or not size):
                    raise ErroreC('Risposta incompleta del motore C. Chiedi una risposta più breve.')
                completo = True
            except ErroreC:
                raise
            except (OSError,ValueError,RuntimeError,ImportError,TypeError,KeyError,AttributeError,
                    asyncio.QueueFull,asyncio.TimeoutError):
                if self._closed:
                    raise asyncio.CancelledError
                raise ErroreC('Il motore C non risponde o il testo non entra nei 512 token. '
                             'Controlla il modello o abilita il supporto locale.') from None
            finally:
                # L'annullamento dell'iteratore da solo lascia in corso il calcolo.
                # Chiudi la lane e riparti pulito soltanto alla richiesta seguente.
                if not completo:
                    await self._rilascia()

    async def secondo(self,motivo):
        await self.open()
        if self.supporto is None or self.supporto.cloud is not False:
            raise ErroreC('Serve un modello locale di supporto per questa operazione.')
        await self._emit('motoreLocale',motivo+' · '+self.supporto.nome+' sul PC')
        await self.open()
        return self.supporto

    async def call(self,op,value,limit=500,structured=False):
        if op!='testo' or type(limit) is not int or not 16<=limit<=8192 or type(structured) is not bool:
            raise ValueError('Richiesta al motore C non valida.')
        _controlla(value)
        prompt = _riga(value) if re.search(r'[\r\n\t\u2028\u2029\x85]',value) else value
        if structured:
            prompt = 'Solo JSON. '+prompt
        try:
            testo = ''.join([p async for p in self._stream(prompt,limit)]).strip()
            if not testo:
                raise ErroreC('Il motore C non ha prodotto testo.')
            if structured:
                try:
                    _oggetto(testo)
                except ValueError:
                    raise ErroreC('Il motore C non ha restituito una decisione valida.') from None
            return testo
        except ErroreC:
            if self.supporto is None:
                raise
            modello = await self.secondo('Supporto testo')
            return await modello.call(op,value,limit,structured)

    def dialogo(self,messaggi):
        return self._stream(conversazione(messaggi),_TOKEN)

    async def visual(self,prompt,limit,jpeg):
        modello = await self.secondo('Visione')
        return await modello.visual(prompt,limit,jpeg)

    async def sequenza(self,prompt,limit,frames):
        modello = await self.secondo('Visione')
        return await modello.sequenza(prompt,limit,frames)
