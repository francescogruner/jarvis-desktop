// node --test test_voce_portatile.cjs. Solo modelli, voci e microfoni sintetici.
const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const code = require("node:fs").readFileSync(require("node:path").join(__dirname, "voce_portatile.js"), "utf8");

function make(options = {}) {
  const calls = {blocks: [], spoken: [], interruptions: 0, stops: 0, states: [], cancel: 0, pauses: 0, resumes: 0};
  const timers = new Map();
  let time = 0, id = 0, load;
  const tick = (ms = 0) => {
    time += ms;
    for (const [k, item] of [...timers]) {
      if (item.time > time || !timers.delete(k)) continue;
      item.fn();
    }
  };
  const track = {getSettings: () => ({echoCancellation: options.echo ?? true}), stop: () => calls.stops++};
  const stream = {getTracks: () => [track], getAudioTracks: () => [track]};
  const win = {
    addEventListener() {}, removeEventListener() {},
    AudioContext: class {
      sampleRate = options.rate || 48000;
      async resume() {}
      async close() {}
      createMediaStreamSource() { return { connect() {}, disconnect() {} }; }
      createScriptProcessor() { return calls.node = {connect() {}, disconnect() {}}; }
    },
    speechSynthesis: {
      getVoices: () => options.voices ?? [{lang:"it-IT",localService:false},{lang:"it-IT",localService:true}],
      addEventListener: (_, fn) => { load = fn; calls.loader = fn; },
      removeEventListener: (_, fn) => { if (fn === load) load = null; },
      speak: u => { calls.spoken.push(u); if(options.fail)throw new Error(); },
      pause: () => { calls.pauses++; },
      resume: () => { calls.resumes++; },
      cancel: () => { calls.cancel++; }
    }
  };
  const ctx = {window:win,
    Date: {now:()=>time},
    setTimeout: (fn, delay) => { timers.set(++id,{fn,time:time+delay}); return id; },
    clearTimeout: k => timers.delete(k),
     document:{currentScript:{src:"http://localhost/voce_portatile.js"}},
    SpeechSynthesisUtterance: class {constructor(t){this.text=t;}},
    navigator:{mediaDevices:{getUserMedia: async o => {
      assert.equal(o.video,false);
      assert.equal(o.audio.echoCancellation.exact,true);
      if(options.wait)await new Promise(r=>calls.release=r);
      return stream;
    }}}};
  vm.runInNewContext(code,ctx);
  const v = new win.VoceJarvis(b => calls.blocks.push(b), s => calls.states.push(s), () => calls.interruptions++, {semanticBargeIn:!!options.semantic, onLost:options.onLost});
  const audio = (value, frames) => calls.node.onaudioprocess({inputBuffer:{
    getChannelData: () => new Float32Array(frames*(options.rate || 48000)/50).fill(value)
  }});
  return {v,calls,audio,tick,win,track};
}

test("PCM16 locale e interruzione durante la sintesi",async()=>{
  const {v,calls,audio}=make();
  assert.ok(await v.start());
  v.speak("Salve");
  assert.equal(calls.spoken[0].voice.localService,true);
  audio(0.13,2);
  assert.equal(calls.interruptions,0);
  audio(0.13,13);
  assert.equal(calls.interruptions,1);
  assert.equal(calls.cancel,1);
  assert.equal(calls.blocks.length,15);
  assert.equal(calls.blocks[0].byteLength,640);
  assert.equal(new DataView(calls.blocks[0]).getInt16(0,true),4260);
  audio(0,32);
  audio(0.3,2);
  assert.equal(calls.interruptions,2);
  const old=calls.node.onaudioprocess;
  v.stop();
  assert.equal(calls.stops,1);
  assert.equal(v.listening,false);
  const n=calls.blocks.length;
  old({inputBuffer:{getChannelData:()=>new Float32Array(960)}});
  assert.equal(calls.blocks.length,n);
});

test("44,1 kHz e nessuna voce remota",async()=>{
  const {v,calls,audio}=make({rate:44100,voices:[{lang:"it-IT",localService:false}]});
  assert.ok(await v.start());
  assert.equal(v.speak("ciao"),false);
  assert.equal(calls.spoken.length,0);
  audio(0,50);
  assert.equal(calls.blocks.length,50);
  v.stop();
});

