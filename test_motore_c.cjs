"use strict";
const vm=require("node:vm"),fs=require("node:fs"),assert=require("node:assert/strict")
const page=fs.readFileSync("index.html","utf8")
const script=fs.readFileSync("app.js","utf8")
const nodes={}
for(const [,id] of page.matchAll(/id="([^"]+)"/g)){
  assert(!nodes[id],"ID duplicato "+id)
  nodes[id]={value:"",checked:false,hidden:false,textContent:"",disabled:false,append(){},focus(){},replaceChildren(){},removeAttribute(){}}
}
let mode="locale",ws
const calls=[]
const context={
  history:{replaceState(){}},location:{hash:"#unittest",host:"localhost"},
  document:{querySelector(){return {value:mode}},getElementById(id){assert(nodes[id],"ID mancante "+id);return nodes[id]}},
  WebSocket:class{constructor(){ws=this;this.readyState=1}send(msg){calls.push(JSON.parse(msg))}},
  Option:class{},window:{addEventListener(){}},clearTimeout(){},clearInterval(){},
}
vm.runInNewContext(script,context)
const event=(k,extra={})=>ws.onmessage({data:JSON.stringify({k,...extra})})
const submit=()=>{nodes.goal.value="Che cosa è una cometa?";nodes.ask.onsubmit({preventDefault(){}});return calls.at(-1)}
for(const [state,hidden] of [["invalido",true],["assente",true],["pronto",false]]){
  event("models",{names:[],motoreC:state})
  assert.equal(nodes.motoreCRow.hidden,hidden)
}
nodes.motoreC.checked=true
nodes.motoreC.onchange()
assert(nodes.modelRow.hidden)
nodes.start.onclick()
assert.equal(calls.at(-1).mode,"locale")
assert.equal(calls.at(-1).motoreC,true)
assert.equal(calls.at(-1).supporto,false)
assert(nodes.screen.disabled)
assert(nodes.soloC.checked)
event("ready",{msg:"C"})
assert.equal(submit().k,"dialogoC")
nodes.soloC.checked=false
nodes.soloC.onchange()
assert.equal(submit().k,"goal")
nodes.stop.onclick()
assert(!nodes.supportoC.checked)
nodes.motoreC.checked=true
nodes.motoreC.onchange()
nodes.supportoC.checked=true
nodes.supportoC.onchange()
assert(!nodes.modelRow.hidden)
nodes.start.onclick()
assert.equal(calls.at(-1).supporto,true)
assert(!nodes.screen.disabled)
nodes.stop.onclick()
mode="openai"
nodes.choices.onchange()
assert(nodes.motoreCRow.hidden&&nodes.supportoCRow.hidden)
nodes.consent.checked=true
nodes.start.onclick()
assert.equal(calls.at(-1).mode,"openai")
assert.equal(calls.at(-1).motoreC,false)
assert.equal(calls.at(-1).supporto,false)
assert.equal(nodes.dialogoCMode.hidden,true)
assert(!JSON.stringify(calls).includes("JARVIS_"))
console.log("Interfaccia simulata OK. Scelta locale, chat, obiettivi, arresto, consenso e cloud separati.")
