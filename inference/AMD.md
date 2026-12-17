# Jarvis HIP per Radeon 8060S

Questo motore sperimentale genera testo con [Qwen4-35B-A3B](https://huggingface.co/Qwen/Qwen4-35B-A3B). Esegue l'inferenza direttamente sulla GPU AMD. È separato dal [motore C11 basato su llama.cpp](README.md). Condivide con quest'ultimo il protocollo a righe per Jarvis.

Questo motore serve a sperimentare con i kernel su Linux e con richieste brevi. Il contesto massimo del percorso HIP è 1.024 token. Per conversazioni lunghe e più richieste concorrenti conviene mantenere il server Vulkan. Il modello predefinito dell'app resta selezionabile.

## Q4 per le proposte e verifica Q8_0

Il modello principale continua a leggere i pesi Q8_0 e a scegliere il token su tutte le 248.320 voci. Con `--int8` mantiene la stessa quantizzazione delle attivazioni del riferimento. Le proposte usano copie separate a 4 bit in memoria GPU. Il GGUF resta aperto in sola lettura. Il codice in [amd_draft4.hpp](amd_draft4.hpp) conserva una scala FP16 ogni 32 valori e impacchetta due interi con segno in ciascun byte. Il formato è interno al processo.

| Opzione | Parte in Q4 |
| --- | --- |
| Nessuna | Nessuna conversione dei pesi del predittore |
| `--draft-q4 head` | Le righe selezionate dalla proiezione finale delle proposte |
| `--draft-q4 block` | Le proiezioni Q8 dello strato di previsione 40, inclusi gli esperti |
| `--draft-q4 all` | Entrambe |

L'embedding condiviso, i parametri del router e le normalizzazioni conservano il formato originale. Le tre fusioni in [amd_ops.hpp](amd_ops.hpp) preparano le attivazioni INT8 direttamente durante la normalizzazione, la combinazione dei flussi residui e l'uscita della ricorrenza. Le proiezioni che consumano gli stessi dati riusano il risultato. Sono attive per Q8 con `--int8`. Per disattivarle passa `--no-fusion`.

Dopo la compilazione descritta sotto, imposta `MODEL` al primo file Q8_0 e genera `vocab.txt` con 32.768 ID come nella sezione sulla selezione per frequenza.

```sh
python3 bench_single.py ./jarvis-hip "$MODEL" --int8 --depths 4 --draft-vocab vocab.txt --draft-q4 all
python3 bench_equivalence.py ./jarvis-hip "$MODEL" vocab.txt --draft-q4 all
```

Entrambe le prove usano il percorso diretto senza fusioni per il controllo e interrompono il confronto se cambiano ID, byte o arresto. Il secondo script esegue anche le dodici richieste JSON in italiano e tre ripetizioni per ciascuna delle ultime tre richieste in [bench_hip.py](bench_hip.py), con un limite di 384 token. Per il server locale e il client `Resident` esiste anche il parametro Python `draft_q4`. Va impostato all'avvio insieme a `int8=True` e a una profondità di previsione. Il server HTTP non consente di cambiare questa impostazione nel messaggio del client.

### Generazione su una sessione

[Velocità, accettazioni, temperature e impronte degli ID](predictions.csv). A parità di modello Q8_0, profilo energetico e limite CPU pari all'82% di un core, ogni serie parte con un processo nuovo e una richiesta da 32 token. La mediana esclude il riscaldamento e usa tre richieste separate con limite 512. La domanda Python `is_prime` è la stessa della sezione successiva. Le risposte terminano spontaneamente a 280 token. Il controllo diretto e il predittore Q8 usano il binario precedente (`shared17`). Le altre prove usano il binario intermedio `qd18` e la versione con fusioni `fuse18`.

| Previsione | Fusioni | Accettati | Mediana token/s | Con domanda | Picco CPU o GPU |
| --- | --- | ---: | ---: | ---: | ---: |
| Disattivata | No | — | 42,14 | 41,04 | 66,25 °C |
| Q8 | No | 202/300 | 83,14 | 78,78 | 70,13 °C |
| Testa Q4 | No | 200/308 | 83,13 | 78,76 | 74,38 °C |
| Strato Q4 | No | 199/312 | 84,11 | 79,55 | 68,75 °C |
| Entrambi Q4 | No | 199/312 | 84,88 | 80,32 | 69,75 °C |
| Q8 | Sì | 202/300 | 79,11 | 75,02 | 69,88 °C |
| Testa Q4 | Sì | 200/308 | 83,81 | 79,43 | 70,00 °C |
| Entrambi Q4 | Sì | 199/312 | 85,87 | 81,19 | 69,50 °C |

«Con domanda» include l'elaborazione dell'input a modello caricato. Il conteggio delle proposte include i candidati scartati al primo disaccordo. Le differenze di qualche token al secondo vanno lette con cautela. I servizi della macchina restavano attivi e l'ordine delle prove era fisso. I confronti riguardano il percorso Q8 con attivazioni INT8. Non misurano la qualità generale rispetto ai pesi BF16.

Abbiamo ripetuto la configurazione con le tre fusioni e con entrambe le proiezioni predittive in Q4. Il secondo processo ha ottenuto 73,05, 85,71 e 85,67 token/s. La mediana delle sei generazioni delle due serie è **85,69 token/s**. Nella variante sperimentale `wide18` abbiamo raddoppiato da quattro a otto le righe per gruppo nelle proiezioni Q8 su più colonne e negli esperti accoppiati. Il risultato di 86,25 token/s in una sola serie è troppo vicino alla variabilità osservata per scegliere questa variante al posto di quella verificata sull'intero insieme di prove.

### Quanto conta la prevedibilità del testo

[Il controllo su 21 richieste](bench_equivalence.py) ha prodotto 2.475 token per percorso. ID, byte emessi e arresto coincidevano in tutte le risposte. Il test esatto delle 12 richieste JSON in italiano ha dato 10/12 in entrambi i percorsi, con errori nei casi 9 e 11. Le nove prove restanti usano gli stessi tre testi del banco italiano, tre volte ciascuno, con una sessione attiva e quattro proposte. I picchi termici durante il confronto sono stati 68,25 °C in modalità diretta e 71,38 °C in modalità accelerata.

| Richiesta | Token emessi | Proposte accettate | Q8 diretto | Q4 predittivo e Q8 di verifica | Fine |
| --- | ---: | ---: | ---: | ---: | --- |
| Aurore polari | 188 | 13/40 | 42,02 | 44,09 | Spontanea |
| Biblioteca sul mare | 214 | 5/16 | 42,19 | 42,85 | Spontanea |
| Elenco di numeri | 384 | 304/304 | 42,10 | 118,09 | Limite di token |

Le due colonne di velocità riportano la mediana in token/s. L'elenco ha ottenuto 107,81, 118,09 e 118,53 token/s. La misura riguarda una sequenza ripetitiva e si è fermata al limite della prova. Non dimostra il completamento dell'elenco o il superamento dei 102,9 token/s sul problema Python. Nel testo libero la regola di interruzione delle proposte è intervenuta per la bassa percentuale di accettazioni. Per il dettaglio del metodo vedi [i confronti sullo stesso modello](#q8_0-e-sessione-singola).

## Serie precedente con Q8_0

**84,28 token/s di mediana su nove generazioni** nella prova Python descritta sotto. Una sola sessione, 280 token emessi per risposta, ragionamento incluso. Il picco di velocità è stato 85,03 token/s. I tempi di generazione escludono il primo token e il caricamento. Le tre mediane che includono l'elaborazione della domanda a modello caricato sono 73,14, 79,77 e 79,93 token/s.

| Configurazione | Proposte accettate | Mediana token/s | Picco CPU o GPU durante la prova |
| --- | ---: | ---: | ---: |
| Versione [e6d7ee3](https://github.com/francescogruner/jarvis-desktop/commit/e6d7ee31375665b0ae9f7dba811c62be7b29e4c7), nuova misura | 189/256 | 77,61 | 68,88 °C |
| Nuova versione senza proposte | — | 42,38 | 68,75 °C |
| Quattro proposte, prima serie | 202/300 | 77,47 | 69,75 °C |
| Quattro proposte, seconda serie | 202/300 | 84,28 | 67,25 °C |
| Quattro proposte, terza serie | 202/300 | 84,41 | 68,63 °C |

[Misure complete delle varianti e impronte degli ID](kernels.csv). Le prove usano `--int8` come il riferimento, la stessa coppia di file GGUF e 32.768 ID selezionati per frequenza per la sola previsione. Il confronto appaiato tra generazione diretta e terza serie ha verificato ID, byte e motivo di arresto, riscaldamento compreso. La prova con 8.192 ID ha accettato soltanto 10 proposte su 32 prima del passaggio alla generazione diretta. La mediana è scesa a 42,81 token/s.

I limiti CPU erano il 105% di un core per `reference` e l'82% per le altre prove. La riga `profile` ripete il vecchio percorso con i cronometri attivi. `adaptive` prova da sola la nuova regola di pausa. `pairs` riusa le righe degli esperti comuni a due posizioni. `compact` aggiunge il salvataggio dei fattori dello stato ricorrente. `router` aggiunge il calcolo del router su cinque posizioni, il rilascio delle pagine sorgente e la regola adattiva. Le serie finali includono il riuso dei pesi dell'esperto condiviso su cinque posizioni e la preparazione in blocco delle chiavi della previsione. Altri servizi erano in esecuzione. La variabilità delle serie e i limiti CPU diversi impediscono di attribuire tutto il guadagno a un singolo kernel.

Con quattro proposte, lo spazio GPU riservato al ripristino dello stato passa da **252,38 a 19,00 MiB**. Il kernel conserva i fattori degli aggiornamenti in FP32, poi applica soltanto il prefisso accettato. Il test [test_amd.hip](test_amd.hip) confronta bit per bit lo stato dopo uno, due, tre, quattro e cinque passi e le proiezioni degli esperti per gruppi da due a cinque posizioni. Durante il caricamento `MADV_DONTNEED` rilascia le pagine intere della mappatura del processo dopo la copia sul dispositivo. La tabella PLE resta consultabile.

Una prova di profilazione con il vecchio controllo termico si è interrotta al campione di 81,38 °C durante il caricamento. È esclusa dalle misure di velocità. Le nuove soglie sono descritte sotto. Nessuna modifica alle frequenze o al profilo energetico del sistema.

Nella nuova prova in italiano, la generazione diretta e quella con quattro proposte hanno fornito le stesse dodici sequenze di ID, gli stessi byte e lo stesso arresto. Entrambe hanno risolto 10 casi su 12, con errori nei casi 9 e 11. Questo controllo riguarda il percorso Q8 con attivazioni INT8.

Per ripetere una serie, costruisci la lista da 32.768 ID come descritto sotto. Esegui `python3 bench_single.py ./jarvis-hip "$MODEL" --int8 --depths 4 --draft-vocab vocab.txt`. La velocità varia con il formato della domanda, il contesto e la lunghezza della risposta. Il risultato su un singolo problema di programmazione non misura l'accuratezza su altri compiti.

### Confronto separato con il server Vulkan Q4

Con UD-Q4_K_M la nuova versione HIP ha riprodotto i 512 token del controllo precedente di [single.csv](single.csv) con due proposte, contesto 1.024 e lista predefinita. Ha misurato 62,56, 67,14 e 67,21 token/s.

Per il server [llama.cpp 8e821c7](https://github.com/ggml-org/llama.cpp/commit/8e821c7292c94a291e9b8e8ae4b4bf0debcb0e5b) abbiamo avviato due processi Vulkan isolati, uno alla volta. Stessi pesi Q4, una richiesta per volta, due slot, `-c 131072 -ctk f16 -ctv f16 -np 2 -ngl 999 -fa on -t 2 -tb 2 --no-warmup --lazy-mode on --fit off --spec-type draft-mtp --spec-draft-n-max 2`. Dopo 32 token di riscaldamento, tre richieste Chat Completions da 512 token con temperatura 0 e top-k 1. Le velocità vengono da `timings.predicted_per_second`.

| GGML_VK_MAX_NODES_PER_SUBMIT | Prova 1 | Prova 2 | Prova 3 | Mediana token/s | Picco |
| --- | ---: | ---: | ---: | ---: | ---: |
| Assente | 82,67 | 81,46 | 82,59 | 82,59 | 68,75 °C |
| 30 | 80,39 | 80,73 | 82,03 | 80,73 | 67,63 °C |

Le impronte dei messaggi corrispondono fra le due configurazioni nella stessa posizione, mentre cambiano tra le tre richieste. Queste misure non giustificano l'aggiunta del parametro al servizio. I tempi del server Vulkan e quelli di HIP usano contesti, risposte e cronometri diversi.

## Q8_0 e sessione singola

Oltre a UD-Q4_K_M il binario legge il [GGUF Q8_0 in due parti](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/tree/3260a77d6f04ad2a5b227b1915b6a1d148140fad/Q8_0). Servono entrambi i file nella stessa cartella. Passa il percorso della prima parte. Per ripetere le misure verifica le impronte SHA-256 prima di avviare il motore.

| Parte | Byte | SHA-256 |
| --- | ---: | --- |
| 00001 | 38.232.743.776 | `6c05843b3969dfe5cddd363859390cbd3c945442feee71928c03a15ac539ba04` |
| 00002 | 21.760.487.616 | `537fac733dd303202d4d13e517fd27eb0726b4e6452a45ae6540fa5db067ba0e` |

La tabella PLE resta mappata da disco. Il resto dei pesi del testo con lo strato di previsione occupa circa 35,57 GiB sul dispositivo. All'avvio il motore chiede almeno 39 GiB di memoria GPU libera. L'opzione `--int8` riguarda le attivazioni di alcune proiezioni. I pesi su disco restano identici. Le misure di generazione confrontano configurazioni con la stessa precisione delle attivazioni.

### Misurare senza sommare le sessioni

Dopo la compilazione descritta sotto, esegui su Linux con i sensori `k10temp` e `amdgpu` disponibili.

```sh
export MODEL=/percorso/Qwen4-35B-A3B-Q8_0-00001-of-00002.gguf
python3 bench_single.py ./jarvis-hip "$MODEL" --int8 --depths 2 4 3
```

[bench_single.py](bench_single.py) riprende la domanda Python di [probe.py](https://github.com/sudoingX/qwen4-35b-mtp/blob/master/probe.py). Con `--user-only` ogni riga contiene il limite di uscita, uno spazio e il testo dell'utente. Il motore applica il formato a singolo turno del GGUF, con ragionamento alto. Il conteggio include i token di ragionamento. Il percorso ordinario di Jarvis conserva il proprio formato di dialogo breve.

Per ogni configurazione il test carica un processo nuovo, invia la richiesta con limite 32 e ripete tre volte la stessa domanda con limite 512. Esclude il riscaldamento e confronta le tre uscite fra loro e con il controllo diretto, inclusi ID, byte e motivo di arresto. Il test esclude il caricamento del modello dai tempi. `median` misura gli intervalli dopo il primo token e `median_total` comprende anche l'elaborazione del prompt a modello residente. Le istruzioni possono essere in cache, le risposte vengono rigenerate. Le frequenze di CPU e GPU sono quelle di sistema.

Il test attende una lettura sotto 60 °C prima di avviare ogni processo. Durante il lavoro usa il valore maggiore fra i due sensori. Richiede un controllo ogni 75 ms e ogni 125 ms in pausa. Sospende il caricamento a partire da 67 °C e lo riprende sotto 61 °C. Ferma il proprio processo a 78 °C o se manca un sensore. Il campionamento può rilevare picchi oltre la soglia. Sono scelte cautelative del banco di prova. Il binario da solo non esegue questo monitoraggio.

### Ottimizzazioni disponibili

- `--draft N` sceglie da una a quattro proposte. `--mtp` equivale a `--draft 3`. I kernel HIP condividono la lettura delle matrici tra due, tre, quattro o cinque posizioni del verificatore. Ogni proposta alimenta la successiva sulla GPU e il blocco torna insieme alla CPU. Il modello principale conserva l'ultima parola su ogni ID.
- `--draft-vocab FILE` sceglie gli ID della sola testa predittiva. Il modello principale continua a confrontare tutto il vocabolario. Il binario controlla gli ID e le dimensioni, poi raccoglie le righe in una matrice separata per il predittore. Il file deve avere da 1.024 a 32.768 ID distinti e una dimensione multipla di 1.024. Non sono ammessi token di controllo.
- Le stesse opzioni sono disponibili in [local_api.py](local_api.py) e come parametri `draft` e `draft_vocab` di [Resident](resident.py). Restano disattivate all'avvio.

Per costruire la lista da testo UTF-8 pubblico, esterno alle prove, usa [draft_vocab.cpp](draft_vocab.cpp). La frequenza è calcolata sui token del modello. Tieni esclusi conversazioni, dati privati, domande e risposte della valutazione.

```sh
g++ -std=c++17 -O2 draft_vocab.cpp -lpcre2-8 -o draft_vocab
./draft_vocab "$MODEL" 16384 < corpus.txt > vocab.txt
python3 bench_single.py ./jarvis-hip "$MODEL" --int8 --depths 2 4 --draft-vocab vocab.txt
```

### Risultati Q8_0 sulla Radeon 8060S

[Misure della versione precedente e impronte degli ID](single.csv) su Ryzen AI Max+ 395 e Radeon 8060S, Linux. Una corsia attiva, `--int8` per tutte le righe HIP. Contesto allocato di 1.024 token. Stessa richiesta di programmazione, limite 512. La generazione Q8 si è chiusa spontaneamente dopo 280 token. Il controllo diretto e i percorsi MTP hanno prodotto la stessa sequenza su questo caso.

| Proposte per passo | Accettate / proposte | Prova 1 | Prova 2 | Prova 3 | Mediana token/s | Con prompt token/s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | – | 39,93 | 42,51 | 42,53 | 42,51 | 41,41 |
| 1 | 118 / 129 | 52,88 | 53,87 | 58,42 | 53,87 | 51,92 |
| 2 | 153 / 188 | 60,02 | 65,81 | 65,76 | 65,76 | 63,04 |
| 3 | 177 / 237 | 63,01 | 67,56 | 71,75 | 67,56 | 64,32 |
| 4 | 185 / 272 | 64,94 | 71,63 | 72,48 | 71,63 | 68,41 |
| 2 con lista per frequenza | 164 / 190 | 62,61 | 68,90 | 69,55 | 68,90 | 65,93 |
| 4 con lista per frequenza | 189 / 256 | 66,27 | 74,52 | 75,35 | **74,52** | 70,93 |

Con quattro proposte il guadagno sulla mediana è del 68,5% sulla lista predefinita e del 75,3% con 32.768 ID selezionati per frequenza. Il picco campionato nelle prove di codice è stato di 75,875 °C, compreso il caricamento. La prova più veloce ha raggiunto 72,375 °C. Il processo era limitato all'83% di un core CPU. Altri servizi erano in esecuzione. Si tratta di una prova breve su una sola domanda.

Nella colonna `draft_vocab` del CSV il valore 0 indica i primi 32.768 ID. Le altre righe provano una selezione per frequenza su 6.228.999 token di codice e documentazione del progetto llama.cpp, senza aggiungere le richieste della prova. Le righe `Q4_initial` risalgono alla versione intermedia con un trasferimento per proposta. Le righe `Q4` e `Q8` usano la catena sulla GPU. Il Q4 ha generato 512 token e il Q8 si è fermato prima. L'impronta SHA-256 nel CSV riporta le differenze di uscita tra formati e consente di verificare le corrispondenze all'interno di ciascuna serie.

Per ricreare la lista usata qui servono un checkout pulito di llama.cpp alla revisione indicata sotto e lo stesso tokenizer Qwen4. Imposta `LLAMA_SRC` alla cartella di quel checkout.

```sh
python3 - <<'PY' > corpus.txt
from pathlib import Path
import hashlib, os, subprocess, sys
root = Path(os.environ["LLAMA_SRC"])
names = subprocess.check_output(["git", "-C", root, "ls-files", "-z", "--",
                                 "src", "common", "ggml/src", "examples", "docs"])
corpus = bytearray()
for name in names.decode().strip("\0").split("\0"):
    f = root / name
    if f.suffix not in {".cpp", ".c", ".md", ".h", ".py"} or f.is_symlink():
        continue
    if f.stat().st_size > 500000 or "probe" in f.name or "benchmark" in f.name:
        continue
    corpus.extend(f.read_text("utf8", errors="replace").encode() + b"\n")
    if len(corpus) > 18 * 1024**2:
        break
assert hashlib.sha256(corpus).hexdigest() == "42d4080a9ea7d3731f5601e46ae773e40e38f1ad7692dd367d31bdf75d3d03b0"
sys.stdout.buffer.write(corpus)
PY
./draft_vocab "$MODEL" 32768 < corpus.txt > vocab.txt
sha256sum vocab.txt
python3 bench_single.py ./jarvis-hip "$MODEL" --int8 --depths 4 --draft-vocab vocab.txt
```

L'impronta SHA-256 della lista di 32.768 ID è `c79d6b010030ecb751a5f6451ad16d010c5d8b3dca3fd412e7c3509b2f3d345a`. Per le liste più piccole usa rispettivamente le prime 8.192 o 16.384 righe. Le tre prove della variante con lista sono state controllate anche contro l'impronta degli ID della generazione diretta.

### Riferimento Vulkan

Sul medesimo Q8_0 abbiamo verificato che `/apply-template` del server produca esattamente il prompt del percorso HIP. In un processo separato abbiamo usato la revisione [8e821c7 di llama.cpp](https://github.com/ggml-org/llama.cpp/commit/8e821c7292c94a291e9b8e8ae4b4bf0debcb0e5b) con `GGML_VK_MAX_NODES_PER_SUBMIT=30`, `-c 131072 -ctk f16 -ctv f16 -np 1 -ngl 99 -fa on -t 2 -tb 2 --no-warmup --lazy-mode on --fit off --spec-type draft-mtp` e `--spec-draft-n-max` pari a 4 o 2. Il limite CPU era l'85% di un core. Dopo 32 token di riscaldamento, tre richieste Chat Completions per configurazione con temperatura 0, top-k 1 e massimo 512 token.

| Proposte | Token nelle tre prove | Token/s del server | Mediana token/s |
| --- | --- | --- | ---: |
| 4 | 268 / 269 / 274 | 71,55 / 75,40 / 71,09 | 71,55 |
| 2 | 512 / 474 / 512 | 74,65 / 71,19 / 77,26 | 74,65 |

Le lunghezze e i testi di Vulkan sono cambiati tra esecuzioni. Il server usa un diverso contesto e un proprio cronometro. La [prova pubblicata da sudoingX](https://github.com/sudoingX/qwen4-35b-mtp/blob/master/strix-halo/README.md) riporta 102,9 token/s sul proprio ramo Vulkan con frequenza della GPU fissata in alto, profilo performance e previsione Q4_0. Le nostre prove non hanno replicato quel risultato.

Nel test italiano su 12 casi brevi il Q8_0 ha ottenuto **10/12** in tutte e tre le configurazioni provate. Attivazioni in virgola mobile, `--int8` diretto e `--int8 --draft 2` hanno prodotto gli stessi ID. Restano errati i casi 9 e 11. Il picco nei test italiani è stato di 78,5 °C. Questo piccolo insieme non dimostra l’equivalenza con il modello BF16 o un vantaggio di qualità rispetto al Q4.

## Prime prove MTP con UD-Q4_K_M

Per provare la previsione MTP passa `--mtp` al binario o a `local_api.py`, oppure `mtp=True` a `Resident`. L'adattatore di Jarvis accetta `JARVIS_AMD_MTP=1`. Usa questa opzione solo sul binario HIP e sui GGUF Q4 e Q8 indicati, con lo strato `blk.40.nextn`. Il percorso diretto resta il predefinito. Dalla riga di comando puoi usare fino a 1.024 token di contesto. Il valore predefinito e il limite HTTP restano 512.

L'idea di limitare il vocabolario della sola previsione viene dalla [prova di sudoingX sulla Radeon 8060S](https://github.com/sudoingX/qwen4-35b-mtp/blob/master/strix-halo/README.md). Qui lo strato MTP riceve lo stato del modello e l'ultimo token. Propone tre token tra i primi 32.768 ID. Il modello principale valuta quattro posizioni in blocco con tutte le 248.320 voci. Alla prima divergenza emette la scelta del modello principale e ripristina lo stato ricorrente e delle convoluzioni al punto corretto. L'attenzione causale ignora le posizioni scartate. La versione attuale attende tre passi dopo il rifiuto della prima proposta solo se il tasso cumulativo di accettazione è sotto il 50%. Dopo almeno 15 proposte, se ne accetta meno di un terzo, continua in modalità diretta fino alla fine della risposta.

```sh
python3 bench_mtp.py ./jarvis-hip "$MODEL" --int8 --task code
python3 bench_mtp.py ./jarvis-hip "$MODEL" --int8 --task text
python3 bench_mtp.py ./jarvis-hip "$MODEL" --int8 --task quality
python3 bench_mtp.py ./jarvis-hip "$MODEL" --task code
python3 bench_mtp.py ./jarvis-hip "$MODEL" --task quality
```

[Misure per caso](native_mtp.csv) su Ryzen AI Max+ 395 e Radeon 8060S. Un processo alla volta e una sessione, GGUF UD-Q4_K_M, 1.024 token di contesto, scelta greedy. I valori sono token/s durante la generazione dopo il primo token. I test confrontano ID, testo in byte e fine della generazione. `--trace-ids` scrive gli ID su stderr e va usato solo per dati di prova. Il benchmark da terminale non imposta limiti termici. Sul banco abbiamo controllato i sensori separatamente e arrestato una prova a 81 °C. Per le ripetizioni Q4 abbiamo aggiunto pause al caricamento da 72 °C fino a meno di 65 °C.

| Caso | Attivazioni del modello principale | Diretto | MTP | Token emessi |
| --- | --- | ---: | ---: | ---: |
| Funzione Python is_prime | INT8 | 40,10 | 47,98 | 165 |
| Funzione Python is_prime | Virgola mobile | 28,03 | 27,06 | 145 |
| Aurore polari | INT8 | 40,20 | 38,75 | 96 |
| Racconto sulla biblioteca | INT8 | 40,01 | 38,26 | 96 |
| Elenco di numeri | INT8 | 41,64 | 70,77 | 96 |

In tutti i 31 confronti appaiati la previsione ha conservato il risultato del relativo percorso diretto. Sono 18 richieste con `--int8` e 13 ripetute senza. Le due modalità di calcolo hanno dato entrambe 10/12 nel piccolo test in italiano. Hanno prodotto risposte diverse sul codice. Togliere `--int8` mantiene i pesi Q4. Il confronto non dimostra l'equivalenza con il modello originale. Il calcolo della proposta usa approssimazioni anche quando il modello principale usa attivazioni in virgola mobile. Nel CSV, `it` e `fp` sono i test in italiano rispettivamente con e senza `--int8`, `code` e `fpprime` le corrispondenti prove su Python. I primi due casi di `text` sono controlli brevi. Per una risposta di un solo token manca un intervallo da misurare e il valore è 0.

Il riferimento pubblicato di **102,9 token/s** usa una versione modificata di Vulkan, Q8_0, quattro proposte, contesto 131.072 e la mediana di tre esecuzioni dopo riscaldamento. Sullo stesso prompt utente, in due prove separate con llama-server Vulkan, il nostro Q4, contesto 1.024 e due proposte, abbiamo letto 81,62 e 84,52 token/s dal server, con 512 token generati. Formattazione della chat, output, compilazione e impostazioni differiscono. I dati del server vanno tenuti separati dalle misure HIP.

## Pesi BF16 sperimentali

Il [GGUF BF16 a tre file](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/tree/main/BF16) occupa circa 113 GB. La [tabella degli n-grammi](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/blob/main/engram/README.md) da 40,96 GB resta mappata sul disco. Dalle intestazioni abbiamo stimato circa 65,3 GiB per i pesi del percorso testuale caricati sulla GPU. La build richiede almeno 69 GiB liberi prima dell'avvio e rifiuta `--int8` e `--mtp` su questo formato. Il lettore riconosce BF16 dal tensore di uscita. I calcoli usano valori convertiti in virgola mobile.

Abbiamo verificato embedding, lettura della tabella, convoluzione e 128 proiezioni contro un riferimento CPU. Per le proiezioni lo scarto assoluto massimo sul campione reale è stato 7,92 × 10⁻⁸. Restano da verificare il caricamento completo e la generazione BF16. Mancano ancora misure di qualità e di velocità in questa modalità.

```sh
hipcc --offload-arch=gfx1151 -std=c++17 -O3 -ffp-contract=fast test_bf16.hip -o test_bf16
./test_bf16
```

Senza argomenti il test usa valori sintetici. Il file di campioni facoltativo contiene valori BF16 little-endian consecutivi senza intestazione, in quest'ordine. Le prime 128 righe dell'embedding di ampiezza 2.048, 2.048 valori della tabella PLE, 4 × 8.192 valori della convoluzione e 128 righe di ampiezza 2.048 della matrice di ingresso del gate degli esperti. I dati del modello restano esterni al repository.

## Cosa implementa

- `gguf.hpp` legge le parti del GGUF v3 in sola lettura. `tokenizer.hpp` esegue BPE e la conversione da e verso i byte con il vocabolario del modello.
- `amd.hip` gestisce i tensori, la memoria, le sequenze di operazioni HIP Graph e la cache del prefisso di sistema. Conserva uno stato ricorrente e la memoria di attenzione per quel prefisso. Ogni richiesta genera nuovamente il testo. Un cambio di istruzioni ricostruisce il prefisso.
- Il motore elabora il testo in ingresso in gruppi di 16, 4 o 1 token della stessa richiesta. Il kernel `fourQ8` legge una porzione dei pesi per quattro posizioni alla volta. Le convoluzioni temporali e lo stato ricorrente avanzano in ordine e l'attenzione resta causale. Il percorso `--serial` usa un token alla volta per l'ingresso.
- Quattro copie dello stato sulla GPU consentono di riprendere da un prefisso già calcolato. Il confronto richiede la corrispondenza esatta di tutti gli ID dei token precedenti. Il motore scarta la copia meno usata di recente e invalida tutte le copie se cambia il sistema. Le copie occupano in totale fino a 412,375 MiB con la capacità di 1.024 token (540,375 MiB con MTP) e vivono nel processo del singolo utente. Per disattivarle usa `--no-checkpoints`.
- `amd_ops.hpp` contiene i kernel principali e `amd_draft4.hpp` le proiezioni Q4 del predittore. La rete usa quattro flussi residui, 30 strati ricorrenti e 10 di attenzione causale. Il router sceglie otto esperti e usa anche quello condiviso. La tabella degli n-grammi IQ4_NL, Q8 o BF16 rimane mappata dal file. Per ogni token vengono lette le 16 righe necessarie.
- `--int8` quantizza gruppi di 32 attivazioni ed esegue prodotti scalari su byte con le istruzioni AMD. Riordina i pesi Q8 in memoria, separando scale e valori. La quantizzazione e l'ordine delle somme possono cambiare le risposte. Per confrontare i calcoli con attivazioni in virgola mobile togli l'opzione. Con `--eager` si possono studiare i singoli lanci dei kernel.

Il calcolo è scritto in C++17 e HIP. Il binario usa il runtime ROCm e PCRE2 a 8 bit. Non richiede libllama, ggml o PyTorch. I pesi preaddestrati sono esterni. Per il disegno abbiamo studiato l'architettura Qwen4, [l'implementazione di riferimento](https://github.com/ggml-org/llama.cpp/blob/8e821c7292c94a291e9b8e8ae4b4bf0debcb0e5b/src/models/qwen4exp.cpp), il caricamento selettivo di [ds4](https://github.com/antirez/ds4) e le misure di riuso in [kimi-k3-in-c](https://github.com/FareedKhan-dev/kimi-k3-in-c).

## Requisiti e avvio

La configurazione provata è Linux x86-64, Radeon 8060S `gfx1151` con wave32, Qwen4-35B-A3B UD-Q4_K_M diviso in due file, circa 32,77 GiB complessivi. Usa solo pesi da una fonte attendibile. Questa variante è quella usata dalle serie storiche più sotto. Per questo GGUF il programma richiede almeno 26 GiB disponibili sul dispositivo all'avvio, oltre alla memoria di sistema per la mappatura dei file. I tensori trasferiti occupano 23.033.211.392 byte, esclusi buffer e runtime.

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
python3 bench_prefix.py ./jarvis-hip "$MODEL"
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
| HIP INT8 con ingresso in blocchi (hip7) | 40,77 | 37,45 | 257 |
| HIP INT8 con blocchi e cache dei prefissi (hip8) | 40,72 | 37,08 | 258 |
| C11 con llama.cpp e Vulkan | 50,57 | 48,65 | 93 |

[Scarica i tempi per ciascuna risposta](hip.csv). Le prime tre versioni HIP sono passaggi di sviluppo. Le serie hip-int8 e hip-int8-2 usano gli stessi kernel e lo stesso protocollo a righe durante il benchmark. La seconda build aggiunge anche la modalità chat. Sono misure locali su pochi casi. Il picco HIP della serie hip-int8 è 42,49 token/s. I tempi di avvio osservati sono stati tra 11,47 e 13,02 secondi per le quattro ultime serie HIP e 22,01 secondi per Vulkan. Il livello di cache del sistema operativo può influire.

Nel [test in italiano](italiano.py) si richiede un oggetto JSON preciso con le chiavi indicate, fino a 64 token. HIP INT8 ha risolto 10 casi su 12, Vulkan 11 su 12. Entrambi hanno sbagliato il calcolo di un orario. HIP ha anche dedotto erroneamente quante lettere erano state lette conoscendo solo il numero dei resi. Il test è piccolo e non misura la qualità generale del modello.

### Quanto tempo risparmia il riuso delle istruzioni

Con il test [bench_prefix.py](bench_prefix.py) abbiamo alternato classificazione e dialogo sullo stesso modello residente. Le tre varianti condividono il prefisso di sistema. Su cinque classificazioni con istruzioni già viste, cambiando la domanda finale, la mediana al primo token è stata di 1.781 ms in serie, 611 ms con ingresso in blocchi e 210 ms con blocchi e cache. La cache ha evitato di rielaborare 64 token per ciascuna delle cinque richieste. Questi tempi misurano il primo token del classificatore, prima della risposta vocale.

Il test confronta tutti i token generati e il motivo di arresto per 11 richieste, tra cui una modifica all'inizio e una domanda lunga che causa l'espulsione dalla cache. Tutti gli 11 risultati coincidevano nelle tre modalità sul file provato. Il confronto fra hip-int8-2 e hip8 sui cinque casi di velocità ha restituito gli stessi token. Queste verifiche non provano equivalenza con i pesi originali in alta precisione. Per questa serie il processo era limitato al 100% di CPU. Una prima serie è stata interrotta per temperatura. Abbiamo atteso il raffreddamento fra un caricamento e l'altro.

### Pesi attivi per token

Per il file provato abbiamo conteggiato i byte logici dal GGUF e dal campo `weights` di avvio. Partendo da 23.033.211.392 byte, escludiamo la matrice di embedding (349.634.560 byte) tranne una riga di 1.408 byte. Dei 20.149.436.416 byte degli esperti attiviamo 8/256 per strato, pari a 629.669.888 byte. Aggiungiamo 16 righe di 72 byte dalla tabella esterna. Il totale è **3.163.812.864 byte per token**. Non è una misura dei trasferimenti fisici. Esclude il traffico delle attivazioni, della cache e delle letture ripetute.

Se ogni token richiedesse una nuova lettura completa dei pesi attivi dalla RAM, 200 token/s richiederebbero 633 GB/s. Il massimo teorico con [interfaccia da 256 bit](https://www.amd.com/en/products/processors/laptop/ryzen/ai-300-series/amd-ryzen-ai-max-plus-395.html) e [LPDDR5X a 8.000 MT/s](https://www.bee-link.com/products/beelink-gtr9-pro-amd-ryzen-ai-max-395) è 256 GB/s. Per superare quel limite con lo stesso modello occorre riusare i pesi su più posizioni, ad esempio verificando insieme più token proposti in anticipo.

### Confronto separato con la previsione di più token

Il [risultato pubblicato da sudoingX sulla Radeon 8060S](https://github.com/sudoingX/qwen4-35b-mtp/blob/master/strix-halo/README.md) riguarda un modello Q8_0, un ramo Vulkan modificato e una prova di codice. [Basalt](https://github.com/jesdga95/basalt/blob/main/docs/models/qwen4-35b-a3b.md) usa un percorso dedicato a Blackwell. Abbiamo verificato sul nostro hardware quanto aiuta variare il numero di token proposti in anticipo dalla testa MTP. I risultati seguenti riguardano **llama-server Vulkan** con il GGUF UD-Q4_K_M. Questa serie precede lo sviluppo di MTP nel motore HIP.

| Massimo di token anticipati | Aurore | Biblioteca | Elenco | Mediana dei tre | Python |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0 | 51,69 | 51,50 | 52,43 | 51,69 | 52,08 |
| 2 | 64,76 | 58,90 | 90,68 | **64,76** | 76,73 |
| 3 | 53,64 | 43,55 | 98,76 | 53,64 | 69,14 |
| 4 | 48,21 | 42,12 | 83,68 | 48,21 | 59,71 |

[Misure e conteggi dei token accettati](mtp.csv). I valori in token/s provengono da `timings.predicted_per_second` del server, con una sola richiesta in corso. Ogni configurazione è stata provata una volta, in ordine 3, 4, 2, 0. Le risposte libere possono variare. Per l'elenco, con tre proposte, il modello ha accettato 69 token su 78. Per il racconto ne ha accettati 35 su 174. Tutte le configurazioni hanno risolto 11 dei 12 casi italiani. Non abbiamo misurato un vantaggio generale nell'aumentare la lunghezza della proposta.

Per ripetere la prova servono il server della stessa revisione Vulkan indicata nella [guida C11](README.md) e un solo processo alla volta. Le opzioni comuni sono `-c 1024 -np 1 -ngl 99 -fa on -t 2 -tb 2 --no-warmup --lazy-mode on --fit off`. Si aggiungono `--spec-type draft-mtp --spec-draft-n-max N` oppure `--spec-type none`. Le richieste vanno a `/completion`, con temperatura 0, seed 42, `cache_prompt=false` e la stessa formattazione ChatML senza ragionamento del motore HIP. I primi cinque testi sono in [bench_hip.py](bench_hip.py). Il sesto, con un limite di 384 token, è «Scrivi in Python la funzione is_prime con docstring, spiegazione ed esempi di test in italiano.». Il limite CPU del processo di prova era del 115%. I tempi della tabella precedente sono calcolati dal nostro processo, con la cache di sistema attiva. Le due serie vanno lette separatamente.
