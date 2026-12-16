// Test del canale di controllo. Timer virtuali, nessuna rete o traccia audio.
const assert=require("node:assert/strict")
const src=require("node:fs").readFileSync(__dirname+"/app.js","utf8")
const pending=new Map(),calls=[]
let seq=0
const env={
 setTimeout(fn){pending.set(++seq,fn);return seq},
 clearTimeout(id){pending.delete(id)}
}
const next=()=>{const batch=[...pending.values()];pending.clear();batch.forEach(fn=>fn())}
const LiveTurn=require("node:vm").runInNewContext(src.slice(src.indexOf('class LiveTurn'),src.indexOf('async function live(id)'))+'\nLiveTurn',env)
const t=new LiveTurn({interrupt(){},partial(){},tooLong(){calls.push('stop')},ack(id){calls.push('ack '+id)},execute(s,id){calls.push(id+' '+s)}})
t.delta("Parliamo di musica");next();next()
assert.deepEqual(calls,[])
t.delta("Apri");t.delegate("a");t.delta(" esempio");t.delegate("a");next()
assert.deepEqual(calls,["ack a","a Apri esempio"])
t.delta("Mostra il pannello");next();t.delegate("b");next()
assert.equal(calls.at(-1),"b Mostra il pannello")
t.delegate("c");t.delta("annulla");t.reset();next()
assert.equal(calls.at(-1),"ack c")
t.delta("Frase di conversazione");next();t.delta("Porta davanti esempio");t.delegate("d");next()
assert.equal(calls.at(-1),"d Porta davanti esempio")
t.delta("a".repeat(431));next()
assert.equal(calls.at(-1),"stop")
t.delta("Azione sospesa");t.delegate("e");t.delegate("f");next()
assert.equal(calls.at(-1),"ack f")
console.log("GPT-Live: delega, correzioni, revoca, deduplicazione e scadenza OK")
