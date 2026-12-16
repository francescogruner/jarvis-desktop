# Jarvis HIP per Radeon 8060S

Questo motore sperimentale genera testo con [Qwen4-35B-A3B](https://huggingface.co/Qwen/Qwen4-35B-A3B). Esegue l'inferenza direttamente sulla GPU AMD. È separato dal [motore C11 basato su llama.cpp](README.md). Condivide con quest'ultimo il protocollo a righe per Jarvis.

**Quando usarlo**. Per sperimentare con i kernel su Linux e con richieste brevi. Nelle prove qui sotto il motore Vulkan era ancora più veloce e rispondeva meglio al test in italiano. Il modello predefinito dell'app resta selezionabile.

## Cosa implementa

- `gguf.hpp` legge i due file GGUF v3 in sola lettura. `tokenizer.hpp` esegue BPE e la conversione da e verso i byte con il vocabolario del modello.
- `amd.hip` gestisce i tensori, la memoria, le sequenze di operazioni HIP Graph e la cache del prefisso di sistema. Conserva uno stato ricorrente e la memoria di attenzione per quel prefisso. Ogni richiesta genera nuovamente il testo. Un cambio di istruzioni ricostruisce il prefisso.
- `amd_ops.hpp` contiene i kernel. La rete usa quattro flussi residui, 30 strati ricorrenti e 10 di attenzione causale. Il router sceglie otto esperti e usa anche quello condiviso. La tabella degli n-grammi IQ4_NL rimane mappata dal file. Per ogni token vengono lette le 16 righe necessarie.
- `--int8` quantizza gruppi di 32 attivazioni ed esegue prodotti scalari su byte con le istruzioni AMD. Riordina i pesi Q8 in memoria, separando scale e valori. La quantizzazione e l'ordine delle somme possono cambiare le risposte. Per confrontare i calcoli con attivazioni in virgola mobile togli l'opzione. Con `--eager` si possono studiare i singoli lanci dei kernel.

Il calcolo è scritto in C++17 e HIP. Il binario usa il runtime ROCm e PCRE2 a 8 bit. Non richiede libllama, ggml o PyTorch. I pesi preaddestrati sono esterni. Per il disegno abbiamo studiato l'architettura Qwen4, [l'implementazione di riferimento](https://github.com/ggml-org/llama.cpp/blob/8e821c7292c94a291e9b8e8ae4b4bf0debcb0e5b/src/models/qwen4exp.cpp), il caricamento selettivo di [ds4](https://github.com/antirez/ds4) e le misure di riuso in [kimi-k3-in-c](https://github.com/FareedKhan-dev/kimi-k3-in-c).

## Requisiti e avvio

La configurazione provata è Linux x86-64, Radeon 8060S `gfx1151` con wave32, Qwen4-35B-A3B UD-Q4_K_M diviso in due file, circa 32,77 GiB complessivi. Usa solo pesi da una fonte attendibile. Il layout dei tensori e le quantizzazioni sono specifici di questa variante. Il programma richiede almeno 26 GiB disponibili sul dispositivo all'avvio, oltre alla memoria di sistema per la mappatura dei file. I tensori trasferiti occupano 23.033.211.392 byte, esclusi buffer e runtime.

Con hipcc, header ROCm, PCRE2 di sviluppo e un compilatore C++17 installati, dalla cartella `inference` esegui

```sh
export MODEL=/percorso/Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf
hipcc --offload-arch=gfx1151 -std=c++17 -O3 -ffp-contract=fast amd.hip -lpcre2-8 -o jarvis-hip
printf '%s\n' 'Rispondi brevemente in italiano.' 'Quanto fa 2+2?' 'Qual è la capitale della Francia?' | \
  ./jarvis-hip "$MODEL" --ctx 512 --tokens 96 --int8
```

La prima riga è l'istruzione di sistema, le successive sono richieste indipendenti. Su stdout `R` segnala che il modello è pronto, `T 0` contiene i byte del token in esadecimale e `M` riporta le metriche. Ricomponi il flusso di byte prima di decodificarlo in UTF-8. Con `--variable`, ogni domanda è preceduta da una riga `@1`. Il client [resident.py](resident.py) può eseguire il processo direttamente.

```python
import asyncio
import os
from resident import Resident

async def main():
    async with Resident('./jarvis-hip', os.environ['MODEL'], 'Rispondi in italiano.',
                        lanes=1, ctx=512, tokens=96, int8=True) as worker:
        print(await worker.complete('Quanto fa 2+2? Rispondi solo in cifre.'))
        print(worker.metrics)

asyncio.run(main())
```

L'adattatore [motore_c.py](../motore_c.py) legge `JARVIS_ENGINE` e `JARVIS_GGUF` come percorsi assoluti sulla macchina che esegue il processo. Imposta anche `JARVIS_AMD_INT8=1` solo per il binario HIP. L'app Windows usa il motore C11 con Vulkan. Questa build HIP gira su Linux. Non avviare insieme due processi che caricano i pesi senza verificare prima la memoria libera.

## Chat HTTP facoltativa

Per usare il motore con altri client locali che accettano il formato Chat Completions, servono Python 3.11 o successivo e aiohttp 3.9 o successivo. Avvia il servizio nello stesso ambiente del modello. Genera una chiave casuale e usa la stessa variabile nel client.

```sh
export JARVIS_LOCAL_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(36))')"
python3 local_api.py ./jarvis-hip "$MODEL" --int8
```

Il servizio ascolta solo su `127.0.0.1:8745`. Accetta `Authorization: Bearer` con la chiave e rifiuta le richieste con intestazione Origin. Il modello si carica alla prima domanda e rimane in memoria finché il processo è attivo. Con un client Python nello stesso ambiente

```python
import json
import os
from urllib.request import Request, urlopen

body = {'model': 'jarvis-qwen4', 'temperature': 0, 'max_tokens': 48,
        'messages': [{'role': 'user', 'content': 'Perché si vedono le aurore polari?'}]}
req = Request('http://127.0.0.1:8745/v1/chat/completions',
              data=json.dumps(body).encode(),
              headers={'Authorization': 'Bearer '+os.environ['JARVIS_LOCAL_KEY'],
                       'Content-Type': 'application/json'})
with urlopen(req, timeout=130) as response:
    print(json.load(response)['choices'][0]['message']['content'])
```

- `GET /v1/models` e `POST /v1/chat/completions`. Modello `jarvis-qwen4`. Con `stream: true` restituisce eventi SSE fino a `[DONE]`.
- Un ruolo `system` facoltativo e messaggi testuali alternati `user` e `assistant`, con l'ultimo messaggio dell'utente. Il client reinvia la cronologia necessaria a ogni turno.
- Una sola generazione alla volta, scelta greedy, `n=1`, temperatura zero. `max_tokens` o `max_completion_tokens` da 1 a 256, con 96 come valore predefinito. Il client integrato di Jarvis ne riserva 96.
- Limite di **512 token complessivi**, inclusi formato dei messaggi, cronologia e budget di uscita. Le richieste fuori limite ricevono HTTP 400. Una seconda richiesta concorrente riceve 429. I campi non supportati sono rifiutati.
- Questa è un'interfaccia minima per testo. Non supporta chiamate a strumenti, audio, immagini, contesti lunghi, campionamento casuale, batching o altri modelli. Il server è destinato a un solo utente locale. Arrestalo con Ctrl+C.

## Prove riproducibili

```sh
hipcc --offload-arch=gfx1151 -std=c++17 -O3 -ffp-contract=fast test_amd.hip -o test_amd
./test_amd
g++ -std=c++17 -O2 test_tokenizer.cpp -lpcre2-8 -o test_tokenizer
./test_tokenizer "$MODEL"
GGUF_MODEL="$MODEL" python3 -m unittest test_gguf test_resident test_local_api
python3 bench_hip.py ./jarvis-hip "$MODEL" --int8
python3 bench_hip.py ./jarvis-hip "$MODEL" --int8 --quality
python3 bench_hip.py ./engine "$MODEL" --lazy
python3 bench_hip.py ./engine "$MODEL" --lazy --quality
```

Le ultime due righe richiedono il [binario C11 compilato con Vulkan](README.md). Sui sei confronti sintetici fra prodotti scalari veloci e semplici, con ingressi interi rappresentabili esattamente, lo scarto assoluto massimo è stato 0,00390625 su una soglia di 0,01. La prova non copre l'errore di quantizzazione delle attivazioni reali. Il test del tokenizer controlla le 248.320 voci, 33 token di controllo e 5 token di fine generazione.

### Misure in sessione singola

Ryzen AI Max+ 395 e Radeon 8060S, Linux. Un processo alla volta con limite CPU del 115% e altri servizi in esecuzione. Stessi file, stesso ordine di richieste e stesso budget per entrambi i motori. Due controlli brevi, poi tre generazioni da 96 token su aurore, biblioteca e numeri. La tabella mostra le mediane delle tre generazioni, con il prefisso di sistema già in cache. Il caricamento iniziale è separato dalla misura del primo token. I tempi per richiesta partono dopo la tokenizzazione ed escludono rete, voce e interfaccia.

| Versione | Generazione in token/s | Con elaborazione della domanda in token/s | Primo token in ms |
| --- | ---: | ---: | ---: |
| HIP iniziale | 23,57 | 18,72 | 1.098 |
| HIP con prodotti Q8 | 28,43 | 22,44 | 937 |
| HIP con prodotti per gli esperti | 37,22 | 29,45 | 688 |
| HIP INT8 | 40,74 | 32,46 | 626 |
| HIP INT8 con protocollo chat, seconda prova | 40,77 | 32,48 | 625 |
| C11 con llama.cpp e Vulkan | 50,57 | 48,65 | 93 |

[Scarica i tempi per ciascuna risposta](hip.csv). Le prime tre versioni HIP sono passaggi di sviluppo. Le due serie finali HIP usano gli stessi kernel e lo stesso protocollo a righe durante il benchmark. La seconda build aggiunge anche la modalità chat. Sono misure locali su pochi casi. Il picco HIP della prima serie finale è 42,49 token/s. I tempi di avvio osservati sono stati 12,26 e 12,51 secondi per HIP e 22,01 secondi per Vulkan. Il livello di cache del sistema operativo può influire.

Nel [test in italiano](italiano.py) si richiede un oggetto JSON preciso con le chiavi indicate, fino a 64 token. HIP INT8 ha risolto 10 casi su 12, Vulkan 11 su 12. Entrambi hanno sbagliato il calcolo di un orario. HIP ha anche dedotto erroneamente quante lettere erano state lette conoscendo solo il numero dei resi. Il test è piccolo e non misura la qualità generale del modello.

Per una conversazione il collo di bottiglia più evidente è il tempo al primo token. Il motore elabora ancora il testo in ingresso un token alla volta. Un prossimo esperimento utile è elaborare più token di ingresso insieme e verificare separatamente il costo per token generato.
