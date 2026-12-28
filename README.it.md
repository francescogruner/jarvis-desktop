# Jarvis Desktop

**Controlla le applicazioni Windows con la voce o con la tastiera.** Scegli il modello, approvi le azioni e decidi quando condividere lo schermo.

**[Scarica per Windows x64](https://github.com/francescogruner/jarvis-desktop/releases/latest/download/Jarvis-Desktop-Setup-x64.exe)** · [Guarda il video in italiano](https://github.com/francescogruner/jarvis-desktop/releases/download/v0.1.1/Jarvis-Desktop-demo-IT.mp4) · [Versioni e impronte](https://github.com/francescogruner/jarvis-desktop/releases) · [English](README.md)

<a href="https://github.com/francescogruner/jarvis-desktop/releases/download/v0.1.1/Jarvis-Desktop-demo-IT.mp4"><img src="docs/browser-demo.gif" width="864" alt="Due finestre di Chrome si scambiano di posto. Jarvis cerca una copertina, la seleziona, scrive il titolo e apre l’anteprima."></a>

**Due finestre di Chrome, cinque azioni.** Registrazione a velocità reale su due pagine di prova locali. Uno script dispone le finestre e stabilisce la sequenza. Il componente Windows di Jarvis scrive la ricerca, preme Search, seleziona una copertina, inserisce il titolo e apre l’anteprima. Le due pagine condividono la copertina scelta. In questa prova il modello IA non prende decisioni.

In una [prova separata su due monitor](docs/two-monitors.png) con controlli WinForms, la finestra di partenza ha mantenuto il focus in tutti i 106 campionamenti. Jarvis ha bloccato entrambi i tentativi di sovrascrittura. Altre applicazioni possono cambiare il focus.

**Cercavi la versione del 2025?** [Jarvis Voice Assistant](https://github.com/francescogruner/Jarvis-Voice-Assistant) raccoglie le versioni Gemini e Ollama con Faster-Whisper e VibeVoice. Il progetto Desktop aggiunge il controllo delle applicazioni Windows e ha una propria cronologia.

## Installazione rapida

Apri il programma di installazione, premi **Installa** e avvia **Jarvis Desktop** dal menu Start. Si apre una scheda locale. Scegli **Controlla il PC** per una prima prova senza account, modelli o microfono. Il controllo legge le risorse e lo stato di Windows. Non modifica impostazioni.

Il pacchetto x64 per utente include Python, il ponte Windows e le dipendenze di base. Questo installer non ha firma Authenticode. Confronta la sua impronta con il file SHA256SUMS.txt nella stessa versione. Per la parte IA serve un modello sul PC o una chiave OpenAI con il tuo consenso. La voce italiana offline con Vosk e i moduli OCR richiedono [l’installazione da sorgente](#installazione). Le opzioni avanzate sono sotto **Mouse, tastiera e voce**. Per rimuovere il programma usa **App installate** in Windows.

Assistente sperimentale per Windows. Scrivi o detta un obiettivo in italiano, segui la proposta sullo schermo e decidi se autorizzare il prossimo passaggio. Puoi cambiare idea mentre Jarvis lavora.

<img src="docs/jarvis.png" alt="Avvio di Jarvis Desktop con selezione del modello locale e opzioni voce" width="360">

*Jarvis Desktop in Edge con Gemma 3 12B disponibile sul PC. Le opzioni mostrate sono state selezionate per la prova.*

## Motori di inferenza locali

Per Linux su Radeon 8060S è disponibile [Jarvis HIP per Qwen4](inference/AMD.md), con kernel AMD, cache del prefisso, client Python e API locale per le chat. Consulta le [misure in sessione singola](inference/AMD.md#misure-in-sessione-singola) prima di scegliere il motore.

### Motore C sperimentale per Windows

Il motore C può rispondere direttamente nell’app con un modello GGUF che usa ChatML semplice. Consulta [compilazione e prove su Windows e AMD](inference/README.md). Il binario, le librerie e i pesi vanno preparati separatamente.

Imposta i due percorsi assoluti nella stessa finestra di PowerShell in cui avvii Jarvis. Sostituisci i percorsi di esempio con quelli dei file locali di provenienza verificata.

```powershell
$env:JARVIS_ENGINE = 'C:\Jarvis\bin\engine.exe'
$env:JARVIS_GGUF = 'C:\Jarvis\modelli\istruzioni.gguf'
.\.venv\Scripts\python.exe jarvis.py
```

Scegli **Locale** e **Usa il motore C con GGUF**. L’opzione compare se entrambi i file sono disponibili. Il browser riceve solo lo stato della configurazione. Il modello si carica alla prima richiesta. Con **Testo digitato solo per conversare** puoi scrivere «Perché vediamo le aurore polari?» e seguire le frasi in arrivo anche senza microfono. In questa modalità le risposte restano nel dialogo. Per un obiettivo sul PC togli la spunta. La voce continua a distinguere conversazione e richieste sul PC.

- Il processo gestisce una richiesta per volta con una finestra di 512 token complessivi, inclusi fino a 96 token di risposta. I messaggi di conversazione vengono inviati in ordine su una sola riga. Sopra 1.100 byte di testo formattato Jarvis evita di avviare il calcolo. Per richieste più brevi il limite effettivo dipende dal tokenizer del modello.
- **Autorizzo il modello locale di supporto** è facoltativo e vale solo per la sessione. Se attivo, il modello locale selezionato riceve le immagini autorizzate e, in caso di errore o spazio insufficiente, la richiesta integra. I piani per il desktop spesso superano lo spazio disponibile. Senza supporto Jarvis segnala il limite e lascia disattivata la condivisione video. Nessuna richiesta passa a OpenAI.
- Ogni decisione strutturata richiede una risposta completa e JSON valido. Se il motore si interrompe durante una frase già mostrata, Jarvis segnala l’interruzione senza ricominciare con un altro modello. **Interrompi attività** annulla la risposta in corso. Se sta generando, Jarvis chiude il processo e lo riapre alla richiesta seguente. **Stop** chiude anche la sessione.
- Il motore genera testo. Il riconoscimento vocale e la riproduzione audio restano separati. Per le prove simulate esegui `python -B -m unittest test_motore_c` e `node test_motore_c.cjs`.

## Prima prova

Scegli **Locale**, seleziona un modello in esecuzione sul PC e premi **Avvia sessione**. Puoi iniziare con la tastiera.

- «Fai un checkup del sistema» mostra un riepilogo di sola lettura.
- «Apri la Calcolatrice» permette di verificare il riconoscimento delle applicazioni.
- «Quali pulsanti ci sono nella Calcolatrice?» richiede la lettura della finestra. Controlla la proposta prima di approvarla.

**Interrompi attività** annulla il lavoro corrente e lascia la sessione aperta. **Stop** chiude anche microfono e schermo. **Esc** funziona quando la pagina di Jarvis ha il focus. Per fermare tutto da un’altra app usa la scorciatoia indicata nel pannello. Jarvis prova a registrare Ctrl + Alt con F9, F10 o F11 per la sola durata della sessione. Se le combinazioni sono occupate, torna alla scheda di Jarvis e premi Stop. Per uscire chiudi la scheda. Se la ricarichi, chiudila e riapri Jarvis dal menu Start o dal terminale.

## Installazione

Servono Windows x64, .NET Framework 4.x con il compilatore C#, Python 3.12 x64 e un browser recente con WebRTC e AudioWorklet. La configurazione provata usa Windows 11 ed Edge. Usa un normale account utente. I comandi vanno eseguiti dalla cartella del progetto.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\build.ps1
.\.venv\Scripts\python.exe jarvis.py
```

La compilazione crea il ponte Windows e l’indicatore visivo. Jarvis apre una scheda locale su una porta temporanea. Al prossimo avvio basta l’ultimo comando. I modelli si installano separatamente.

### Modelli sul PC

Avvia un server locale che accetti le richieste Chat Completions e restituisca decisioni JSON. Per interpretare le immagini scegli un modello con visione. Alcuni modelli solo testo funzionano con i controlli accessibili se lasci spenta la condivisione dello schermo.

| Impostazione di ambiente | Valore o uso |
| --- | --- |
| `JARVIS_LOCAL_BASE_URL` | `http://127.0.0.1:11434/v1` per Ollama. Per LM Studio puoi usare `http://127.0.0.1:1234/v1` |
| `JARVIS_LOCAL_MODEL` | Nome esatto del modello. Se il server espone `/v1/models` puoi sceglierlo dal menu. In assenza di entrambi il nome predefinito è `qwen3-vl:4b` |
| `JARVIS_LOCAL_API_KEY` | Solo se il tuo server locale richiede una chiave |

Per esempio, se hai già `gemma3:12b` in Ollama, puoi selezionarlo dalla scheda oppure impostarlo prima di avviare Jarvis.

```powershell
$env:JARVIS_LOCAL_MODEL = "gemma3:12b"
.\.venv\Scripts\python.exe jarvis.py
```

Il connettore locale accetta solo il loopback. Verifica che il tuo server esegua davvero il modello in locale e che non inoltri le richieste ad altri servizi. Una ricerca nel browser contatta comunque il sito scelto. Jarvis non passa automaticamente da locale a OpenAI.

### Parlare in locale

1. Installa i pacchetti opzionali con `.\.venv\Scripts\python.exe -m pip install -r requirements-voice.txt`.
2. Scarica il [modello italiano piccolo di Vosk](https://alphacephei.com/vosk/models/vosk-model-small-it-0.22.zip). Estrailo in `modelli\vosk-model-small-it-0.22` oppure imposta `JARVIS_VOSK_MODEL` sulla cartella che contiene `am` e `conf`.
3. Scegli **Usa la voce italiana offline**, avvia la sessione e consenti il microfono. Per ascoltare le risposte serve una voce italiana locale disponibile nel browser. Prova con le cuffie per limitare il ritorno audio.

Il microfono continua ad ascoltare mentre senti la risposta. Vosk trascrive in italiano, il modello locale distingue una domanda da un incarico sul PC e la voce di Windows legge una frase alla volta. Prova a chiedere «Come si formano le nuvole?» e poi di’ «Fermati» durante la risposta. Jarvis cerca di distinguere una correzione da un breve «va bene». Se il microfono si scollega, la sessione si ferma.

#### Pause e interruzioni in italiano

Mentre Jarvis risponde, un secondo riconoscitore Vosk usa gli stessi pesi per riconoscere prima «fermati», «aspetta», «annulla», «basta», «stop» e «interrompi». Può fermare una risposta o un gesto. Solo il riconoscimento generale può proporre una nuova richiesta. Un rumore o un assenso possono ancora causare una pausa. Per disattivare il freno anticipato imposta `JARVIS_FRENO=0`.

Per rendere le pause adattive installa `numpy` e `onnxruntime` nello stesso ambiente Python. Salva il file CPU [smart-turn-v3.2-cpu.onnx](https://huggingface.co/pipecat-ai/smart-turn-v3/tree/main) in `modelli`. Jarvis verifica l'hash prima di caricarlo. [Smart Turn](https://github.com/pipecat-ai/smart-turn) valuta una pausa alla volta, usando fino a otto secondi di audio in memoria. Per alcune domande concluse basta una pausa di 380 ms. Le frasi sospese ricevono fino a un secondo e i comandi ordinari mantengono almeno 640 ms. Senza il modello o con `JARVIS_SMART_TURN=0` rimane il tempo fisso di 640 ms.

#### Rettifiche e finestra attiva

Prova con una finestra di lettura già aperta. Di’ «Apri il calendario, anzi no» per annullare, oppure «Apri il calendario, anzi mostrami la calcolatrice» per sostituire la richiesta prima della fine della frase. Servono due istruzioni riconoscibili. In caso di dettatura ambigua o correzione incompleta Jarvis può fermarsi. Un movimento già avvenuto può aver cambiato la vista.

Con «In questa finestra seleziona il secondo elemento» Jarvis identifica la finestra in primo piano e limita l’incarico a quella finestra. Se la finestra sparisce o cambia titolo si ferma. Per controllare una variazione su più passaggi confronta anche lo stato iniziale. I passaggi che richiedono approvazione mantengono le rispettive conferme.

Con voce italiana locale, monitor intero condiviso, movimenti anticipati, mouse e clic rapido attivi, «Scorri in basso» usa una sola volta la rotella. «Pagina giù» usa la tastiera solo su un controllo in sola lettura che ha già il focus. Per questi comandi brevi basta il riconoscimento locale. Se la destinazione è incerta, Jarvis si ferma.

#### Confronto facoltativo con Fish Audio ATD

[Fish ATD](https://huggingface.co/fishaudio/realtime1-mini-atd) stima quando prendere o cedere la parola. Per una conversazione completa servono anche un modello per la risposta e una voce. La [suite completa](https://github.com/fishaudio/fish-realtime/tree/main/realtime) ha requisiti molto più alti del solo rilevatore.

`confronto_atd.py` confronta il freno di Jarvis e Fish su 13 frasi italiane generate in memoria da Windows. Il test indica al modello che l'assistente sta parlando. Non apre il microfono, non riproduce audio e non esegue azioni. Misura il punto del flusso PCM in cui ciascun motore emette il primo segnale, escluso il tempo di calcolo. Ogni frase è preceduta da 640 ms di silenzio. Per Fish il contesto riparte da zero a ogni frase.

In una prova su RTX 4080 SUPER, «fermati» ha prodotto un'interruzione a 720 ms con Jarvis e un evento `turn_taken` a 975 ms con Fish. Con «sì, va bene» Jarvis ha proseguito, mentre Fish ha segnalato un nuovo turno. Con «basta» Fish ha rilevato la fine del turno senza segnalare prima `turn_taken`. La mediana di calcolo su GPU è stata 152 ms per blocco da 320 ms, escluso il primo blocco di ogni frase, con un picco di 9,25 GiB allocati da PyTorch. È una prova sintetica limitata a una voce, senza eco della stanza. Fish rimane un esperimento separato.

Per ripeterla usa Windows con una voce italiana installata, una GPU CUDA BF16 con almeno 13.000 MiB liberi e un ambiente Python 3.12 separato. Nell'ambiente della prova erano disponibili Vosk con il modello italiano, Torch 2.9.1 CUDA 12.8, Transformers 5.19.0, NumPy e safetensors 0.8.0. Verifica le [condizioni di Fish Audio](https://huggingface.co/fishaudio/realtime1-mini-atd/blob/3fd38d6f911f669452215168e4f97811acee70f7/LICENSE). La prova importa codice Python esterno, dopo averne controllato gli hash. Copia in una cartella vuota esterna al progetto soltanto i file indicati in `HASHES` dalla [revisione verificata](https://huggingface.co/fishaudio/realtime1-mini-atd/tree/3fd38d6f911f669452215168e4f97811acee70f7), circa 9,75 GB. Avvia il comando dalla cartella di Jarvis sostituendo il percorso.

~~~powershell
python -B confronto_atd.py --confronta "D:\Modelli\fish-atd"
~~~

#### Modello vocale full duplex facoltativo

Seleziona **Collega un modello vocale full duplex** e scegli il motore. Vosk continua a trascrivere la voce per il pianificatore. L’audio prodotto dal modello vocale non può approvare gesti o impartire comandi. Usa le cuffie per ridurre il ritorno acustico. Se inizi a parlare durante la risposta, il lettore abbassa temporaneamente il volume. Un assenso breve lascia proseguire la risposta. Quando il riconoscitore conferma un’interruzione, il lettore svuota la coda audio.

**Haru 4B · GPU del PC** avvia un processo locale quando attivi la voce. Puoi provare [Haru](https://github.com/higurashi-ai/Haru) con una GPU NVIDIA compatibile. L’italiano è sperimentale. Nelle prove il modello ha talvolta ripetuto o frainteso le domande. Per l’uso quotidiano in italiano consigliamo la voce standard.

Esempio per Windows con Python 3.12 e driver compatibile CUDA 12.8, dalla cartella del progetto. Il modello richiede circa 10,6 GB di download oltre alle librerie. Scegli un percorso breve su Windows.

~~~powershell
py -3.12 -m venv .haru
.\.haru\Scripts\python.exe -m pip install torch==2.9.1 --index-url https://download.pytorch.org/whl/cu128
.\.haru\Scripts\python.exe -m pip install haru-speech==0.2.1 transformers==5.27.1
.\.haru\Scripts\hf.exe download higurashi-ai/Haru-4B --revision 8d6e83bcd3701a76fc27a764965665da1df7da78 --local-dir modelli/Haru-4B
$env:JARVIS_HARU_PYTHON = (Resolve-Path .\.haru\Scripts\python.exe).Path
$env:JARVIS_HARU_MODEL = (Resolve-Path .\modelli\Haru-4B).Path
.\.venv\Scripts\python.exe jarvis.py
~~~

Verifica che ci sia memoria libera anche per il modello delle azioni. Haru da solo ha usato circa 10 GiB di memoria allocata da PyTorch sul PC di prova. Attendi **Haru 4B pronto** prima di parlare. Audio in ingresso e uscita viaggiano tra processi locali senza aprire un nuovo server. Il modello riceve blocchi da 133 ms e la sessione dura al massimo circa 15 minuti. Quando riprendi a parlare, il volume della risposta in corso si riduce prima del riconoscimento completo. Il riconoscimento di una correzione interrompe anche la coda audio precedente. Stop chiude anche il processo GPU. Puoi impostare __JARVIS_HARU_GUIDA__ sul percorso di una breve registrazione vocale che hai il diritto di usare. Nessun campione è incluso.

**Server vocale locale** richiede un servizio compatibile già attivo.

Il profilo __sophon__ si collega al [gateway Live di Sophon](https://github.com/adventists-ai/sophon-realtime/tree/main/live) sulla porta 8780. Per la lingua italiana imposta `SOPHON_LIVE_LANG=it` all'avvio del **server**. Il [gateway](https://github.com/adventists-ai/sophon-realtime/blob/main/live/sophon_live/realtime.py) può altrimenti scegliere l'inglese. Jarvis aspetta la conferma del formato PCM16 mono a 16 kHz in ingresso e 24 kHz in uscita prima di inviare audio. Alcuni server che espongono solo lo stesso percorso WebSocket possono risultare incompatibili. Il protocollo è stato verificato con un server simulato.

Per un servizio già attivo sulla stessa macchina esegui questi comandi nella finestra di PowerShell in cui avvierai Jarvis.

~~~powershell
$env:JARVIS_DUPLEX_PROFILE = "sophon"
$env:JARVIS_DUPLEX_URL = "ws://127.0.0.1:8780/v1/realtime"
.\.venv\Scripts\python.exe jarvis.py
~~~

Per il protocollo [VoiceChat](https://github.com/NVIDIA/NeMo-Speech.cpp/blob/main/docs/api.md#voicechat-websocket-v1realtime-and-realtime) imposta il profilo __voicechat__ e la porta del tuo server. Il client richiede WebSocket locale, PCM16 mono in ingresso a 16 kHz e in uscita a 24 kHz. I test di protocollo usano server simulati. I pesi, il runtime e il supporto per la tua lingua dipendono dal server scelto. Se il collegamento manca, disattiva la casella e riavvia la sessione con la voce italiana standard.

### OpenAI

Imposta `JARVIS_OPENAI_API_KEY` o `OPENAI_API_KEY` nell’ambiente del processo, fuori dal repository. Scegli **OpenAI** e verifica i consensi a ogni avvio. Il progetto API deve avere accesso ai modelli scelti. Le chiamate possono generare costi.

- Il pianificatore usa [Responses](https://developers.openai.com/api/docs/guides/images-vision) con `store=false`. Puoi cambiare `gpt-4.1-mini` con `JARVIS_OPENAI_MODEL`. Il modello deve accettare il formato JSON richiesto e, se abilitate, le immagini.
- La voce opzionale usa [GPT-Live 1.1](https://developers.openai.com/api/docs/models/gpt-live-1.1) via WebRTC per un massimo di cinque minuti nella sessione. Le immagini seguono il canale del pianificatore e richiedono il consenso dedicato. Il riconoscimento di una pausa può separare una frase in due.
- Con GPT-Live una frase diventa un obiettivo per l’agente solo quando arriva la delega al client. La sola trascrizione può aggiornare l’anteprima se hai attivato i movimenti anticipati. Stop e cambio di sessione scartano il lavoro sospeso.
- L’integrazione vocale cloud è sperimentale. Le verifiche di protocollo con servizi simulati non dimostrano la riuscita di una conversazione reale.

## Come decide e cosa può vedere

Il modello sceglie un passo tra le app individuate e i controlli esposti da Windows UI Automation. Il ponte controlla di nuovo il bersaglio prima di agire. Dopo un gesto, Jarvis rilegge la finestra e cerca un riscontro. Il ciclo ha un limite di 12 passaggi. Se l’app disegna da sola i propri controlli, può mancare un bersaglio affidabile. Per questi casi sono disponibili il clic visivo con conferma e il clic rapido per la navigazione descritta sotto. Non esegue script generati dal modello.

**Condividi schermo** acquisisce la superficie scelta dal selettore del browser. Per seguire più app scegli lo schermo intero. Il client campiona fino a quattro volte al secondo e conserva fino a tre fotogrammi in memoria. Nell’analisi visiva usa al massimo due immagini recenti per decisione. Un’immagine scaduta viene esclusa. La condivisione può rivelare dati privati anche nelle notifiche. Chiudi i contenuti riservati prima di iniziare.

Il perimetro dei comandi Windows è indipendente dalla superficie video. Il modello può ricevere la richiesta, nomi delle app, dati sulle finestre aperte e, dopo l’approvazione della lettura, testo e nomi dei controlli della finestra scelta. Il server locale accetta una sola connessione autenticata. Il codice non scrive registrazioni audio o video su disco. Le politiche dei servizi collegati e la cronologia del browser sono indipendenti.

### Mouse e tastiera sul desktop

Per impostazione predefinita Jarvis usa i controlli accessibili delle applicazioni. Attiva **Usa mouse e tastiera reali** per consentire anche gesti fisici. Dopo un aggiornamento riesegui `.\build.ps1` prima di avviare Jarvis.

Con **Puntatore indipendente di Jarvis** selezionato, l’indicatore animato può raggiungere il bersaglio mentre il cursore fisico resta al suo posto. Per pulsanti, selezioni e campi compatibili Jarvis usa Windows UI Automation. Per rotella e superfici disegnate usa il mouse fisico per un istante e prova a ripristinare la posizione solo se non hai ripreso il controllo. È un adattamento del [puntatore di Opensky](https://github.com/saadkamal/opensky/blob/f381708903082ff802ca7e0c8e83c18388d73153/app/pointer.js). Vedi i [crediti](THIRD_PARTY_NOTICES.md).

Deseleziona il puntatore indipendente per vedere il mouse di Windows muoversi e usare la tastiera fisica simulata con SendInput. La finestra può passare in primo piano in entrambe le modalità. Se cambia il bersaglio o intervieni durante il gesto, Jarvis si ferma. Un clic già inviato o parte del testo possono restare nell’app. Un’interruzione del processo durante il gesto può lasciare il cursore sul bersaglio. Jarvis evita di ripetere automaticamente il gesto con un altro metodo.

Con **Anticipa i movimenti mentre parlo**, dopo due riconoscimenti coerenti Jarvis può portare avanti una finestra già aperta. Con il mouse reale attivo può anche leggere localmente i nomi dei controlli della finestra in primo piano e raggiungere un pulsante univoco mentre finisci di parlare. Per esempio, «Porta davanti Word e poi premi Inserisci» può preparare entrambi i movimenti in sequenza se la finestra è aperta e il controllo è univoco. Per le frasi libere il modello locale può indicare il nome esatto già pronunciato. Il classificatore anticipato non riceve elenco delle finestre o immagini. La finestra o il puntatore possono cambiare prima della tua correzione. La digitazione, la lettura dei controlli e i clic fuori dalla navigazione rapida richiedono approvazione.

Con voce italiana locale, movimenti anticipati, mouse reale, clic rapido e condivisione di **Schermo intero**, prova «Scorri in basso e poi dimmi che titolo vedi». Dopo due trascrizioni parziali coerenti Jarvis può girare la rotellina una volta, solo se individua un'unica area scorrevole nella finestra attiva. Con «Scorri in basso con la tastiera e poi leggi il titolo», può premere PagGiù in un controllo di testo in sola lettura già attivo. Anche «in alto» è supportato. Se il movimento parte, l'agente riceve soltanto il resto della frase. In caso di esito incerto o correzione del movimento Jarvis si ferma. Un gesto già inviato può aver modificato il contenuto visibile.

Con un modello visivo locale compatibile puoi chiedere cosa è cambiato sul monitor. Jarvis usa al massimo due fotogrammi recenti, ignora una risposta tardiva dopo la chiusura del flusso e tiene la lettura fuori dalla memoria del dialogo. La voce italiana mantiene fino a quattro scambi e può ricordare la domanda interrotta quando chiedi «In breve». Per cambiare idea puoi dire «Aspetta, anzi mostra il calendario». «Fermati» interrompe il lavoro e cancella il contesto vocale.

Funziona tra applicazioni diverse, entro i limiti dei controlli identificabili. Finestre elevate, password, terminali e scorciatoie arbitrarie sono esclusi. Non affidare all’agente dati sensibili o operazioni irreversibili. Le protezioni e le verifiche automatiche possono sbagliare.

### Clic rapido con OCR di Windows

È facoltativo. Attiva **Usa mouse e tastiera reali** in modalità locale, seleziona **Clic rapido** e condividi **Schermo intero**. Lo stato passa a «Clic rapido attivo» dopo il primo fotogramma. Puoi disattivarlo anche durante la sessione. Senza il monitor, con il cloud, con una richiesta remota o senza OCR rimane la procedura con conferma.

Per usare l’OCR installa il riconoscimento del testo per la lingua di Windows e i moduli facoltativi nell’ambiente del progetto.

```powershell
.\.venv\Scripts\python.exe -m pip install winrt-Windows.Media.Ocr winrt-Windows.Graphics.Imaging winrt-Windows.Storage.Streams winrt-Windows.Foundation winrt-Windows.Foundation.Collections
```

Chiedi per esempio «Premi Pagina successiva», «Clicca su Zoom +» o «Premi Riproduci». Il nome deve corrispondere al testo del pulsante disegnato nella barra di un lettore compatibile in primo piano. Devono essere leggibili anche i comandi vicini e lo stato della pagina, la percentuale o i tempi di riproduzione. Icone prive di etichetta, browser, editor, finestre in movimento e comandi senza un riscontro chiaro restano esclusi.

Due letture OCR locali dello stesso bersaglio su immagini stabili sostituiscono le coordinate del modello. Il ponte ricontrolla il punto prima di un singolo clic e cerca il nuovo stato dopo il gesto. Intervieni con mouse, tastiera o Stop per fermarlo. Se manca un riscontro, controlla il risultato nell’app. Jarvis non ripete il clic.

### Clic su un oggetto disegnato

Con **Usa mouse e tastiera reali** e un modello visivo puoi chiedere un clic su un oggetto privo di controllo accessibile. Per esempio «Clicca sul rettangolo verde nel disegno». Il modello può scegliere il percorso visivo quando il bersaglio manca. La condivisione video continua è facoltativa. Con OpenAI serve anche il consenso per le immagini.

1. Approva l’analisi dell’immagine della finestra scelta. Il contenuto dell’intera area client va al modello selezionato. Chiudi prima i dati riservati.
2. Torna alla finestra con Alt+Tab. Se Jarvis identifica il punto, mostra nel pannello un’anteprima con il bersaglio cerchiato.
3. Verifica sia la posizione sia le conseguenze. Se approvi, torna alla finestra. Il ponte controlla l’identità, i pixel e la geometria prima e dopo lo spostamento del mouse. Esegue al massimo un clic e controlla localmente se la vista è cambiata.

Un oggetto disegnato può essere ambiguo. Non approvare azioni delicate. Animazioni, video, cambiamenti al passaggio del mouse, superfici protette e app che non supportano la cattura della finestra possono bloccare il gesto. Il controllo finale rileva un cambiamento visivo, senza garantire che il compito sia riuscito.

## Verifiche

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover
node --test test_voce_portatile.cjs
node test_live.cjs
node test_motore_c.cjs
```

Node.js serve solo per i test JavaScript. Per verificare anche un comando reale in una finestra di laboratorio, esegui i due comandi seguenti. La prova usa un pianificatore simulato, limita le operazioni al processo appena creato e controlla che il pulsante cambi da Verde a Blu.

```powershell
.\build.ps1 -Laboratorio
.\.venv\Scripts\python.exe -B -c "import asyncio, test_agente_pc as t; asyncio.run(t.laboratorio())"
```

Per collaudare i gesti fisici, salva prima il lavoro e lascia liberi mouse e tastiera. Questa prova esplicita apre una finestra temporanea in primo piano, limita i gesti al suo processo e verifica clic, digitazione, movimento senza clic e rotellina. Se sposti il mouse o Windows non concede il primo piano, il test può interrompersi.

~~~powershell
.\.venv\Scripts\python.exe -B test_input_windows.py --smoke
~~~

## Licenza

Il codice originale di Jarvis Desktop è disponibile con [licenza MIT](LICENSE). Vedi le [note su codice e dipendenze di terzi](THIRD_PARTY_NOTICES.md). I modelli esterni mantengono le proprie condizioni.
