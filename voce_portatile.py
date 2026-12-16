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


class _Stream:
    """Stato del riconoscitore confinato a una sola catena di chiamate seriali."""

    def __init__(self):
        self.model, self.rec = _load()
        self.pending = b""
        self.pre = deque(maxlen=12)
        self.noise = 0.002
        self.reset()

    def reset(self):
        self.active = False
        self.high = self.low = self.age = self.voiced = 0
        self.pieces = []
        self.last = ""
        self.pre.clear()

    def advance(self, pcm, speaking):
        events = []
        self.pending += pcm
        n = len(self.pending) // _FRAME * _FRAME
        frames, self.pending = self.pending[:n], self.pending[n:]
        for offset in range(0, n, _FRAME):
            block = frames[offset:offset + _FRAME]
            rms = _rms(block)
            threshold = max(0.021 if speaking else 0.009, min(0.06, self.noise * 3.2))
            if not self.active:
                self.pre.append(block)
                self.high = self.high + 1 if rms > threshold else 0
                if rms < threshold and not speaking:
                    self.noise = 0.975 * self.noise + 0.025 * rms
                if self.high < (3 if speaking else 2):
                    continue
                self.active = True
                self.voiced = self.high - 1
                events.append(("interrompi", "Ti ascolto."))
                speaking = False
                block = b"".join(self.pre)
                self.pre.clear()
            self.age += 1
            if rms > threshold * 0.68:
                self.low = 0
                self.voiced += 1
            else:
                self.low += 1
            if self.rec.AcceptWaveform(block):
                part = _text(self.rec.Result(), "text")
                if part:
                    self.pieces.append(part)
            if self.age >= 1500 and self.low < 32:
                # Non trattare un comando troncato come un'autorizzazione.
                self.rec.Reset()
                self.reset()
                events.append(("erroreVoce", "Frase troppo lunga. Riprova con una richiesta più breve."))
                continue
            if self.low >= 32:
                tail = _text(self.rec.FinalResult(), "text")
                phrase = " ".join(self.pieces + [tail]).strip()
                if self.voiced >= 4 and phrase:
                    events.append(("frase", phrase))
                elif self.last:
                    events.append(("parziale", ""))
                self.rec.Reset()
                self.reset()
            elif self.age % 6 == 0:
                part = _text(self.rec.PartialResult(), "partial")
                preview = " ".join(self.pieces + [part]).strip()
                if preview and preview != self.last:
                    events.append(("parziale", preview))
                    self.last = preview
        return events


class Voce:
    def __init__(self, emit):
        self.emit = emit
        self._stream = None
        self._lock = asyncio.Lock()
        self._epoch = 0
        self._speaking = False

    def speaking(self, enabled: bool):
        """Segnale facoltativo del sintetizzatore per una soglia di ingresso più alta."""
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
