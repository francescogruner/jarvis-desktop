"""Confronto facoltativo di Fish ATD e del freno italiano di Jarvis su audio sintetico.
Non apre il microfono, non esegue azioni e non scarica modelli. Vedi README.md.
"""
import base64
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import time
import types

REVISION = "3fd38d6f911f669452215168e4f97811acee70f7"
HASHES = {
    "LICENSE": "e0a52a9afc2f35ee342aca65b67d68f06164e7ce86da4d08bd763c28d3ddac29",
    "NOTICE": "03d2cb21a862b12a1036ee974761661795cec813bb142f50bd2960ba312ee74a",
    "README.md": "cfe934c28c9a2699badddab896c2a1508b29f15db82421358a4bd5c6e12ada81",
    "audio_encoder_fish_atd.py": "97f95042f65e61628924780d7c1d30c9066f78a85b1ef34aef7a7e49140efd81",
    "audio_mel.py": "3148a46e6cb26d8b8853133ba3056f8d923d21f87d8fc929986d6ff1fedc1719",
    "config.json": "b12197824f0c3e416b1a9ac87f03094b73baebe63bc1a2e39f8de1db0a397a79",
    "configuration_fish_atd.py": "d28e3bbe3163f5d3d5e18928d815f05ae7a64ed21e6a21f3307d1b0eb95c8943",
    "decode_chain.py": "26b78a8990e173579e00be7c61370380e808aede372646263a969df1f5afd1ed",
    "mel_calibration.json": "542feac35e0097d1ad200d715d8b4bb8e6537ea1706d308a22a44501e4a10dd9",
    "model-00001-of-00002.safetensors": "df1789e5ce032198cb610253147c4fb11b588cb4847e2dc99f7eb8dab81282cb",
    "model-00002-of-00002.safetensors": "b154c0d7de87c9cba3b47443f1999dd137e5722abfe7260a1ded81fc7051305e",
    "model.safetensors.index.json": "10e1309b3119aa44315646fc9066e9cc2bcb0594230f3d502a46624694b712ab",
    "modeling_fish_atd.py": "f7dcf9d030e632aca064502e8a5a1d38a4745b25bc3328855c32455a739259f7",
    "requirements.txt": "35420d78b62666beb23c23d75b8d80774a9eec713bf88bf8e91832f3cfc7e09f",
    "streaming_engine.py": "ced1f27f5132ee7b7a19154f413a97c74ee5a303ac9170ce925e9f27e34e77a4",
    "tokenizer.json": "a4a05e95d9a9b1ade6d108dc001bf7fd191eea4421cbcdbd8c33bb9bce5fc125",
    "tokenizer_config.json": "80b574bd9d458dcd59f4a08052ef49e5cd9462bbd042ea641aa3377bd5c1d2fd"
}

WORDS = (
    "fermati", "si", "si va bene", "aspetta", "basta", "ok",
    "scorri in basso e poi leggi il titolo della pagina",
    "annulla", "perfetto", "anzi no", "Quanto fa due più due", "grazie",
    "Come nascono le aurore polari",
)


def suono(frase):
    if frase not in WORDS:
        raise ValueError("Solo le frasi sintetiche di questa prova")
    ps=r"""
Add-Type -AssemblyName System.Speech
$engine=New-Object System.Speech.Synthesis.SpeechSynthesizer
$voice=$engine.GetInstalledVoices()|Where-Object {$_.VoiceInfo.Culture.Name -eq 'it-IT'}|Select-Object -First 1
if(-not $voice){throw 'Serve una voce Windows italiana'}
$engine.SelectVoice($voice.VoiceInfo.Name)
$format=New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,[System.Speech.AudioFormat.AudioChannel]::Mono)
$buffer=New-Object System.IO.MemoryStream
$engine.SetOutputToAudioStream($buffer,$format)
$engine.Rate=-1
$engine.Speak($env:JARVIS_TESTO_PROVA)
$engine.Dispose()
[Convert]::ToBase64String($buffer.ToArray())
"""
    out = subprocess.check_output(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps],
        env=dict(os.environ, JARVIS_TESTO_PROVA=frase),
        creationflags=subprocess.CREATE_NO_WINDOW, timeout=15)
    return base64.b64decode(out)


