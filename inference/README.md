# Inferenza locale per Jarvis

Sono disponibili due motori con lo stesso protocollo per il client Jarvis. L'app permette di scegliere il modello locale dall'[interfaccia di Jarvis](../README.md).

- [Jarvis HIP per AMD](AMD.md) implementa direttamente Qwen4 su Radeon 8060S con un flusso di testo alla volta. Include un'API locale facoltativa e misure in sessione singola.
- Il motore C11 descritto qui sotto mantiene un modello GGUF in memoria e serve anche più richieste indipendenti in parallelo. I processi a riga di comando comunicano su stdin e stdout senza aprire porte o salvare conversazioni.

## Motore C11 con Vulkan

Il codice gestisce i gruppi, la cache dei prefissi, il campionamento greedy e le misure. I calcoli del modello, lo stato ricorrente, la memoria KV e i kernel Vulkan provengono da [llama.cpp](https://github.com/ggml-org/llama.cpp). Ispirazioni per il progetto

- [DwarfStar / ds4](https://github.com/antirez/ds4/blob/main/docs/QWEN4_35B.md) usa un modello residente e può leggere le righe della tabella n-gram quando servono. Con `--lazy` chiediamo a llama.cpp il caricamento su richiesta dei tensori contrassegnati dal backend.
- [kimi-k3-in-c](https://github.com/FareedKhan-dev/kimi-k3-in-c) misura il riuso e limita la memoria degli esperti con una cache LRU. Qui la politica LRU si applica ai prefissi di sistema. I pesi degli esperti restano affidati al backend.

Il codice del motore è stato scritto per questo progetto. Nessun peso viene distribuito.

## Compilazione

Usa header e librerie della stessa revisione. Prova Linux x86-64 con GCC e Vulkan, partendo dalla cartella `inference` e con i prerequisiti di llama.cpp già presenti.

```sh
git clone https://github.com/ggml-org/llama.cpp ../llama.cpp
cd ../llama.cpp
git checkout 8e821c7292c94a291e9b8e8ae4b4bf0debcb0e5b
cmake -S . -B build -DGGML_VULKAN=ON -DBUILD_SHARED_LIBS=ON -DCMAKE_BUILD_TYPE=Release
cmake --build build --config Release -j 4
cd ../inference
LL=$(realpath ../llama.cpp)
gcc -std=c11 -O3 -march=native -I"$LL/include" -I"$LL/ggml/include" engine.c -o engine \
  -L"$LL/build/bin" -Wl,-rpath,"$LL/build/bin" -lllama -lggml -lggml-base -lstdc++ -lm -lpthread
```

Per Windows x64 la prova ha usato LLVM-MinGW UCRT e [llama.cpp b13385](https://github.com/ggml-org/llama.cpp/releases/tag/b13385) con Vulkan. Con gli header in `include`, le librerie di importazione MinGW in `lib` e le DLL corrispondenti in `bin`, esegui da PowerShell

```powershell
x86_64-w64-mingw32-clang.exe -std=c11 -O3 -DLLAMA_SHARED -DGGML_SHARED -DGGML_BACKEND_SHARED -Iinclude engine.c -Llib -lllama -lggml -lggml-base -o bin/engine.exe
```

Le API di batch e decodifica usate in questa revisione risultano deprecate. Con altre revisioni ricontrolla la compatibilità. Usa solo DLL e pesi di provenienza verificata.

## Prova interattiva

```sh
./engine /percorso/modello.gguf --lanes 4 --variable --prefixes 2 --ctx 2048 --tokens 128
```

Su Windows usa `bin\engine.exe`. Se il modello ha più parti indica il primo GGUF. Dopo il messaggio `R` scrivi, una riga per volta

```text
Rispondi brevemente in italiano.
@2
Qual è la capitale della Finlandia?
Quanti minuti ci sono in tre ore?
@1
Dammi un sinonimo di veloce.
@prefix
Traduci in francese.
@1
Buona sera
```

- `T` contiene la corsia a partire da zero e i byte del token in esadecimale. Decodifica UTF-8 separatamente per ogni corsia.
- `M` chiude il gruppo. Include tempo al primo token (TTFT), token prodotti, velocità complessiva, velocità per richiesta, prefissi riusati ed espulsioni. `gpu_samples` conta i token restituiti dal backend, inclusi eventuali indicatori di fine.
- Senza `--variable`, invia la prima riga di sistema e poi gruppi di esattamente `--lanes` richieste, senza intestazioni. Ogni richiesta riparte dalle istruzioni selezionate. Per tornare a un profilo precedente, usa `@prefix` e ripeti esattamente la sua riga. La chiave confronta tutti i token.
- Il limite di memoria è espresso in sequenze. Il contesto riservato è `ctx × (lanes + prefixes)`, massimo 262144 posizioni. Le reti ricorrenti richiedono anche memoria per lo stato di ogni sequenza. Parti con poche corsie.
- Il formato è ChatML testuale. La selezione automatica cerca il marcatore di ragionamento nel template GGUF. `--plain` e `--no-think` permettono di scegliere rispettivamente il formato semplice o il blocco di ragionamento vuoto. Nessun interprete Jinja.
- Il processo è per un solo utente fidato. Non è un servizio multiutente. Non trattare le risposte come comandi. Righe di controllo non valide, token speciali, input troppo lunghi e gruppi troncati arrestano il processo. Il limite include l’output.

## Uso da Python 3.10+

```python
import asyncio
from resident import Resident

async def main():
    async with Resident("./engine", "modello.gguf", "Rispondi in italiano.", lanes=4) as worker:
        print(await asyncio.gather(worker.complete("Quanto fa 5+8?"), worker.complete("Traduci book.")))
        async for part in worker.stream("Riassumi la fotosintesi."):
            print(part, end="", flush=True)

asyncio.run(main())
```

Il client raggruppa le richieste disponibili nello stesso giro del ciclo asincrono. Una richiesta successiva attende il gruppo in corso. L'annullamento interrompe la consegna al chiamante. Il calcolo del gruppo già inviato termina sul dispositivo. Uscendo dal contesto il processo viene chiuso. La coda accetta fino a quattro gruppi in attesa.

## Misure riproducibili

```sh
python -m unittest test_resident
python italiano.py ./engine modello.gguf --load lazy
python italiano.py ./engine modello.gguf --load lazy --keys
python bench.py ./engine modello.gguf --load lazy --lanes 1 4 1 --resident
python bench.py ./engine modello.gguf --load lazy --lanes 1 4 1 --resident --split-last
python bench.py ./engine modello.gguf --load lazy --lanes 4 --no-cache
python bench.py ./engine modello.gguf --load lazy --lanes 64 128 --resident --blocks 9
```

Scegli `--load direct` al posto di `--load lazy` per provare la lettura diretta di un modello interamente residente. Per il confronto del campionamento ripeti con `--gpu-sample`. Verifica sullo stderr che il modello stia usando il dispositivo previsto. Evita la prova da 128 corsie sui sistemi con poca memoria.

La prova include un gruppo di controllo con numeri diversi per corsia, poi tre gruppi con richieste di racconti e un limite di 64 token ciascuna. Le mediane escludono caricamento del modello, tokenizzazione e coda. La velocità totale comprende la valutazione del prompt e la generazione. La decodifica esclude il primo token di ciascuna corsia. Un prompt diverso, una sequenza più lunga o un utente che parla cambiano i risultati. La prova italiana controlla 12 oggetti JSON con uguaglianza rigorosa e una sequenza di sei cambi di profilo. Nessuna azione è eseguita sul computer.

## Misure del 16 dicembre 2026

[42 misure di generazione su AMD in CSV](amd.csv). Test locale su Ryzen AI Max+ 395 e Radeon 8060S con Vulkan, Linux, singolo processo, limite di CPU del processo di prova 150%, tre misure per gruppo. Il sistema eseguiva anche altri servizi. I tentativi interrotti a 85 °C non hanno prodotto una serie completa. Le cifre descrivono questa configurazione e non costituiscono un confronto con altri motori.

| Modello e gruppo | Primo token | Token/s totali | Token/s per richiesta |
|---|---:|---:|---:|
| Qwen4 35B, 1 richiesta | 93 ms | 48,8 | 48,8 |
| Qwen4 35B, 4 richieste | 165 ms | 122,6 | 30,7 |
| Qwen4 35B, ritorno a 1 | 91 ms | 49,4 | 49,4 |
| Qwen3-Next 80B, 1 richiesta | 162 ms | 62,5 | 62,5 |
| Qwen3-Next 80B, 4 richieste | 187 ms | 132,8 | 33,2 |
| Qwen3-Next 80B, ritorno a 1 | 115 ms | 65,6 | 65,6 |

Serie `comparison1/2/3`, opzioni `--resident --lanes 1 4 1`. I modelli hanno tokenizzatori e quantizzazioni diverse. Le stesse istruzioni occupano 658 token con Qwen4‑35B‑A3B UD-Q4_K_M (`--load lazy`) e 843 con [Qwen3‑Next‑80B‑A3B Instruct Q3_K_M](https://huggingface.co/unsloth/Qwen3-Next-80B-A3B-Instruct-GGUF/tree/6688872b7a4e5eb8a121ceea08009530a024ba1d) (`--load direct`). Il tempo di caricamento iniziale era rispettivamente 18,1 e 11,4 secondi, escluso dalle colonne.

### Quando ci sono molte richieste

La serie `fused` usa il calcolo del primo token nell'ultimo blocco di lettura. `split` usa `--split-last` per separare quel passaggio. La prima richiesta singola a regime ha impiegato 92 ms contro 126 ms in queste serie. Le velocità di generazione variano fra le esecuzioni. Il test non isola ogni causa della variazione.

Nella prova separata con `--blocks 9 --resident --lanes 64 128`, Qwen4 ha prodotto 261,7 e 267,5 token/s totali. Le serie sono riconoscibili nel CSV dal numero di corsie e dal prefisso di 173 token. A 128 richieste il primo token è arrivato dopo 5,99 secondi e il singolo flusso ha ricevuto circa 2,09 token/s. Il controllo numerico ha restituito 128 numeri esatti su 128. Non misura la qualità dei racconti.

### Italiano e cache

| Prova | Qwen4 35B | Qwen3-Next 80B |
|---|---:|---:|
| Oggetto JSON esatto | 7/12 | 5/12 |
| Chiavi ripetute con `--keys` | 11/12 | 7/12 |
| Cambi di istruzioni ABACAB | 6/6 | 6/6 |

Nel secondo passaggio abbiamo ripetuto i nomi delle chiavi senza inserire i valori attesi. È una verifica successiva all'analisi degli errori. I casi sono gli stessi e il campione è piccolo. Il primo passaggio conta come errore anche un orario giusto sotto una chiave diversa. Nel secondo passaggio Qwen4 ha sbagliato il calcolo dell'orario di tre processi concorrenti. Entrambi i modelli hanno riusato due prefissi e ne hanno espulsi tre compreso quello iniziale, con un budget di due. Il conteggio LRU riguarda le istruzioni. Le risposte sono state generate ogni volta.

Su Windows x64, RTX 4080 SUPER con Qwen2.5 7B Q4_K_M e `--gpu-sample --resident --lanes 1 4 1`, abbiamo misurato 121,2 / 337,5 / 121,8 token/s complessivi, con 25 / 46 / 25 ms al primo token. I numeri Windows riguardano il modello 7B e non permettono di confrontare le due GPU.