test("Stop prima del permesso e cancellazione eco mancante",async()=>{
  const {v,calls}=make({wait:true});
  const p=v.start();
  v.stop();
  calls.release();
  assert.equal(await p,false);
  assert.equal(calls.stops,1);
  const e=make({echo:false});
  assert.equal(await e.v.start(),false);
  assert.equal(e.calls.stops,1);
});

test("Worklet conserva la fase tra 375 blocchi da 128 campioni",()=>{
  let Driver;
  const blocks=[];
  vm.runInNewContext(code,{sampleRate:48000,AudioWorkletProcessor:class{port={postMessage:b=>blocks.push(b)};},
    registerProcessor:(name,cls)=>{assert.equal(name,"jarvis-voce-pcm");Driver=cls;}});
  const w=new Driver();
  for(let i=0;i<375;i++)assert.equal(w.process([[new Float32Array(128)]]),true);
  assert.equal(blocks.length,50);
  assert.equal(blocks[0].byteLength,640);
});

test("FIFO, nessun buco nello stato speaking e revoca delle frasi successive",async()=>{
  const {v,calls,tick,audio}=make();
  await v.start();
  assert.equal(v.enqueue("Uno."),true);
  assert.equal(v.enqueue("Due."),true);
  assert.equal(v.enqueue("Tre."),true);
  assert.equal(calls.spoken.length,1);
  audio(0,8);
  assert.equal(calls.blocks.length,8);
  calls.spoken[0].onend();
  assert.equal(v.speaking,true);
  tick();
  assert.equal(calls.spoken[1].text,"Due.");
  const late=calls.spoken[1].onend;
  v.quiet();
  late();
  tick(5000);
  assert.equal(v.speaking,false);
  assert.equal(v.listening,true);
  assert.equal(calls.cancel,1);
  assert.equal(calls.spoken.length,2);
  v.stop();
});

test("Windows: una vecchia cancellazione non tronca la risposta successiva",()=>{
  const {v,calls,tick,win}=make();
  v.speak("Vecchia.");
  const stale=calls.spoken[0].onerror;
  win.speechSynthesis.pending=true;
  assert.equal(v.speak("Nuova."),true);
  assert.equal(v.speaking,false);
  assert.equal(v.enqueue("Ancora."),true);
  tick(60);
  assert.equal(calls.spoken.length,1);
  win.speechSynthesis.pending=false;
  tick(25);
  assert.equal(calls.spoken[1].text,"Nuova.");
  stale();
  assert.equal(v.speaking,true);
  calls.spoken[1].onend();
  tick();
  assert.equal(calls.spoken[2].text,"Ancora.");
  calls.spoken[2].onend();
  assert.equal(v.speaking,false);
  assert.equal(calls.cancel,1);
});

test("Revoca tra due frammenti e durante la ricerca di una voce locale",()=>{
  const options={voices:[]};
  const {v,calls,tick}=make(options);
  v.enqueue("Prima.");
  const late=calls.loader;
  v.quiet();
  v.enqueue("Dopo.");
  v.enqueue("Infine.");
  options.voices=[{localService:true,lang:"it-IT"}];
  late();
  assert.equal(calls.spoken.length,0);
  calls.loader();
  assert.equal(calls.spoken[0].text,"Dopo.");
  calls.spoken[0].onend();
  v.quiet();
  tick(3000);
  assert.equal(calls.spoken.length,1);
  assert.equal(v.speaking,false);
});

test("Assenso e rumore durante il TTS arrivano al decoder senza taglio locale",async()=>{
  const {v,calls,audio}=make({semantic:true});
  await v.start();
  v.enqueue("Sto parlando.");
  audio(.16,12);
  audio(0,23);
  assert.equal(v.speaking,true);
  audio(.21,25);
  v.quiet(); // reset dal server
  audio(.21,20);
  assert.equal(calls.blocks.length,80);
  assert.equal(calls.interruptions,0);
  assert.equal(calls.cancel,1);
  audio(0,32);
  audio(.18,2);
  assert.equal(calls.interruptions,1);
  v.stop();
});

test("Sorgente esterna e TTS locale condividono la protezione eco",async()=>{
  const {v,calls,audio}=make({semantic:true});
  await v.start();
  v.setExternalSpeaking(true);
  assert.equal(v.speaking,true);
  audio(.13,20);
  v.quiet();
  assert.equal(v.speaking,true);
  v.setExternalSpeaking(false);
  assert.equal(v.speaking,false);
  assert.equal(calls.interruptions,0);
  v.setExternalSpeaking(true);
  v.stop();
  assert.equal(v.speaking,false);
});

