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
    constructor(sendPCM, onState = () => {}, onInterrupt = () => {}) {
      this.sendPCM = sendPCM;
      this.onState = onState;
      this.onInterrupt = onInterrupt;
      this.epoch = this.ticket = 0;
      this.ctx = this.source = this.node = this.stream = null;
      this.utterance = this.wait = this.starting = null;
      this.ready = false;
      this._reset();
      this._hide = () => this.stop();
    }

    get listening() { return this.ready; }
    get speaking() { return !!this.utterance; }

    _reset() {
      this.noise = 0.002;
      this.up = this.down = 0;
      this.talking = false;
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
      const threshold = Math.max(this.speaking ? 0.021 : 0.009, Math.min(0.06, this.noise * 3.2));
      if (!this.talking) {
        this.up = rms > threshold ? this.up + 1 : 0;
        if (rms < threshold && !this.speaking) this.noise = 0.975 * this.noise + 0.025 * rms;
        if (this.up >= (this.speaking ? 3 : 2)) {
          this.talking = true;
          this.down = 0;
          this.quiet();
          this.onInterrupt();
        }
      } else {
        this.down = rms < threshold * 0.68 ? this.down + 1 : 0;
        if (this.down >= 32) { this.talking = false; this.up = 0; }
      }
      if (epoch !== this.epoch || !this.ready) return;
      try {
        this.sendPCM(block);
      } catch {
        this.stop();
        this.onState("Collegamento interrotto. Microfono spento.");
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
        track.onended = () => { if (epoch === this.epoch) this.stop(); };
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
            node.onprocessorerror = () => { if (epoch === this.epoch) this.stop(); };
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
      if (this.wait) { this.wait(); this.wait = null; }
      if (this.utterance) {
        this.utterance.onend = this.utterance.onerror = null;
        this.utterance = null;
        synth.cancel();
      }
    }

    speak(text) {
      this.quiet();
      if (typeof text !== "string" || !text.trim() || this.talking) return false;
      const ticket = this.ticket;
      const play = voice => {
        if (ticket !== this.ticket || this.talking) return false;
        if (!voice) {
          this.onState("Installa una voce italiana offline in Windows per sentire Jarvis.");
          return false;
        }
        const u = new SpeechSynthesisUtterance(text.trim().slice(0, 1800));
        u.voice = voice;
        u.lang = voice.lang;
        u.onend = u.onerror = () => {
          if (this.utterance === u) {
            this.utterance = null;
            this.onState(this.ready ? "Microfono attivo." : "Voce terminata.");
          }
        };
        this.utterance = u;
        window.addEventListener("pagehide", this._hide);
        synth.speak(u);
        this.onState("Jarvis parla.");
        return true;
      };
      const voice = localVoice();
      if (voice || !synth || synth.getVoices().length) return play(voice);
      const load = () => { this.wait?.(); this.wait = null; play(localVoice()); };
      const timer = setTimeout(load, 1200);
      synth.addEventListener("voiceschanged", load);
      this.wait = () => { clearTimeout(timer); synth.removeEventListener("voiceschanged", load); };
      window.addEventListener("pagehide", this._hide);
      return true;
    }

    stop() {
      this.epoch++;
      this.ready = false;
      this.starting = null;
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
