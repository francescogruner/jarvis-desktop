"""Conversazione sul PC. Il modello conversa o rinvia la frase originale al pianificatore."""
import asyncio
from contextlib import aclosing
from motore_c import ErroreC, MotoreC
import json
import re

import aiohttp


def _separa(buffer, fine=False):
    """Emetti su punteggiatura, oppure alla prima pausa naturale in una frase lunga."""
    while buffer.strip():
        m = re.search(r'[.!?…](?=\s|$)|[,:]\s(?=.{1,})', buffer)
        if m and m.end() <= 150:
            cut = m.end()
        elif len(buffer) > 105:
            cut = buffer.rfind(' ', 36, 105)
            if cut < 0:
                cut = 105
        elif fine:
            cut = len(buffer)
        else:
            break
        part, buffer = buffer[:cut].strip(), buffer[cut:].lstrip()
        if part:
            yield part


async def frammenti(model, messages):
    if model is None or model.cloud:
        raise ValueError('Serve un modello locale.')
    if isinstance(model,MotoreC):
        pending = ''
        emesso = False
        try:
            async with aclosing(model.dialogo(messages)) as token:
                async for part in token:
                    pending += part
                    for sentence in _separa(pending):
                        pending = pending[pending.index(sentence) + len(sentence):].lstrip()
                        emesso = True
                        yield sentence
            for sentence in _separa(pending,True):
                yield sentence
            return
        except ErroreC:
            # Una risposta già ascoltata non si riproduce da capo su un altro motore.
            if emesso or model.supporto is None:
                raise
            model = await model.secondo('Supporto conversazione')
    await model.open()
    req = dict(model=model.nome, messages=messages, temperature=0.25, stream=True, max_tokens=260)
    async with model._http.post(model._url, headers=model._autorizzazione(), json=req,
                                allow_redirects=False, timeout=aiohttp.ClientTimeout(total=70, connect=5)) as r:
        if r.status != 200:
            raise ValueError('Conversazione non disponibile.')
        pending = ''
        size = 0
        complete = False
        async for line in r.content:
            size += len(line)
            if size > 1_000_000:
                raise ValueError('Risposta troppo lunga.')
            if not line.startswith(b'data:'):
                continue
            data = line[5:].strip()
            if data == b'[DONE]':
                complete = True
                break
            block = json.loads(data)
            if not block.get('choices'):
                continue
            item = block['choices'][0]
            delta = item.get('delta') or {}
            if delta.get('tool_calls') or delta.get('function_call'):
                raise ValueError('Nessuno strumento nel canale vocale.')
            if item.get('finish_reason') == 'stop':
                complete = True
            fragment = delta.get('content') or ''
            if not isinstance(fragment, str):
                raise ValueError()
            pending += fragment
            for sentence in _separa(pending):
                pending = pending[pending.index(sentence) + len(sentence):].lstrip()
                yield sentence
        if not complete:
            raise ValueError('Risposta incompleta.')
        for sentence in _separa(pending, True):
            yield sentence


class Dialogo:
    """Nessun testo generato può essere riutilizzato come comando."""
    def __init__(self, emit):
        self.emit = emit
        self.pairs = []
        self.schermo = None
        self.pending_question = None
        self.rev = 0
        self.task = None

    def cancel(self, clear=False):
        self.rev += 1
        if self.task and self.task is not asyncio.current_task():
            self.task.cancel()
        self.task = None
        if clear:
            self.pairs.clear()
            self.pending_question = None

    def start(self, text, model, execute, *, solo_intento=False):
        self.cancel()
        self.task = asyncio.create_task(self._run(text, model, execute, self.rev, solo_intento))
        return self.task

    async def _run(self, text, model, execute, rev, solo_intento):
        try:
            if model is None or model.cloud:
                raise ValueError()
            if execute is not None:
                schermo = self.schermo if not solo_intento else None
                vista = schermo.diretta_locale() if schermo else None
                opzione = ('Per una domanda su ciò che si vede ora, un confronto tra immagini '
                           'o una lettura dello schermo senza azioni usa {"tipo":"vista"}. ' if vista else '')
                prompt = ('Classifica la frase italiana detta a un assistente. Rispondi solo in JSON. '
                          + opzione + 'Usa {"tipo":"pc"} se vuole compiere un’operazione, fare una ricerca, '
                          'agire su un’app o aprire una finestra. Per domande generali, dialogo '
                          'o dubbio usa {"tipo":"chat"}. Non impartire comandi. Frase: ' +
                          json.dumps(text, ensure_ascii=False))
                choice = json.loads(await model.call('testo', prompt, 48, True))
                if rev != self.rev:
                    return
                if choice == {'tipo': 'vista'} and vista:
                    # Canale di sola risposta. Nessun testo dello schermo entra nella
                    # cronologia della conversazione, nel classificatore o nelle azioni.
                    self.pending_question = None
                    await self.emit('dialogoAttesa', 'Confronto i fotogrammi del monitor…')
                    try:
                        answer = await schermo.descrivi(text, vista)
                    except asyncio.CancelledError:
                        if rev == self.rev:
                            await self.emit('errorePC', 'Schermo cambiato o non più disponibile.')
                        return
                    if rev == self.rev and vista == schermo.diretta_locale():
                        await self.emit('frammento', answer, primo=True)
                        if rev == self.rev:
                            await self.emit('fineDialogo', answer)
                    return
                if choice == {'tipo': 'pc'}:
                    self.pairs.clear()
                    self.pending_question = None
                    await execute(text)
                    return
                if choice != {'tipo': 'chat'}:
                    raise ValueError()
                if solo_intento:
                    await self.emit('dialogoNativo', 'Conversazione con il modello vocale del PC.')
                    return
            messages = [dict(role='system', content=(
                'Sei Jarvis, un assistente vocale. Rispondi in italiano con frasi brevi e naturali, '
                'al massimo quattro frasi e senza Markdown. In questa conversazione non hai strumenti '
                'né accesso allo schermo. Non dichiarare di aver compiuto azioni.'))]
            for q, a in self.pairs[-4:]:
                messages.extend((dict(role='user', content=q), dict(role='assistant', content=a)))
            # Se il parlato è stato interrotto, conserva solo la domanda.
            # Il relativo contesto non entra nel classificatore delle azioni.
            prior = self.pending_question
            self.pending_question = text[:430]
            question = text
            if prior and re.match(r'(?i)^(?:più |in breve|invece |anzi |in una |ripeti|continua|spiegalo|dimmelo|riassumi|riformula)', text):
                question = ('Domanda precedente interrotta (solo contesto): ' +
                            json.dumps(prior, ensure_ascii=False) + '\nRichiesta attuale: ' + text)
            messages.append(dict(role='user', content=question))
            reply = []
            async with aclosing(frammenti(model,messages)) as parole:
                async for phrase in parole:
                    if rev != self.rev:
                        return
                    reply.append(phrase)
                    if len(reply) > 30 or sum(map(len, reply)) > 1700:
                        raise ValueError()
                    await self.emit('frammento', phrase, primo=len(reply)==1)
            if not reply:
                raise ValueError()
            if rev == self.rev:
                self.pending_question = None
                self.pairs = (self.pairs + [(text, ' '.join(reply))])[-4:]
                await self.emit('fineDialogo', ' '.join(reply))
        except ErroreC as e:
            if rev == self.rev:
                await self.emit('errorePC',str(e))
        except (ValueError, OSError, RuntimeError, TypeError, KeyError, aiohttp.ClientError, asyncio.TimeoutError):
            if rev == self.rev:
                await self.emit('errorePC', 'Il modello locale non risponde. Controlla il server e il modello scelto.')
