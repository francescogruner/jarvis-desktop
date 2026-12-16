"""Motore audio nativo opzionale. Nessuna porta di rete, l'audio passa solo su pipe."""
import os
import sys
from pathlib import Path
os.environ.update(HF_HUB_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1', TRANSFORMERS_OFFLINE='1')
import torch
import numpy as np
from scipy.signal import resample_poly
from haru.models import load_model
from haru.session import DuplexConfig, DuplexSession

class FastCodec:
    """Registra solo il percorso a forma fissa. Il contesto audio resta della singola sessione."""
    def __init__(self, base):
        self.base = base
        self.graphs = {}
    def reset(self):
        self.base.reset()
    def encode(self,x):
        return self._step(x,True)
    def decode(self,x):
        return self._step(x,False)
    @torch.no_grad()
    def _step(self, x, enc):
        base = self.base
        c = base.codec
        state = base.encoder_state if enc else base.decoder_state
        op = c.encoder if enc else c.decoder
        if enc:
            x=x[:,None]
        if enc not in self.graphs:
            data = torch.zeros(x.shape,device=c.device,dtype=c.dtype)
            stream = torch.cuda.Stream(device=c.device)
            stream.wait_stream(torch.cuda.current_stream())
            with torch.cuda.stream(stream):
                for _ in range(3):
                    op(data,state)
            torch.cuda.current_stream().wait_stream(stream)
            graph = torch.cuda.CUDAGraph()
            with torch.cuda.graph(graph):
                out, updated = op(data,state)
                for old,new in zip(state,updated,strict=True):
                    old.copy_(new)
            self.graphs[enc] = graph,data,out
        graph,data,out = self.graphs[enc]
        if x.shape!=data.shape:
            raise ValueError('Frame di dimensione inattesa')
        data.copy_(x)
        graph.replay()
        return out.clone()

def carta():
    from haru.prompt import render_card,card_templates
    card=dict(persona="Jarvis is a friendly, curious Italian conversational partner. He listens carefully. He replies directly in conversational Italian with one or two short sentences, and asks relevant questions. He pauses if the other person interrupts. Never claims to have acted on a computer.",
        name="Jarvis",gender="male",backchannel="mid",relationship="Two friends talking in Italian",
        situation="A casual voice chat in Italian about everyday things. Speak in Italian.")
    return render_card(card,card_templates()['templates']['en'])

def ingressi(pipe):
    """Blocchi da 133⅓ ms. Conserva la fase del filtro 3:2 tra un blocco e il successivo."""
    # Mantieni 32 campioni originali su ciascun lato del filtro.
    # I passi di lettura devono essere pari per ancorare la fase di resample_poly.
    buf = bytes(64)
    fase = 0
    while True:
        b = pipe.read(640)
        if len(b) != 640:
            return
        buf += b
        while len(buf) >= 4400:
            samples = np.frombuffer(buf, dtype='<i2').astype('float32') / 32768
            audio = resample_poly(samples, 3, 2)
            yield audio[48+fase:3248+fase]
            # Ogni coppia di campioni a 16 kHz produce 3 campioni a 24 kHz.
            coppie, fase = divmod(3200 + fase, 3)
            buf = buf[4*coppie:]


def avvia(folder,output):
    if not torch.cuda.is_available():
        raise ValueError('Haru richiede una GPU CUDA.')
    torch.set_num_threads(1)
    model=load_model(str(folder.resolve(strict=True)),device='cuda')
    guide = os.environ.get('JARVIS_HARU_GUIDA')
    voice = None
    if guide:
        from haru.audio import load_audio,prepare_reference
        voice=prepare_reference(load_audio(Path(guide)))
    session=DuplexSession(model,carta(),voice,DuplexConfig(temperature=.68,top_k=20,max_frames=6750,seed=42))
    session.start()
    session._codec=FastCodec(session._codec)
    for _ in range(3):
        session.step(np.zeros(3200,dtype=np.float32))
    output.write(b'HARU1')
    output.flush()
    for audio in ingressi(sys.stdin.buffer):
        step=session.step(audio)
        pcm=(np.clip(step.audio,-1,1)*32767).astype('<i2').tobytes()
        if len(pcm)!=6400:raise ValueError()
        output.write(pcm)
        output.flush()
        if step.done:return

if __name__=='__main__':
    output=sys.stdout.buffer
    sys.stdout=sys.stderr
    avvia(Path(sys.argv[1]),output)