def verifica(directory):
    # La revisione contiene codice Python. Controlla prima anche i pesi,
    # importa come pacchetto privato senza aggiungere la directory al PATH.
    for name, digest in HASHES.items():
        f = directory / name
        with f.open("rb") as src:
            if f.is_symlink() or hashlib.file_digest(src, "sha256").hexdigest() != digest:
                raise ValueError("File diverso dalla revisione indicata " + name)
    for f in directory.iterdir():
        if f.is_dir() or f.name not in HASHES:
            raise ValueError("Servono solo i file indicati in HASHES. File extra " + f.name)


def gpu():
    line = subprocess.check_output(
        ["nvidia-smi", "--id=0", "--query-gpu=temperature.gpu,memory.free",
         "--format=csv,noheader,nounits"], text=True, timeout=6,
        creationflags=subprocess.CREATE_NO_WINDOW)
    temp, free = map(int, line.strip().split(","))
    if temp >= 78 or free < 1400:
        raise RuntimeError("Prova fermata per temperatura o memoria")
    return temp, free


def carica(directory):
    import torch
    from transformers import AutoTokenizer
    # Importa esclusivamente i sorgenti della revisione controllata.
    package = types.ModuleType("fish_test")
    package.__path__ = [str(directory)]
    sys.modules[package.__name__] = package
    from fish_test import streaming_engine as engine
    from fish_test.modeling_fish_atd import FishAtdForConditionalGeneration
    from fish_test.configuration_fish_atd import FishAtdConfig

    class Local:
        @staticmethod
        def from_pretrained(root, **kw):
            kw.pop("trust_remote_code", None)
            config = FishAtdConfig.from_pretrained(root, local_files_only=True)
            return FishAtdForConditionalGeneration.from_pretrained(
                root, config=config, local_files_only=True, **kw)

    class Tokenizer:
        @staticmethod
        def from_pretrained(root, **kw):
            return AutoTokenizer.from_pretrained(root, local_files_only=True, trust_remote_code=False)

    if gpu()[1] < 13000 or not torch.cuda.is_bf16_supported():
        raise RuntimeError("Serve una GPU CUDA BF16 con almeno 13000 MiB liberi")
    engine.AutoModel = Local
    engine.AutoTokenizer = Tokenizer
    model = engine.AtdStreamingEngine(directory)
    model.warmup()
    return model


def confronta(directory):
    os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", HF_HUB_DISABLE_PROGRESS_BARS="1")
    verifica(directory)
    import torch
    import numpy as np
    import vosk
    from voce_portatile import _Stream

    vosk.SetLogLevel(-1)
    stream = _Stream()
    samples = [(text, bytes(20480) + suono(text) + bytes(60000)) for text in WORDS]
    engine = carica(directory)
    durations = []
    temps = []
    for text, raw in samples:
        engine.reset()
        x = np.frombuffer(raw, dtype="<i2").astype("float32") / 32768
        offset = 0
        events = []
        for k in range((len(x) - 240) // 5120):
            end = 5360 + k * 5120
            started = time.perf_counter()
            result = engine.step(x[offset:end], playing=True)
            elapsed = (time.perf_counter() - started) * 1000
            if k:
                durations.append(elapsed)
            offset = end
            label = result.decoded_token[2:-2].removeprefix("user_")
            if not label.startswith("background"):
                events.append((end // 16 - 640, label))
        cuts = []
        for n in range(0, len(raw) - 639, 640):
            for kind, _ in stream.advance(raw[n:n+640], True):
                if kind == "interrompi":
                    cuts.append((n + 640) // 32 - 640)
        temps.append(gpu()[0])
        print(text, "Jarvis", cuts, "Fish", events, flush=True)
    print("Fish ms per blocco dopo il primo, p50 p90 p99", np.percentile(durations,[50,90,99]))
    print("Picco allocato GiB", round(torch.cuda.max_memory_allocated() / 2**30, 2),
          "Temperatura massima campionata", max(temps))


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "--confronta" or not sys.dont_write_bytecode:
        raise SystemExit("python -B confronto_atd.py --confronta DIRECTORY_VERIFICATA")
    confronta(Path(sys.argv[2]).resolve())
