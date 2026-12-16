# Jarvis Desktop

Assistente sperimentale per Windows. Scrivi o detta un obiettivo in italiano, segui la proposta sullo schermo e decidi se autorizzare il prossimo passaggio. Puoi cambiare idea mentre Jarvis lavora.

<img src="docs/jarvis.png" alt="Avvio di Jarvis Desktop con selezione del modello locale e opzioni voce" width="360">

*Schermata dell’interfaccia durante un test isolato con un elenco di modelli simulato.*

## Prima prova

Scegli **Locale**, seleziona un modello in esecuzione sul PC e premi **Avvia sessione**. Puoi iniziare con la tastiera.

- «Fai un checkup del sistema» mostra un riepilogo di sola lettura.
- «Apri la Calcolatrice» permette di verificare il riconoscimento delle applicazioni.
- «Quali pulsanti ci sono nella Calcolatrice?» richiede la lettura della finestra. Controlla la proposta prima di approvarla.

**Interrompi attività** annulla il lavoro corrente e lascia la sessione aperta. **Stop** chiude anche microfono e schermo. **Esc** funziona quando la pagina di Jarvis ha il focus. Per fermare tutto da un’altra app usa la scorciatoia indicata nel pannello. Jarvis prova a registrare Ctrl + Alt con F9, F10 o F11 per la sola durata della sessione. Se le combinazioni sono occupate, torna alla scheda di Jarvis e premi Stop. Per uscire chiudi la scheda. Se la ricarichi avvia una nuova sessione da PowerShell.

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

Vosk riconosce le frasi mentre la sintesi vocale può ancora parlare. Una nuova frase può interrompere l’attività. Il riconoscimento e la sintesi sono componenti separati. La qualità dipende da rumore, voce e microfono.

### OpenAI

Imposta `JARVIS_OPENAI_API_KEY` o `OPENAI_API_KEY` nell’ambiente del processo, fuori dal repository. Scegli **OpenAI** e verifica i consensi a ogni avvio. Il progetto API deve avere accesso ai modelli scelti. Le chiamate possono generare costi.

- Il pianificatore usa [Responses](https://developers.openai.com/api/docs/guides/images-vision) con `store=false`. Puoi cambiare `gpt-4.1-mini` con `JARVIS_OPENAI_MODEL`. Il modello deve accettare il formato JSON richiesto e, se abilitate, le immagini.
- La voce opzionale usa [GPT-Live 1.1](https://developers.openai.com/api/docs/models/gpt-live-1.1) via WebRTC per un massimo di cinque minuti nella sessione. Le immagini seguono il canale del pianificatore e richiedono il consenso dedicato. Il riconoscimento di una pausa può separare una frase in due.
- L’integrazione vocale cloud è sperimentale. Le verifiche di protocollo con servizi simulati non dimostrano la riuscita di una conversazione reale.

## Come decide e cosa può vedere

Il modello sceglie un passo tra le app individuate e i controlli esposti da Windows UI Automation. Il ponte controlla di nuovo il bersaglio prima di agire. Dopo un gesto, Jarvis rilegge la finestra e cerca un riscontro. Il ciclo ha un limite di 12 passaggi. Se l’app disegna da sola i propri controlli, può mancare un bersaglio affidabile. In quel caso Jarvis può dare un’indicazione visiva o fermarsi. Non esegue script generati dal modello.

**Condividi schermo** acquisisce la superficie scelta dal selettore del browser. Per seguire più app scegli lo schermo intero. Il client campiona fino a quattro volte al secondo e conserva fino a tre fotogrammi in memoria. Nell’analisi visiva usa al massimo due immagini recenti per decisione. Un’immagine scaduta viene esclusa. La condivisione può rivelare dati privati anche nelle notifiche. Chiudi i contenuti riservati prima di iniziare.

Il perimetro dei comandi Windows è indipendente dalla superficie video. Il modello può ricevere la richiesta, nomi delle app, dati sulle finestre aperte e, dopo l’approvazione della lettura, testo e nomi dei controlli della finestra scelta. Il server locale accetta una sola connessione autenticata. Il codice non scrive registrazioni audio o video su disco. Le politiche dei servizi collegati e la cronologia del browser sono indipendenti.

Con **Porta davanti la finestra mentre parlo**, due riconoscimenti parziali coerenti possono anticipare il passaggio a una finestra già aperta e identificata in modo univoco. La finestra può cambiare prima che tu finisca di correggerti. Letture e gesti proposti richiedono conferme singole. Non affidare all’agente dati sensibili o operazioni irreversibili. Le protezioni e le verifiche automatiche possono sbagliare.

## Verifiche

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover
node --test test_voce_portatile.cjs
```

Node.js serve solo per i test JavaScript. Per verificare anche un comando reale in una finestra di laboratorio, esegui i due comandi seguenti. La prova usa un pianificatore simulato, limita le operazioni al processo appena creato e controlla che il pulsante cambi da Verde a Blu.

```powershell
.\build.ps1 -Laboratorio
.\.venv\Scripts\python.exe -B -c "import asyncio, test_agente_pc as t; asyncio.run(t.laboratorio())"
```

## Licenza

Per ora il progetto è pubblicato senza licenza. Le dipendenze e i modelli esterni hanno le rispettive condizioni di utilizzo.
