"use strict";
const $=id=>document.getElementById(id)
const credential=location.hash.slice(1)
history.replaceState(null,"","/")
const socket=new WebSocket("ws://"+location.host+"/session")
let epoch=0,active=false,approval=null,voice=null,prevSpeaking=false
let out=null,spoken="",pc=null,audio=null,channel=null,mic=null,liveTurn=null,delegation=null,expires=0
let video=null,shareEpoch=0,interval=0,pending=false,prior=null,count=0
let statoC="assente"
const usaC=()=>!cloud()&&statoC==="pronto"&&$("motoreC").checked
const conSupporto=()=>usaC()&&$("supportoC").checked
const cloud=()=>document.querySelector("input[name=backend]:checked").value==="openai"
const tx=(k,fields={})=>{if(socket.readyState===1)socket.send(JSON.stringify({k,...fields}))}
const status=(text,heading="Stato")=>{$("heading").textContent=heading;$("status").textContent=text}
function hideApproval(){
  $('puntoVisivo').hidden=true;$('puntoVisivo').removeAttribute("src")
  approval=null;$("decision").hidden=true;$("action").textContent=""
}
$("duplex").onchange=()=>{$("nativeRow").hidden=$("duplexNote").hidden=!$("duplex").checked}
function statoRapido(){
  const locale=!cloud()&&$("drive").checked
  $("rapido").disabled=cloud()
  $("rapidoArea").hidden=!locale
  $("rapidoLive").checked=$("rapido").checked
  $("statoRapido").textContent=locale&&$("rapido").checked?"Condividi Schermo intero per attivare il clic rapido.":"Clic rapido spento."
}
$("drive").onchange=$("rapido").onchange=statoRapido
$("rapidoLive").onchange=()=>{
  $("rapido").checked=$("rapidoLive").checked
  statoRapido()
  if(active)tx("rapidoPC",{on:!cloud()&&$("drive").checked&&$("rapido").checked})
}
$("motoreC").onchange=()=>{
  $("supportoC").checked=false
  promptMode()
}
$("supportoC").onchange=promptMode
$("soloC").onchange=()=>{
  if(active)cut()
  $("goal").placeholder=$("soloC").checked?"Cosa vuoi chiedermi?":"Cosa vuoi fare sul PC?"
}
function promptMode(){
  statoRapido()
  $("consents").hidden=!cloud();$("modelRow").hidden=cloud()||(usaC()&&!conSupporto())
  $("motoreCRow").hidden=cloud()||statoC!=="pronto"
  $("supportoCRow").hidden=!usaC()
  $("modelLabel").textContent=usaC()?"Modello locale di supporto":"Modello locale"
  $("engine").textContent=cloud()?"API OpenAI a pagamento. Servono la chiave nel processo locale e l’accesso ai modelli scelti. La voce usa GPT-Live per un massimo di 5 minuti per sessione.":"Usa un modello sul PC tramite Ollama o LM Studio. Per parlare serve anche Vosk."
  if(usaC())$("engine").textContent="Motore C sul PC. ChatML, 512 token totali e fino a 96 per risposta. Per la voce serve anche Vosk."
  else if(!cloud()&&statoC==="invalido")$("engine").textContent+=" Controlla i percorsi JARVIS_ENGINE e JARVIS_GGUF per attivare il motore C."
  $("voiceLabel").textContent=cloud()?"Invia il microfono a GPT-Live e attiva la voce a pagamento":"Usa la voce italiana offline"
  $("duplexRow").hidden=$("duplexNote").hidden=cloud()||!$("voice").checked
  if($("duplexRow").hidden)$("duplex").checked=false
  $("nativeRow").hidden=$("duplexNote").hidden=!$("duplex").checked
  $("early").disabled=!$("voice").checked
  if(!$("voice").checked)$("early").checked=false
}
$("choices").onchange=()=>{
  for(const id of ["voice","early","images","consent","motoreC","supportoC"])$(id).checked=false
  promptMode()
}
$("voice").onchange=promptMode
function endScreen(){
  shareEpoch++;clearInterval(interval);statoRapido()
  if(video?.srcObject)video.srcObject.getTracks().forEach(t=>t.stop())
  if(video)video.srcObject=null
  video=prior=null;pending=false;count=0
  $("screen").textContent="Condividi schermo";$("signals").textContent="Schermo spento"
  tx("video",{on:false})
}
function frame(){
  if(!active||!video?.videoWidth||video.readyState<2||pending||socket.bufferedAmount>300000)return
  const serial=shareEpoch
  const c=document.createElement("canvas")
  const scale=Math.min(1,1440/video.videoWidth,960/video.videoHeight)
  c.width=video.videoWidth*scale;c.height=video.videoHeight*scale
  const ctx=c.getContext("2d",{alpha:false});ctx.drawImage(video,0,0,c.width,c.height)
  const hash=document.createElement("canvas");hash.width=120;hash.height=70
  const hc=hash.getContext("2d");hc.drawImage(c,0,0,120,70)
  const now=hc.getImageData(0,0,120,70).data
  let diff=0
  if(prior)for(let i=0;i<now.length;i+=4)if(Math.abs(prior[i]-now[i])+Math.abs(prior[i+1]-now[i+1])+Math.abs(prior[i+2]-now[i+2])>56)diff++
  const changed=!prior||diff>8
  if(changed)prior=now
  pending=true
  c.toBlob(blob=>{
    if(serial!==shareEpoch)return
    pending=false
    if(!blob||blob.size>=840000){prior=null;return}
    if(active&&socket.readyState===1)socket.send(new Blob([new Uint8Array([changed?3:4]),blob]))
  },"image/jpeg",.76)
}
$("screen").onclick=async()=>{
  if(video){endScreen();hideApproval();return}
  if(!active||(cloud()&&!$("images").checked))return
  const serial=++shareEpoch
  let stream
  try{
    stream=await navigator.mediaDevices.getDisplayMedia({video:{displaySurface:"monitor",frameRate:{ideal:8,max:15}},audio:false})
    if(serial!==shareEpoch||!active){stream.getTracks().forEach(t=>t.stop());return}
    video=document.createElement("video");video.muted=true;video.srcObject=stream
    const track=stream.getVideoTracks()[0]
    track.onended=()=>{if(serial===shareEpoch){endScreen();hideApproval()}}
    track.onmute=()=>{if(serial===shareEpoch){endScreen();hideApproval();status('Condivisione sospesa. Per riprendere scegli di nuovo il monitor.')}}
    await video.play()
    if(serial!==shareEpoch||!active)return
    $("screen").textContent="Interrompi schermo"
    $("signals").textContent="Schermo attivo"
    const desktop=track.getSettings?.().displaySurface==="monitor"&&track.readyState==="live"&&track.enabled&&!track.muted
    tx("video",{on:true,desktop,rapido:!cloud()&&$("drive").checked&&$("rapido").checked});interval=setInterval(frame,250);frame()
  }catch{
    stream?.getTracks().forEach(t=>t.stop())
    if(serial===shareEpoch){endScreen();status("Schermo non condiviso.")}
  }
}
function silence(){
  liveTurn?.reset();delegation=null;voice?.quiet();out?.clear();hideApproval()
}
function cut(){
  silence();tx("interrupt");$("partial").textContent=""
}
function shutdown(msg="Sessione chiusa."){
  active=false;epoch++;clearTimeout(expires)
  $("indipendente").checked=true
  silence();out?.close();out=null;endScreen();voice?.stop();voice=null;prevSpeaking=false
  if(channel?.readyState==="open")channel.send(JSON.stringify({type:"session.close"}))
  channel?.close();pc?.close();audio?.pause()
  if(audio)audio.srcObject=null
  mic?.getTracks().forEach(t=>t.stop())
  mic=pc=audio=channel=delegation=liveTurn=null
  tx("stop");$("steps").replaceChildren()
  $("work").hidden=true;$("setup").hidden=false;$("start").disabled=socket.readyState!==1
  $("turn").hidden=true
  for(const id of ["partial","request","audio"])$(id).textContent=""
  $("goal").value="";$("badge").textContent="Spento"
  for(const id of ["voice","early","consent","images","drive","motoreC","supportoC"])$(id).checked=false
  promptMode();status(msg)
}
function report(text,final=true){
  if(delegation&&channel?.readyState==="open"){
    channel.send(JSON.stringify({type:"session.commentary.append",event_id:crypto.randomUUID(),delegation_id:delegation,content:text}))
    if(final)delegation=null
  }
}
class LiveTurn {
  constructor(handlers) {
    this.h=handlers
    this.seen=new Set()
    this.reset()
  }
  reset() {
    clearTimeout(this.timer)
    this.text=""
    this.id=null
    this.timer=null
    this.quiet=false
  }
  delta(delta) {
    if(typeof delta!=="string"||!delta)return
    if(this.quiet)this.reset()
    if(!this.text)this.h.interrupt()
    this.text+=delta
    if(this.text.length>430){this.reset();this.h.tooLong();return}
    this.quiet=false
    this.h.partial(this.text)
    clearTimeout(this.timer)
    this.timer=setTimeout(()=>{this.quiet=true;this.flush()},920)
  }
  delegate(id) {
    if(typeof id!=="string"||!id||id.length>200||this.seen.has(id))return
    this.seen.add(id)
    this.h.ack(id)
    if(this.id&&this.id!==id){this.reset();this.h.interrupt();return}
    this.id=id
    if(this.quiet)this.flush()
    else if(!this.text)this.timer=setTimeout(()=>this.reset(),2400)
  }
  flush() {
    if(!this.id){
      // La voce può conversare senza delegare. Dopo una breve attesa
      // il testo scade invece di diventare un comando sul computer.
      clearTimeout(this.timer)
      this.timer=setTimeout(()=>this.reset(),1200)
      return
    }
    const s=this.text.trim(),id=this.id
    this.reset()
    if(s)this.h.execute(s,id)
  }
}
async function live(id){
  const stream=await navigator.mediaDevices.getUserMedia({video:false,audio:{echoCancellation:true,noiseSuppression:true,autoGainControl:true}})
  if(!active||id!==epoch){stream.getTracks().forEach(t=>t.stop());return}
  mic=stream;const track=stream.getAudioTracks()[0]
  const link=pc=new RTCPeerConnection()
  function fail(){if(epoch===id)shutdown("La voce OpenAI si è interrotta. Sessione chiusa.")}
  track.onended=fail
  link.onconnectionstatechange=()=>{if(["failed","closed","disconnected"].includes(link.connectionState))fail()}
  audio=new Audio();link.addTrack(track,stream)
  link.ontrack=({track})=>{if(id===epoch){audio.srcObject=new MediaStream([track]);audio.play().catch(fail)}}
  const dc=channel=link.createDataChannel("oai-events")
  dc.onclose=fail
  let started=false
  const streamTurn=liveTurn=new LiveTurn({
    interrupt(){delegation=null;hideApproval();tx("interrupt");$("partial").textContent=""},
    partial(text){$("partial").textContent=text;tx("part",{text})},
    tooLong(){shutdown("Frase troppo lunga. Ripeti in modo più breve.")},
    ack(key){dc.send(JSON.stringify({type:"session.thinking.append",event_id:crypto.randomUUID(),delegation_id:key,content:""}))},
    execute(text,key){if(active&&id===epoch){delegation=key;tx("goal",{text,spoken:true})}}
  })
  dc.onmessage=({data})=>{
    if(epoch!==id)return
    let d
    try{d=JSON.parse(data)}catch{return}
    if(!d||typeof d.type!=="string")return
    if(d.type==="session.started"){
      started=true;$("audio").textContent="Microfono e voce OpenAI attivi"
    }else if(started&&d.type==="session.input_transcript.delta"){
      streamTurn.delta(d.delta)
    }else if(started&&d.type==="session.delegation.created"&&d.delegation?.target==="client"){
      streamTurn.delegate(d.delegation.id)
    }else if(["error","session.error","session.closed"].includes(d.type))fail()
  }
  expires=setTimeout(()=>{if(epoch===id)shutdown("Raggiunto il limite di cinque minuti di voce.")},300000)
  await link.setLocalDescription(await link.createOffer())
  if(link.iceGatheringState!=="complete")await new Promise(resolve=>{
    const timeout=setTimeout(resolve,5000)
    link.onicegatheringstatechange=()=>{if(link.iceGatheringState==="complete"){clearTimeout(timeout);resolve()}}
  })
  if(active&&epoch===id)tx("sdp",{sdp:link.localDescription.sdp})
}
async function local(id){
  if($("duplex").checked){
    out=new UscitaJarvis(on=>{if(id===epoch)voice?.setExternalSpeaking(on)})
    await out.open()
    if(id!==epoch)return
  }
  const instance=voice=new VoceJarvis(buf=>{
    if(epoch!==id||socket.readyState!==1||socket.bufferedAmount>650000)return
    out?.attenua(instance.delegated && instance.voiced >= 6)
    if(prevSpeaking!==instance.speaking){prevSpeaking=instance.speaking;tx("tts",{on:prevSpeaking})}
    socket.send(new Blob([new Uint8Array([1]),buf]))
  },msg=>{if(epoch===id)$("audio").textContent=msg},()=>{if(id===epoch)cut()},{semanticBargeIn:true,onLost:reason=>{if(id===epoch)shutdown(reason)}})
  if(!await instance.start()&&id===epoch){
    shutdown($("audio").textContent||"Non riesco ad avviare il microfono.")
    return
  }
  if(epoch!==id)instance.stop()
}
$("start").onclick=()=>{
  if(cloud()&&!$("consent").checked){status("Conferma i costi e i dati inviati oppure seleziona Locale.");return}
  $("start").disabled=true;$("setup").hidden=true;$("work").hidden=false
  $("screen").disabled=cloud()?!$("images").checked:usaC()&&!conSupporto()
  $("dialogoCMode").hidden=!usaC()
  $("soloC").checked=usaC()&&!conSupporto()
  $("goal").placeholder=$("soloC").checked?"Cosa vuoi chiedermi?":"Cosa vuoi fare sul PC?"
  $("statoMotoreC").hidden=!usaC()
  $("statoMotoreC").textContent=conSupporto()?"C per il testo. Supporto locale autorizzato.":"Solo motore C. Nessuna immagine."
  $("signals").textContent=$("screen").disabled?"Immagini escluse da questa sessione":"Schermo spento"
  $("audio").textContent=$("voice").checked?"Avvio voce…":"Microfono spento"
  $("keyboard").textContent="Esc ferma la sessione in Jarvis."
  status("Preparo il modello…")
  tx("start",{motoreC:usaC(),supporto:conSupporto(),mode:cloud()?"openai":"locale",model:$("model").value,consent:$("consent").checked,images:$("images").checked,voice:$("voice").checked,early:$("early").checked,drive:$("drive").checked,indipendente:$("indipendente").checked,duplex:$("duplex").checked,haru:$("duplex").checked&&$("native").value==="haru"})
}
$("stop").onclick=()=>shutdown()
$("cut").onclick=$("cancel").onclick=cut
$("approve").onclick=()=>{if(approval)tx("approve",{token:approval});hideApproval()}
$("ask").onsubmit=e=>{
  e.preventDefault()
  const t=$("goal").value.trim()
  if(!active||!t)return
  silence();tx(usaC()&&$("soloC").checked?"dialogoC":"goal",{text:t});$("goal").value=""
}
window.addEventListener("keydown",e=>{if(e.key==="Escape"){e.preventDefault();shutdown()}})
window.addEventListener("pagehide",()=>{shutdown();socket.close()})
socket.onopen=()=>socket.send(credential)
socket.onclose=()=>shutdown("Connessione chiusa. Riavvia Jarvis per una nuova sessione.")
socket.onmessage=({data})=>{
  const d=JSON.parse(data),k=d.k,msg=d.msg||""
  if(k==="hello"){tx("models");status("Controllo il server locale…");return}
  if(k==="models"){
    statoC=d.motoreC||"assente";promptMode()
    const box=$("model")
    box.replaceChildren()
    const names=d.names.slice()
    if(d.default&&!names.includes(d.default))names.unshift(d.default)
    if(!names.length)box.append(new Option("qwen3-vl:4b (predefinito)",""))
    names.forEach(id=>box.append(new Option(id,id)))
    if(d.default)box.value=d.default
    $("start").disabled=false
    status(statoC==="pronto"?"Motore C disponibile nelle opzioni locali.":d.names.length?"Scegli un modello con visione se vuoi condividere lo schermo.":"Server locale non rilevato. Puoi avviarlo prima della prima richiesta o usare OpenAI.")
    return
  }
  if(k==="fatal"){shutdown(msg);return}
  if(k==="ready"){
    if($("work").hidden)return
    active=true
    $("badge").textContent=(cloud()?"OpenAI · ":"Locale · ")+msg+($("drive").checked?($("indipendente").checked?" · Puntatore Jarvis":" · Mouse"):"")
    statoRapido();status(usaC()?"Il modello C si carica alla prima richiesta. Controlla se il testo è in modalità solo conversazione.":"Scrivi un obiettivo. Condividi il monitor per usare la navigazione rapida in locale.")
    if(cloud()&&$("voice").checked)live(epoch).catch(()=>shutdown("Avvio voce non riuscito."))
    $("goal").focus();return
  }
  if(!active)return
  if(k==="motoreLocale"&&usaC()){$("statoMotoreC").textContent=msg;return}
  if(k==="rapidoPC"){
    if(video&&$("rapidoLive").checked&&!cloud()&&$("drive").checked)$("statoRapido").textContent=msg
    return
  }
  if(k==="hotkey"){$("keyboard").textContent=msg;return}
  if(k==="emergency"){shutdown(msg);return}
  if(k==="answer"){pc?.setRemoteDescription({type:"answer",sdp:d.sdp}).catch(()=>shutdown("Voce non disponibile."));return}
  if(k==="mic"){local(epoch).catch(()=>shutdown("Microfono non disponibile."));return}
  if(k==="duplexErrore"||k==="erroreVoce"){shutdown(msg);return}
  if(k==="pcmLocale"){out?.add(d.b);return}
  if(k==="tagliaAudio"){out?.clear();return}
  if(k==="duplexPronto"||k==="dialogoNativo"){status(msg);return}
  if(k==="dialogoAttesa"){spoken="";status(msg);return}
  if(k==="frammento"){
    spoken=(d.primo?"":spoken+" ")+msg
    status(spoken,"Jarvis");voice?.enqueue(msg);return
  }
  if(k==="fineDialogo"){status(msg,"Jarvis");return}
  if(k==="finale"){
    voice?.endTurn()
    $("turn").hidden=false;$("request").textContent=msg;$("partial").textContent="";return
  }
  if(k==="resetDialogo"){voice?.quiet();out?.clear();hideApproval();$("partial").textContent="";status(msg);return}
  if(k==="frame"){if(video)$("signals").textContent="Schermo attivo · "+msg+" fotogrammi sul PC";return}
  if(k==="parziale"){$("partial").textContent=msg;return}
  if(k==="goal"){
    hideApproval();$("turn").hidden=false;$("request").textContent=msg;$("partial").textContent=""
    status("Verifico la richiesta…");return
  }
  if(k==="reset"){voice?.quiet();out?.clear();hideApproval();$("partial").textContent="";status(msg);return}
  if(k==="propostaPC"){
    const punto=$('puntoVisivo')
    punto.hidden=!d.preview
    if(d.preview)punto.src='data:image/jpeg;base64,'+d.preview
    approval=d.token;$("action").textContent=msg;$("decision").hidden=false
    $("cancel").focus();status("In attesa della tua scelta.")
    report("C’è una proposta da verificare sul PC. Attendo la conferma.",false)
    return
  }
  if(["passoPC","errorePC","finePC","anticipo"].includes(k)){
    hideApproval();status(msg,k==="finePC"?"Risultato":k==="errorePC"?(msg.endsWith('?')?'Ho una domanda':'Attività interrotta'):"Attività")
    const row=document.createElement("li");row.textContent=msg;$("steps").prepend(row)
    if($("steps").children.length>24)$("steps").lastElementChild.remove()
    if(k==="finePC"){if(!out)voice?.speak(msg);report("Il risultato è disponibile sul PC.")}
    if(!out&&k==="errorePC"&&msg.endsWith("?"))voice?.speak(msg)
    if(k==="errorePC"&&usaC())voice?.quiet()
    if(k==="errorePC")report("Controlla il messaggio sul PC. Il lavoro è interrotto.")
  }
}