test("Errore di sintesi, stop prima della ripartenza e frammenti lunghi",()=>{
  const bad=make({fail:true});
  assert.equal(bad.v.enqueue("Una prova."),false);
  assert.equal(bad.v.speaking,false);
  const {v,calls,tick}=make();
  const long="ciao ".repeat(500).trim();
  assert.equal(v.enqueue(long),true);
  calls.spoken[0].onend();
  tick();
  assert.equal(calls.spoken.map(u=>u.text).join(" "),long);
  assert.equal(v.speak("Cancellami."),true);
  v.stop();
  tick(5000);
  assert.equal(calls.spoken.length,2);
});

test("Risposta immediata dopo Smart Turn e finale arrivato durante una nuova frase",async()=>{
  const {v,calls,audio,tick}=make({semantic:true});
  await v.start();
  audio(.15,24);
  audio(0,19);
  v.endTurn();
  assert.equal(v.enqueue("Quattro."),true);
  tick(100);
  assert.equal(calls.spoken[0].text,"Quattro.");
  v.quiet();
  audio(0,40);
  audio(.15,22);
  audio(0,17);
  audio(.15,4);
  v.endTurn();
  assert.equal(v.enqueue("Risposta superata."),false);
  v.stop();
});

test("Pausa reversibile prima del primo parziale e ripresa sugli assensi",async()=>{
  const {v,calls,audio,tick}=make({semantic:true});
  await v.start();
  v.enqueue("La risposta prosegue.");
  v.enqueue("Ancora una frase.");
  audio(.15,6);
  audio(0,20);
  assert.equal(calls.pauses,0);
  audio(.15,7);
  assert.equal(calls.pauses,1);
  assert.equal(calls.cancel,0);
  assert.equal(v.speaking,true);
  audio(0,18);
  assert.equal(calls.resumes,1);
  calls.spoken[0].onend();
  tick();
  assert.equal(calls.spoken[1].text,"Ancora una frase.");
  audio(.15,20);
  v.quiet();
  assert.equal(calls.resumes,2);
  assert.equal(calls.cancel,1);
  tick(2000);
  assert.equal(calls.resumes,2);
  assert.equal(v.speaking,false);
  v.stop();
});

test("Stop rilascia il microfono anche se il browser rifiuta cancel",async()=>{
  const {v,calls,win}=make();
  await v.start();
  v.enqueue("Prova.");
  v.enqueue("Altra frase.");
  win.speechSynthesis.cancel=()=>{throw new Error("WebView chiusa");};
  v.stop();
  assert.equal(calls.stops,1);
  assert.equal(v.listening,false);
  assert.equal(v.speaking,false);
});

test("Un microfono rimosso ferma la sessione una volta sola",async()=>{
  let lost=0;
  const {v,track}=make({onLost:()=>lost++});
  assert.ok(await v.start());
  const end=track.onended;
  end();
  end();
  assert.equal(lost,1);
  assert.equal(v.listening,false);
  assert.ok(await v.start());
  end();
  assert.equal(v.listening,true);
  v.stop();
  assert.equal(lost,1);
});

test("Durante il parlato abbassa e ripristina la voce senza perdere il blocco in coda", async () => {
  const script = require("node:fs").readFileSync(require("node:path").join(__dirname, "uscita_locale.js"), "utf8");
  const levels=[], states=[];
  let stopped=0;
  const sandbox={atob, AudioContext:class {
    currentTime=1;
    state="running";
    resume(){}
    createGain(){return {connect(){},gain:{cancelScheduledValues(){},setTargetAtTime(n){levels.push(n)}}}}
    createBuffer(){return {duration:.02,getChannelData(){return new Float32Array(2)}}}
    createBufferSource(){return {connect(){},start(){},stop(){stopped++},disconnect(){}}}
    async close(){}
  }};
  const Player=vm.runInNewContext(script+"\nUscitaJarvis",sandbox);
  const player=new Player(on=>states.push(on));
  await player.open();
  player.add("AQABAA==");
  player.attenua(true);
  player.attenua(true);
  player.attenua(false);
  assert.deepEqual(levels,[.17,1]);
  assert.equal(stopped,0);
  assert.equal(player.nodes.size,1);
  player.attenua(true);
  player.clear();
  assert.equal(levels.at(-1),1);
  assert.equal(stopped,1);
  assert.deepEqual(states,[true,false]);
  player.close();
});
