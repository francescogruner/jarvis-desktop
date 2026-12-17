/* Script classico: <script src="/voce_portatile.js"></script>. Lo stesso URL
 * è il modulo AudioWorklet. Il chiamante collega sendPCM al solo WebSocket
 * locale autenticato e chiama stop() se il socket si chiude o cambia sessione.
 * Non usare Web Speech Recognition: l'ingresso è soltanto PCM locale per Vosk.
 */
(() => {
  "use strict";

  // Decimazione con media pesata e fase continua anche a 44,1 kHz.
  class PCM {
    constructor(rate, emit) {
      this.step = rate / 16000;
      this.left = this.step;
      this.sum = 0;
      this.out = new DataView(new ArrayBuffer(640));
      this.index = 0;
      this.emit = emit;
    }
    push(input) {
      for (let i = 0; i < input.length; i++) {
        let span = 1;
        while (span > 1e-8) {
          const weight = Math.min(span, this.left);
          this.sum += input[i] * weight;
          span -= weight;
          this.left -= weight;
          if (this.left > 1e-8) continue;
          const x = Math.round(this.sum / this.step * 32768);
          this.out.setInt16(this.index, Math.max(-32768, Math.min(32767, x)), true);
          this.left = this.step;
          this.sum = 0;
          this.index += 2;
          if (this.index === 640) {
            const block = this.out.buffer;
            this.index = 0;
            this.out = new DataView(new ArrayBuffer(640));
            this.emit(block);
          }
        }
      }
    }
  }

  if (typeof AudioWorkletProcessor !== "undefined" && typeof registerProcessor === "function") {
    class JarvisPCM extends AudioWorkletProcessor {
      constructor() {
        super();
        this.pcm = new PCM(sampleRate, block => this.port.postMessage(block, [block]));
      }
      process(inputs) {
        if (inputs[0]?.[0]) this.pcm.push(inputs[0][0]);
        return true; // l'uscita resta silenziosa
      }
    }
    registerProcessor("jarvis-voce-pcm", JarvisPCM);
    return;
  }

  const moduleUrl = document.currentScript?.src || new URL("/voce_portatile.js", location.href).href;
  const synth = window.speechSynthesis;
  const localVoice = () => synth?.getVoices().find(v => v.localService === true && /^it(-|$)/i.test(v.lang));
  localVoice(); // su alcuni browser inizializza la lista asincrona

  class VoceJarvis {
    constructor(sendPCM, onState = () => {}, onInterrupt = () => {}, {semanticBargeIn = false, onLost = () => {}} = {}) {
      this.sendPCM = sendPCM;
      this.onState = onState;
      this.onInterrupt = onInterrupt;
      this.onLost = onLost;
      this.semanticBargeIn = semanticBargeIn;
      this.queue = [];
      this.external = this.between = false;
      this.resumeAt = 0;
      this.hold = null;
      this.epoch = this.ticket = 0;
      this.ctx = this.source = this.node = this.stream = null;
      this.utterance = this.wait = this.starting = null;
      this.ready = false;
      this._reset();
      this._hide = () => this.stop();
    }

    _lost(epoch) {
      if (epoch !== this.epoch) return;
      this.stop();
      const reason = "Microfono scollegato o flusso interrotto. Sessione fermata.";
      this.onState(reason);
      this.onLost(reason);
    }

    get listening() { return this.ready; }
    get speaking() { return this.external || !!this.utterance || this.between; }

    // Il proprietario del player esterno conserva il controllo del suo audio.
    setExternalSpeaking(on) {
      if (this.external && !on) this.tail = 10;
      this.external = !!on;
    }

    _reset() {
      this.noise = 0.002;
      this.up = this.down = this.tail = this.voiced = 0;
      this.talking = this.delegated = false;
    }

    // Suono sostenuto durante la risposta: sospensione reversibile prima del
    // primo parziale. Un assenso non revoca la coda. La guardia speaking resta
    // attiva finché il decoder non ha deciso o il player riprende.
    _pauseLocal() {
      if (!this.utterance || this.external || this.hold !== null || synth.paused ||
          !synth.pause || !synth.resume) return;
      try { synth.pause(); } catch { return; }
      const timer = setTimeout(() => {
        if (this.hold === timer) this._resumeLocal();
      }, 1100);
      this.hold = timer;
    }

    _resumeLocal() {
      if (this.hold === null) return;
      clearTimeout(this.hold);
      this.hold = null;
      try { synth.resume(); } catch {} // l'uscita può essere stata scollegata
    }

    _frame(block, epoch) {
      if (epoch !== this.epoch || !this.ready) return;
      const view = new DataView(block);
      let energy = 0;
      for (let i = 0; i < view.byteLength; i += 2) {
        const sample = view.getInt16(i, true) / 32768;
        energy += sample * sample;
      }
      const rms = Math.sqrt(energy / (view.byteLength / 2));
      const guarded = this.speaking || this.tail > 0;
      if (this.tail) this.tail--;
      const threshold = Math.max(guarded ? 0.016 : 0.009, Math.min(0.06, this.noise * 3.2));
      // Spedire anche le prime sillabe e tutto l'audio durante il TTS.
      // Il server riceve lo stato del player PRIMA dell'eventuale cancellazione.
      try {
        this.sendPCM(block);
      } catch {
        this._lost(epoch);
        return;
      }
      if (epoch !== this.epoch || !this.ready) return;
      if (this.talking || this.delegated) {
        this.down = rms < threshold * 0.68 ? this.down + 1 : 0;
        if (this.delegated && rms > threshold && ++this.voiced === 7) this._pauseLocal();
        if (this.down >= (this.delegated ? 18 : 32)) {
          this._resumeLocal();
          this.talking = this.delegated = false;
          this.up = 0;
        }
        return;
      }
      if (!guarded && rms < threshold) this.noise = 0.975 * this.noise + 0.025 * rms;
      if (guarded && this.semanticBargeIn) {
        // Il Vosk locale distingue «sì» da «sì, però aspetta». Mai azzerare
        // il suo contesto con un secondo interrupt quando il TTS si ferma.
        this.up = 0;
        if (rms > threshold) { this.delegated = true; this.down = 0; this.voiced = 1; }
        return;
      }
      this.up = rms > threshold ? this.up + 1 : 0;
      if (this.up >= (guarded ? 15 : 2)) {
        this.talking = true;
        this.down = 0;
        this.quiet();
        this.onInterrupt();
      }
    }

    start() {
      if (this.ready) return Promise.resolve(true);
      if (this.starting) return this.starting;
      const epoch = ++this.epoch;
      window.addEventListener("pagehide", this._hide);
      const job = this._open(epoch);
      this.starting = job;
      job.finally(() => { if (this.starting === job) this.starting = null; });
      return job;
    }

    async _open(epoch) {
      let error = "Consenti il microfono a Jarvis e controlla l’ingresso audio di Windows.";
      try {
        if (!navigator.mediaDevices?.getUserMedia || !window.AudioContext) throw Error();
        const ctx = this.ctx = new window.AudioContext({latencyHint: "interactive"});
        const resumed = ctx.resume().then(() => true, () => false);
        const stream = await navigator.mediaDevices.getUserMedia({
          audio: {channelCount: 1, echoCancellation: {exact: true}, noiseSuppression: true, autoGainControl: true},
          video: false
        });
        if (epoch !== this.epoch) {
          stream.getTracks().forEach(t => t.stop());
          return false;
        }
        this.stream = stream;
        const track = stream.getAudioTracks()[0];
        if (!track || track.getSettings().echoCancellation !== true) {
          error = "Cancellazione dell’eco non disponibile. Prova un altro microfono.";
          throw Error();
        }
        track.onended = () => this._lost(epoch);
        error = "Non riesco ad avviare l’audio locale. Controlla la WebView.";
        if (!await resumed) throw Error();
        if (epoch !== this.epoch) return false;
        const source = this.source = ctx.createMediaStreamSource(stream);
        let node;
        if (ctx.audioWorklet && window.AudioWorkletNode) {
          try {
            await ctx.audioWorklet.addModule(moduleUrl);
            if (epoch !== this.epoch) return false;
            node = new window.AudioWorkletNode(ctx, "jarvis-voce-pcm", {channelCount: 1, channelCountMode: "explicit"});
            node.port.onmessage = e => this._frame(e.data, epoch);
            node.onprocessorerror = () => this._lost(epoch);
          } catch {
            if (epoch !== this.epoch) return false;
          }
        }
        if (!node) {
          // Compatibilità con WebView che non caricano moduli worklet.
          node = ctx.createScriptProcessor(1024, 1, 1);
          const pcm = new PCM(ctx.sampleRate, b => this._frame(b, epoch));
          node.onaudioprocess = e => pcm.push(e.inputBuffer.getChannelData(0));
        }
        this.node = node;
        source.connect(node);
        node.connect(ctx.destination);
        this.ready = true;
        this.onState("Microfono attivo. Ascolto locale.");
        return true;
      } catch (e) {
        if (epoch === this.epoch) {
          this.stop();
          this.onState(e?.name === "NotFoundError" ? "Nessun microfono rilevato." : error);
        }
        return false;
      }
    }

    quiet() {
      this.ticket++;
      const pending = this.between;
      this.queue.length = 0;
      this.between = false;
      if (this.wait) { this.wait(); this.wait = null; }
      const u = this.utterance;
      if (!u) {
        this._resumeLocal();
        if (pending && this.ready && !this.external) this.onState("Microfono attivo.");
        return;
      }
      this.utterance = null;
      u.onend = u.onerror = null;
      this.tail = 10;
      // WebView2 su Windows può consegnare la cancellazione al sintetizzatore
      // dopo il ritorno di cancel(). Non inviargli la nuova frase nello stesso giro.
      this.resumeAt = Date.now() + 60;
      try {
        synth.cancel();
      } catch {
        // Anche una WebView in chiusura deve rilasciare microfono e worklet.
        if (this.ready) this.onState("Non riesco a interrompere la voce di Windows.");
        return;
      } finally {
        this._resumeLocal();
      }
      if (this.ready && !this.external) this.onState("Microfono attivo.");
    }

    // Smart Turn può chiudere una domanda prima della soglia acustica.
    // Un finale in ritardo non deve mai coprire la voce del turno successivo.
    endTurn() {
      if (!this.semanticBargeIn || !this.ready || this.down < 8) return;
      this.talking = this.delegated = false;
      this.up = this.voiced = 0;
      this._resumeLocal();
    }

    speak(text) {
      this.quiet();
      return this.enqueue(text);
    }

    // Il chiamante delimita i frammenti pronunciabili. Manteniamo una sola
    // utterance nativa per volta, così quiet() può revocare anche il resto.
    enqueue(text) {
      if (typeof text !== "string" || !text.trim() || this.talking) return false;
      let rest = text.trim();
      if (rest.length > 16000 || this.queue.length > 125 ||
          this.queue.reduce((n, frag) => n + frag.length, 0) + rest.length > 16000) return false;
      while (rest.length > 1800) {
        const split = rest.lastIndexOf(" ", 1800);
        const end = split > 900 ? split : 1800;
        this.queue.push(rest.slice(0, end));
        rest = rest.slice(end).trimStart();
      }
      if (rest) this.queue.push(rest);
      window.addEventListener("pagehide", this._hide);
      return this._play(this.ticket);
    }

    _delay(ticket, delay) {
      const timer = setTimeout(() => {
        if (ticket !== this.ticket || this.wait !== cancel) return;
        this.wait = null;
        this._play(ticket);
      }, delay);
      const cancel = () => clearTimeout(timer);
      this.wait = cancel;
      return true;
    }

    _play(ticket, loaded = false) {
      if (ticket !== this.ticket) return false;
      if (this.utterance || this.wait || !this.queue.length) return true;
      if (this.resumeAt) {
        const left = this.resumeAt - Date.now();
        if (left > 0) return this._delay(ticket, left);
        if (left > -500 && (synth?.speaking || synth?.pending)) return this._delay(ticket, 25);
        this.resumeAt = 0;
      }
      const voice = localVoice();
      if (!voice && !loaded && synth && !synth.getVoices().length) {
        const load = () => {
          if (ticket !== this.ticket || this.wait !== cancel) return;
          cancel();
          this.wait = null;
          this._play(ticket, true);
        };
        const timer = setTimeout(load, 1200);
        const cancel = () => { clearTimeout(timer); synth.removeEventListener("voiceschanged", load); };
        this.wait = cancel;
        synth.addEventListener("voiceschanged", load);
        return true;
      }
      if (!voice) {
        this.queue.length = 0;
        this.between = false;
        this.onState("Installa una voce italiana offline in Windows per sentire Jarvis.");
        return false;
      }
      const u = new SpeechSynthesisUtterance(this.queue.shift());
      u.voice = voice;
      u.lang = voice.lang;
      const finish = failed => {
        if (ticket !== this.ticket || this.utterance !== u) return;
        this.utterance = null;
        u.onend = u.onerror = null;
        this.tail = 10;
        this._resumeLocal();
        this.between = !failed && this.queue.length > 0;
        if (this.between) {
          this._delay(ticket, 0);
          return;
        }
        if (failed) {
          this.queue.length = 0;
          this.onState("Sintesi locale interrotta. Controlla la voce di Windows.");
        } else if (!this.external) {
          this.onState(this.ready ? "Microfono attivo." : "Voce terminata.");
        }
      };
      u.onend = () => finish(false);
      u.onerror = () => finish(true);
      this.utterance = u;
      this.between = false;
      try {
        synth.speak(u);
      } catch {
        finish(true);
        return false;
      }
      if (this.utterance === u) this.onState("Jarvis parla.");
      return true;
    }

    stop() {
      this.epoch++;
      this.ready = false;
      this.starting = null;
      this.external = false;
      this.quiet();
      window.removeEventListener("pagehide", this._hide);
      this.stream?.getTracks().forEach(t => { t.onended = null; t.stop(); });
      if (this.node?.port) {
        this.node.port.onmessage = null;
        this.node.port.close();
      } else if (this.node) this.node.onaudioprocess = null;
      this.source?.disconnect();
      this.node?.disconnect();
      this.ctx?.close().catch(() => {});
      this.node = this.source = this.ctx = this.stream = null;
      this._reset();
      this.onState("Microfono e voce spenti.");
    }
  }

  window.VoceJarvis = VoceJarvis;
})();
