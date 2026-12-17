"""Voce italiana facoltativa, tutta locale. Nessuna registrazione o richiesta di rete.

Installazione manuale nell'ambiente Python di Jarvis: python -m pip install vosk
Istruzioni del progetto: https://alphacephei.com/vosk/install
Da https://alphacephei.com/vosk/models scegliere Italian, vosk-model-small-it-0.22.
Estrarre la cartella in modelli/vosk-model-small-it-0.22 accanto a questo file,
oppure impostare JARVIS_VOSK_MODEL sulla cartella estratta (contenente am e conf).
Il modello non viene mai cercato o scaricato in automatico.

Una Voce per sessione WebSocket autenticata sul loopback. Attendere open() prima
di abilitare il microfono. Inoltrare PCM16 little endian mono a 16 kHz a feed()
in ordine. Su Stop o disconnessione chiamare close() per scartare anche la frase
in corso. Solo 'frase' è testo definitivo, 'parziale' serve per l'anteprima.
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import sys
from array import array
from collections import deque
from pathlib import Path

_MODEL = Path(__file__).resolve().parent / "modelli" / "vosk-model-small-it-0.22"
_RATE = 16000
_FRAME = 640  # 20 ms


def _load():
    import vosk

    folder = Path(os.environ.get("JARVIS_VOSK_MODEL") or _MODEL).expanduser()
    if not (folder / "am" / "final.mdl").is_file() or not (folder / "conf").is_dir():
        raise FileNotFoundError("Modello italiano mancante")
    # Passare il percorso, mai lang o model_name (abiliterebbero la ricerca online).
    model = vosk.Model(str(folder.resolve()))
    return model, vosk.KaldiRecognizer(model, _RATE)


def _rms(frame):
    samples = array("h", frame)
    if sys.byteorder != "little":
        samples.byteswap()
    return math.sqrt(sum(x * x for x in samples) / len(samples)) / 32768


def _text(payload, key):
    value = json.loads(payload).get(key)
    return " ".join(value.split()) if isinstance(value, str) else ""


# Assensi brevi pronunciati mentre parla Jarvis. Se segue anche una sola
# parola diversa si tratta invece di una nuova richiesta, comprese le correzioni.
_ASSENSI = frozenset({
    "sì", "si", "ok", "okay", "va bene", "d'accordo", "certo", "capito", "bene",
    "giusto", "perfetto", "mh", "mhm", "ah", "eh", "aha", "uh", "oh",
    "sì sì", "si si", "ok ok", "sì va bene", "si va bene", "ah sì", "ah si",
})


_ARRESTI = frozenset({
    "stop", "basta", "ferma", "fermati", "aspetta", "pausa", "annulla", "interrompi", "no",
})


def _assenso(text, partial=False):
    clean = text.casefold().replace("’", "'").strip(" .,!?")
    return clean in _ASSENSI or (partial and clean in {"va", "d", "d'", "e", "è", "ho", "sì va", "si va", "ah sì va"})


def _smart_turn(model):
    # Il file è facoltativo e verificato da turni.runtime prima dell'uso.
    if type(model).__module__ != "vosk" or os.getenv("JARVIS_SMART_TURN") == "0":
        return None
    try:
        import turni
        turni.runtime()
        return turni.score
    except Exception:
        return None


def _brake(model):
    # Vocabolario di contrasto: una grammatica di soli stop tende a sentire
    # «basta» anche in «va bene». Non usare mai questo decoder per eseguire.
    if type(model).__module__ != "vosk" or os.getenv("JARVIS_FRENO") == "0":
        return None
    try:
        import vosk
        parole = sorted(_ARRESTI | _ASSENSI | {
            "voglio", "adesso", "dai", "senti", "come", "che", "mostra", "apri",
            "anzi no", "mostrami", "continua", "vediamo", "dimmi", "e", "allora",
            "buongiorno", "ciao", "grazie", "cosa", "come mai", "dove", "quando",
            "vorrei", "puoi", "per favore", "mi dici", "sai", "ottimo", "[unk]",
        })
        return vosk.KaldiRecognizer(model, _RATE, json.dumps(parole, ensure_ascii=False))
    except Exception:
        return None


class _Stream:
    """Stato del riconoscitore confinato a una sola catena di chiamate seriali."""

    def __init__(self):
        self.model, self.rec = _load()
        self.smart = _smart_turn(self.model)
        self.audio = deque(maxlen=400)
        self.pending = b""
        self.pre = deque(maxlen=20)  # 400 ms prima della soglia, anche durante il TTS.
        self.noise = 0.002
        self.tail = 0
        self.reset()

    def reset(self):
        self.active = self.guarded = self.interrupted = False
        self.high = self.low = self.age = self.voiced = 0
        self.pieces = []
        self.last = self.candidate = ""
        self.pre.clear()
        self.audio.clear()
        self.end = 32
        self.brake = None

    def _interrupt(self, events):
        if not self.interrupted:
            self.interrupted = True
            events.append(("interrompi", "Ti ascolto."))

    def _early_stop(self, block):
        if not self.brake or self.interrupted or not self.guarded or self.age > 65:
            return False
        try:
            if self.brake.AcceptWaveform(block):
                self.candidate = ""
                self.brake.Result()
                return False
            if self.age % 4:
                return False
            word = _text(self.brake.PartialResult(), "partial").casefold()
            stable = word == self.candidate
            self.candidate = word
            return (stable and self.age >= 21 and self.voiced >= 9 and word in
                    {"fermati", "aspetta", "interrompi", "annulla", "stop", "basta"})
        except Exception:
            self.brake = None
            return False

    def _silence(self):
        # Un solo passaggio ONNX per pausa. Risposte alle domande più rapide,
        # più tempo per terminare frasi sospese. Un punteggio non autorizza gesti.
        if self.smart and self.low == 14 and self.voiced >= 14:
            try:
                score = self.smart(b"".join(self.audio))
                words = self.last.casefold().split()
                if score < 0.30 or (words and words[-1] in {
                    "e", "poi", "anzi", "però", "ma", "invece", "il", "la", "di", "con", "per",
                }):
                    self.end = 50
                elif score >= 0.90 and words and words[0] in {
                    "come", "perché", "quanto", "quante", "quanti", "dove", "quando", "chi", "quale",
                }:
                    self.end = 19
            except Exception:
                self.smart = None
        return self.low >= self.end

    def advance(self, pcm, speaking):
        events = []
        self.pending += pcm
        n = len(self.pending) // _FRAME * _FRAME
        frames, self.pending = self.pending[:n], self.pending[n:]
        for offset in range(0, n, _FRAME):
            block = frames[offset:offset + _FRAME]
            rms = _rms(block)
            self.tail = 10 if speaking else max(0, self.tail - 1)
            guarded = speaking or self.tail > 0
            threshold = max(0.016 if guarded else 0.009, min(0.06, self.noise * 3.2))
            if not self.active:
                self.pre.append(block)
                self.high = self.high + 1 if rms > threshold else 0
                if rms < threshold and not guarded:
                    self.noise = 0.975 * self.noise + 0.025 * rms
                if self.high < (3 if guarded else 2):
                    continue
                self.active = True
                self.guarded = guarded
                if guarded:
                    self.brake = _brake(self.model)
                self.voiced = self.high - 1
                if not guarded:
                    self._interrupt(events)
                block = b"".join(self.pre)
                self.pre.clear()
            if self.smart:
                self.audio.extend(block[i:i + _FRAME] for i in range(0, len(block), _FRAME))
            self.age += 1
            if self._early_stop(block):
                self._interrupt(events)
                events.append(("frenoVoce", ""))
            if rms > threshold * 0.68:
                self.low = 0
                self.end = 32
                self.voiced += 1
            else:
                self.low += 1
            if self.rec.AcceptWaveform(block):
                part = _text(self.rec.Result(), "text")
                if part:
                    self.pieces.append(part)
            finished = self._silence()
            if self.age >= 1500 and not finished:
                # Non trattare un comando troncato come un'autorizzazione.
                self.rec.Reset()
                self.reset()
                events.append(("erroreVoce", "Frase troppo lunga. Riprova con una richiesta più breve."))
                continue
            if finished:
                tail = _text(self.rec.FinalResult(), "text")
                phrase = " ".join(self.pieces + [tail]).strip()
                if self.voiced >= 4 and phrase and not (self.guarded and _assenso(phrase)):
                    self._interrupt(events)
                    events.append(("frase", phrase))
                elif self.last:
                    events.append(("parziale", ""))
                self.rec.Reset()
                self.reset()
            elif self.age % (3 if self.guarded and not self.interrupted else 6) == 0:
                part = _text(self.rec.PartialResult(), "partial")
                preview = " ".join(self.pieces + [part]).strip()
                if preview and self.guarded:
                    if _assenso(preview, partial=True):
                        continue
                    # Su suoni brevissimi Vosk può cambiare più volte ipotesi
                    # durante il silenzio. Solo per questi attendiamo il finale,
                    # senza rallentare le richieste esplicite di arresto.
                    if self.voiced < 20 and self.low >= 5 and preview.casefold() not in _ARRESTI:
                        continue
                if preview and preview != self.last:
                    # Per «stop» o una correzione non aspettare la frase finale.
                    self._interrupt(events)
                    events.append(("parziale", preview))
                    self.last = preview
                elif self.guarded and self.voiced >= 45 and self.low == 0:
                    # Con parlato sostenuto e decoder ancora incerto cedi il turno.
                    self._interrupt(events)
        return events


class Voce:
    def __init__(self, emit):
        self.emit = emit
        self._stream = None
        self._lock = asyncio.Lock()
        self._epoch = 0
        self._speaking = False

    def speaking(self, enabled: bool):
        """Durante la risposta il decoder continua a ricevere audio e filtra gli assensi brevi."""
        self._speaking = bool(enabled)

    async def open(self):
        epoch = self._epoch
        async with self._lock:
            if epoch != self._epoch:
                return False
            if self._stream is not None:
                return True
            try:
                stream = await asyncio.to_thread(_Stream)
            except ImportError:
                msg = "Voce locale non disponibile. Installa il pacchetto Python vosk."
            except FileNotFoundError:
                msg = "Modello italiano assente. Estrai vosk-model-small-it-0.22 in modelli oppure imposta JARVIS_VOSK_MODEL."
            except Exception:
                msg = "Impossibile inizializzare Vosk. Controlla il modello italiano locale."
            else:
                if epoch != self._epoch:
                    return False
                self._stream = stream
                return True
        if epoch == self._epoch:
            await self.emit("erroreVoce", msg)
        return False

    async def feed(self, pcm: bytes):
        epoch = self._epoch
        if not pcm or self._stream is None:
            return
        if not isinstance(pcm, (bytes, bytearray, memoryview)) or len(pcm) % 2 or len(pcm) > _RATE * 4:
            await self.emit("erroreVoce", "Audio non valido. Usa PCM16 mono a 16 kHz, fino a due secondi per blocco.")
            return
        async with self._lock:
            if epoch != self._epoch or self._stream is None:
                return
            try:
                events = await asyncio.to_thread(self._stream.advance, bytes(pcm), self._speaking)
            except asyncio.CancelledError:
                # Il thread nativo può essere ancora attivo. Non riusare quel decoder.
                self._stream = None
                raise
            except Exception:
                self._stream = None
                events = [("erroreVoce", "Lettura audio interrotta. Riattiva il microfono.")]
        for kind, msg in events:
            if self._epoch != epoch:
                return
            if kind == "interrompi":
                self._speaking = False
            await self.emit(kind, msg)

    async def close(self):
        self._epoch += 1
        self._stream = None
        self._speaking = False
