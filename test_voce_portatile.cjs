// node --test test_voce_portatile.cjs. Solo modelli, voci e microfoni sintetici.
const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const code = require("node:fs").readFileSync(require("node:path").join(__dirname, "voce_portatile.js"), "utf8");

function make(options = {}) {
  const calls = {blocks: [], spoken: [], interruptions: 0, stops: 0, states: [], cancel: 0};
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
      speak: u => calls.spoken.push(u),
      cancel: () => { calls.cancel++; }
    }
  };
  const ctx = {window:win, document:{currentScript:{src:"http://localhost/voce_portatile.js"}},
    SpeechSynthesisUtterance: class {constructor(t){this.text=t;}},
    navigator:{mediaDevices:{getUserMedia: async o => {
      assert.equal(o.video,false);
      assert.equal(o.audio.echoCancellation.exact,true);
      if(options.wait)await new Promise(r=>calls.release=r);
      return stream;
    }}}};
  vm.runInNewContext(code,ctx);
  const v = new win.VoceJarvis(b => calls.blocks.push(b), s => calls.states.push(s), () => calls.interruptions++);
  const audio = (value, frames) => calls.node.onaudioprocess({inputBuffer:{
    getChannelData: () => new Float32Array(frames*(options.rate || 48000)/50).fill(value)
  }});
  return {v,calls,audio};
}

test("PCM16 locale e interruzione durante la sintesi",async()=>{
  const {v,calls,audio}=make();
  assert.ok(await v.start());
  v.speak("Salve");
  assert.equal(calls.spoken[0].voice.localService,true);
  audio(0.13,2);
  assert.equal(calls.interruptions,0);
  audio(0.13,5);
  assert.equal(calls.interruptions,1);
  assert.equal(calls.cancel,1);
  assert.equal(calls.blocks.length,7);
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
