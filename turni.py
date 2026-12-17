"""Smart Turn v3.2. PCM16 mono a 16 kHz, spettro log-Mel Whisper a 80 bande senza Torch."""
from pathlib import Path
from functools import lru_cache
import hashlib

@lru_cache(maxsize=1)
def runtime():
 import numpy as np
 import onnxruntime as ort
 path=Path(__file__).with_name('modelli')/'smart-turn-v3.2-cpu.onnx'
 data=path.read_bytes()
 if hashlib.sha256(data).hexdigest()!='2bb026316b14a660486a75b1733cd3fbab8c2fd0314dc9af7be49f8cca967e4f':
  raise ValueError('Modello non riconosciuto')
 opt=ort.SessionOptions();opt.intra_op_num_threads=2;opt.inter_op_num_threads=1
 session=ort.InferenceSession(data,sess_options=opt,providers=['CPUExecutionProvider'])
 # Scala Slaney. 1000 Hz corrispondono a 15 mel.
 mel=np.linspace(0,15+27*np.log(8)/np.log(6.4),82)
 hz=np.where(mel<15,mel*200/3,1000*np.exp((mel-15)*np.log(6.4)/27))
 freqs=np.arange(201)[:,None]*40
 down=(hz[2:]-freqs)/np.diff(hz)[1:]
 up=(freqs-hz[:-2])/np.diff(hz)[:-1]
 filters=(np.maximum(0,np.minimum(up,down))*2/(hz[2:]-hz[:-2])).astype('float32')
 return session,filters,np.hanning(401)[:-1].astype('float32')

def score(pcm):
 import numpy as np
 session,filters,win=runtime()
 values=np.frombuffer(pcm[-256000:],dtype='<i2').astype('float32')/32768
 values=np.pad(values,(128000-values.size,0))
 norm=(values-values.mean())/np.sqrt(values.var()+1e-7)
 samples=np.lib.stride_tricks.sliding_window_view(np.pad(norm,200,mode='reflect'),400)[::160][:800]
 power=(abs(np.fft.rfft(samples*win,axis=1))**2).astype('float32')
 mel=np.log10(np.maximum(power@filters,1e-10))
 features=(np.maximum(mel,mel.max()-8)+4)/4
 return float(session.run(None,{'input_features':np.ascontiguousarray(features.T[None],dtype='float32')})[0][0,0])
