"use strict";
const $=id=>document.getElementById(id)
const ui=(it,en)=>$("lang").value==="en"?en:it
const credential=location.hash.slice(1)
history.replaceState(null,"","/")
const socket=new WebSocket("ws://"+location.host+"/session")
let epoch=0,active=false,approval=null,voice=null,prevSpeaking=false
let out=null,spoken="",pc=null,audio=null,channel=null,mic=null,liveTurn=null,delegation=null,expires=0
let video=null,shareEpoch=0,interval=0,pending=false,prior=null,count=0
let statoC="assente",hasVosk=true
const usaC=()=>!cloud()&&statoC==="pronto"&&$("motoreC").checked
const conSupporto=()=>usaC()&&$("supportoC").checked
const cloud=()=>document.querySelector("input[name=backend]:checked").value==="openai"
const tx=(k,fields={})=>{if(socket.readyState===1)socket.send(JSON.stringify({k,...fields}))}
const status=(text,heading=ui("Stato","Status"))=>{$("heading").textContent=heading;$("status").textContent=text}
function translateSetup(){
  document.documentElement.lang=$("lang").value
  for(const node of document.querySelectorAll("[data-en]")){
    node.dataset.it??=node.textContent
    node.textContent=ui(node.dataset.it,node.dataset.en)
  }
  $("send").setAttribute("aria-label",ui("Invia","Send"))
  $("puntoVisivo").alt=ui("Verifica il punto cerchiato prima di autorizzare il clic","Check the circled target before allowing the click")
  $("badge").textContent=ui("In attesa","Idle")
  $("result").hidden=true
  promptMode()
}
function refresh(){
  $("refresh").disabled=$("check").disabled=$("start").disabled=true
  status(ui("Controllo il server locale…","Looking for local models…"))
  tx("models")
}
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
  $("statoRapido").textContent=locale&&$("rapido").checked?ui("Condividi Schermo intero per attivare il clic rapido.","Share your entire screen to enable quick clicks."):ui("Clic rapido spento.","Quick clicks off.")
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
  $("goal").placeholder=$("soloC").checked?ui("Cosa vuoi chiedermi?","What would you like to ask?"):ui("Cosa vuoi fare sul PC?","What would you like to do on your PC?")
}
function promptMode(){
  statoRapido()
  $("consents").hidden=!cloud();$("modelRow").hidden=cloud()||(usaC()&&!conSupporto())
  $("motoreCRow").hidden=cloud()||statoC!=="pronto"
  $("supportoCRow").hidden=!usaC()
  $("modelLabel").textContent=usaC()?ui("Modello locale di supporto","Local fallback model"):ui("Modello locale","Local model")
  $("engine").textContent=cloud()?ui("API OpenAI a pagamento. Servono la chiave nel processo locale e l’accesso ai modelli scelti. La voce usa GPT-Live per un massimo di 5 minuti per sessione.","Paid OpenAI API. Set your key in the local process and check model access. GPT-Live voice sessions last up to five minutes."):ui("Avvia un modello in Ollama sul PC o configura LM Studio. Per la voce locale servono Vosk e il modello italiano.","Start a model in Ollama on this PC or configure LM Studio. Offline speech requires Vosk and an Italian speech model.")
  if(usaC())$("engine").textContent=ui("Motore C sul PC. ChatML, 512 token totali e fino a 96 per risposta. Per la voce serve anche Vosk.","Local C engine. ChatML, 512 tokens total, up to 96 per answer. Offline speech requires Vosk.")
  else if(!cloud()&&statoC==="invalido")$("engine").textContent+=ui(" Controlla i percorsi JARVIS_ENGINE e JARVIS_GGUF per attivare il motore C."," Check JARVIS_ENGINE and JARVIS_GGUF to enable the C engine.")
  $("voice").disabled=!cloud()&&!hasVosk
  if($("voice").disabled)$("voice").checked=false
  $("voiceLabel").textContent=cloud()?ui("Invia il microfono a GPT-Live e attiva la voce a pagamento","Send microphone audio to GPT-Live and enable paid voice"):ui("Usa la voce italiana offline","Use offline Italian speech")
  if($("voice").disabled)$("voiceLabel").textContent=ui("Per la voce offline usa la versione da sorgente con Vosk.","For offline speech, use the source setup with Vosk.")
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
  $("screen").textContent=ui("Condividi schermo","Share screen");$("signals").textContent=ui("Schermo spento","Screen sharing off")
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
    track.onmute=()=>{if(serial===shareEpoch){endScreen();hideApproval();status(ui("Condivisione sospesa. Per riprendere scegli di nuovo il monitor.","Sharing paused. Select your monitor again to resume."))}}
    await video.play()
    if(serial!==shareEpoch||!active)return
    $("screen").textContent=ui("Interrompi schermo","Stop sharing")
    $("signals").textContent=ui("Schermo attivo","Sharing screen")
    const desktop=track.getSettings?.().displaySurface==="monitor"&&track.readyState==="live"&&track.enabled&&!track.muted
    tx("video",{on:true,desktop,rapido:!cloud()&&$("drive").checked&&$("rapido").checked});interval=setInterval(frame,250);frame()
  }catch{
    stream?.getTracks().forEach(t=>t.stop())
    if(serial===shareEpoch){endScreen();status(ui("Schermo non condiviso.","Screen sharing is off."))}
  }
}
function silence(){
  liveTurn?.reset();delegation=null;voice?.quiet();out?.clear();hideApproval()
}
function cut(){
  silence();tx("interrupt");$("partial").textContent=""
}
function shutdown(msg=ui("Sessione chiusa.","Session ended.")){
  active=false;epoch++;clearTimeout(expires)
  $("lang").disabled=false
  $("refresh").disabled=$("check").disabled=socket.readyState!==1
  $("result").hidden=true
  $("rapido").checked=false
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
  $("goal").value="";$("badge").textContent=ui("Spento","Off")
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
  function fail(){if(epoch===id)shutdown(ui("La voce OpenAI si è interrotta. Sessione chiusa.","OpenAI voice disconnected. Session ended."))}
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
    tooLong(){shutdown(ui("Frase troppo lunga. Ripeti in modo più breve.","Please use a shorter request."))},
    ack(key){dc.send(JSON.stringify({type:"session.thinking.append",event_id:crypto.randomUUID(),delegation_id:key,content:""}))},
    execute(text,key){if(active&&id===epoch){delegation=key;tx("goal",{text,spoken:true})}}
  })
  dc.onmessage=({data})=>{
    if(epoch!==id)return
    let d
    try{d=JSON.parse(data)}catch{return}
    if(!d||typeof d.type!=="string")return
    if(d.type==="session.started"){
      started=true;$("audio").textContent=ui("Microfono e voce OpenAI attivi","Microphone and OpenAI voice on")
    }else if(started&&d.type==="session.input_transcript.delta"){
      streamTurn.delta(d.delta)
    }else if(started&&d.type==="session.delegation.created"&&d.delegation?.target==="client"){
      streamTurn.delegate(d.delegation.id)
    }else if(["error","session.error","session.closed"].includes(d.type))fail()
  }
  expires=setTimeout(()=>{if(epoch===id)shutdown(ui("Raggiunto il limite di cinque minuti di voce.","Five-minute voice limit reached."))},300000)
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
    shutdown($("audio").textContent||ui("Non riesco ad avviare il microfono.","Cannot start the microphone."))
    return
  }
  if(epoch!==id)instance.stop()
}
$("start").onclick=()=>{
  if(cloud()&&!$("consent").checked){status(ui("Conferma i costi e i dati inviati oppure seleziona Locale.","Confirm costs and data sharing or choose Local."));return}
  $("lang").disabled=true
  $("start").disabled=true;$("setup").hidden=true;$("work").hidden=false
  $("screen").disabled=cloud()?!$("images").checked:usaC()&&!conSupporto()
  $("dialogoCMode").hidden=!usaC()
  $("soloC").checked=usaC()&&!conSupporto()
  $("goal").placeholder=$("soloC").checked?ui("Cosa vuoi chiedermi?","What would you like to ask?"):ui("Cosa vuoi fare sul PC?","What would you like to do on your PC?")
  $("statoMotoreC").hidden=!usaC()
  $("statoMotoreC").textContent=conSupporto()?ui("C per il testo. Supporto locale autorizzato.","C engine for text. Local fallback allowed."):ui("Solo motore C. Nessuna immagine.","C engine only. Images off.")
  $("signals").textContent=$("screen").disabled?ui("Immagini escluse da questa sessione","Images off for this session"):ui("Schermo spento","Screen sharing off")
  $("audio").textContent=$("voice").checked?ui("Avvio voce…","Starting voice…"):ui("Microfono spento","Microphone off")
  $("keyboard").textContent=ui("Esc ferma la sessione in Jarvis.","Press Esc in Jarvis to end the session.")
  status(ui("Preparo il modello…","Preparing the model…"))
  tx("start",{lang:$("lang").value,motoreC:usaC(),supporto:conSupporto(),mode:cloud()?"openai":"locale",model:$("model").value,consent:$("consent").checked,images:$("images").checked,voice:$("voice").checked,early:$("early").checked,drive:$("drive").checked,indipendente:$("indipendente").checked,duplex:$("duplex").checked,haru:$("duplex").checked&&$("native").value==="haru"})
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
$("refresh").onclick=refresh
$("lang").onchange=()=>{
  translateSetup()
  if(socket.readyState===1)refresh()
}
$("check").onclick=()=>{
  $("result").hidden=false
  $("result").textContent=ui("Controllo in corso…","Checking this PC…")
  $("check").disabled=$("lang").disabled=$("refresh").disabled=$("start").disabled=true
  tx("checkup",{lang:$("lang").value})
}
if(document.documentElement){
  $("lang").value=navigator.language.toLowerCase().startsWith("it")?"it":"en"
  translateSetup()
}
socket.onopen=()=>socket.send(credential)
socket.onclose=()=>shutdown(ui("Connessione chiusa. Riavvia Jarvis per una nuova sessione.","Connection closed. Reopen Jarvis to start a new session."))
socket.onmessage=({data})=>{
  const d=JSON.parse(data),k=d.k,msg=d.msg||""
  if(k==="hello"){tx("models");status(ui("Controllo il server locale…","Looking for local models…"));return}
  if(k==="checkup"&&!active){
    $("check").disabled=$("lang").disabled=$("refresh").disabled=$("start").disabled=false
    $("result").textContent=msg
    return
  }
  if(k==="models"){
    $("refresh").disabled=$("check").disabled=false
    hasVosk=d.vosk!==false
    statoC=d.motoreC||"assente";promptMode()
    const box=$("model"),selected=box.value
    box.replaceChildren()
    const names=d.names.slice()
    if(d.default&&!names.includes(d.default))names.unshift(d.default)
    if(!names.length)box.append(new Option(ui("qwen3-vl:4b (predefinito)","qwen3-vl:4b (default)"),""))
    names.forEach(id=>box.append(new Option(id,id)))
    if(selected&&names.includes(selected))box.value=selected
    else if(d.default)box.value=d.default
    $("start").disabled=false
    status(statoC==="pronto"?ui("Motore C disponibile nelle opzioni locali.","C engine available in local settings."):d.names.length?ui("Scegli un modello con visione se vuoi condividere lo schermo.","Choose a vision model for screen sharing."):ui("Nessun modello rilevato. Avvia il server locale e aggiorna i modelli. Puoi già provare il controllo del PC.","No models detected. Start your local server, then refresh models. You can already try the PC check."))
    return
  }
  if(k==="fatal"){
    shutdown(msg.startsWith("Configurazione non valida.")?ui(msg,"Invalid configuration. Check your model settings and API access."):msg)
    return
  }
  if(k==="ready"){
    if($("work").hidden)return
    active=true
    $("badge").textContent=(cloud()?"OpenAI · ":ui("Locale · ","Local · "))+msg+($("drive").checked?($("indipendente").checked?ui(" · Puntatore Jarvis"," · Jarvis pointer"):" · Mouse"):"")
    statoRapido();status(usaC()?ui("Il modello C si carica alla prima richiesta. Controlla se il testo è in modalità solo conversazione.","The C model loads on the first request. Check the chat-only setting before typing."):ui("Scrivi un obiettivo. Condividi il monitor per usare la navigazione rapida in locale.","Type a goal. To run a read-only PC check, type “system check”."))
    if(cloud()&&$("voice").checked)live(epoch).catch(()=>shutdown(ui("Avvio voce non riuscito.","Could not start voice.")))
    $("goal").focus();return
  }
  if(!active)return
  if(k==="motoreLocale"&&usaC()){$("statoMotoreC").textContent=msg;return}
  if(k==="rapidoPC"){
    if(video&&$("rapidoLive").checked&&!cloud()&&$("drive").checked)$("statoRapido").textContent=msg
    return
  }
  if(k==="hotkey"){
    $("keyboard").textContent=ui(msg,msg.replace(" da qualsiasi app. Esc in Jarvis."," from any app. Esc in Jarvis.").replace("Scorciatoia globale occupata. Usa Esc in Jarvis.","Global shortcut unavailable. Press Esc in Jarvis."))
    return
  }
  if(k==="emergency"){shutdown(msg);return}
  if(k==="answer"){pc?.setRemoteDescription({type:"answer",sdp:d.sdp}).catch(()=>shutdown(ui("Voce non disponibile.","Voice unavailable.")));return}
  if(k==="mic"){local(epoch).catch(()=>shutdown(ui("Microfono non disponibile.","Microphone unavailable.")));return}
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
  if(k==="frame"){if(video)$("signals").textContent=ui("Schermo attivo · ","Sharing screen · ")+msg+ui(" fotogrammi sul PC"," frames on this PC");return}
  if(k==="parziale"){$("partial").textContent=msg;return}
  if(k==="goal"){
    hideApproval();$("turn").hidden=false;$("request").textContent=msg;$("partial").textContent=""
    status(ui("Verifico la richiesta…","Checking your request…"));return
  }
  if(k==="reset"){voice?.quiet();out?.clear();hideApproval();$("partial").textContent="";status(msg);return}
  if(k==="propostaPC"){
    const punto=$('puntoVisivo')
    punto.hidden=!d.preview
    if(d.preview)punto.src='data:image/jpeg;base64,'+d.preview
    approval=d.token;$("action").textContent=msg;$("decision").hidden=false
    $("cancel").focus();status(ui("In attesa della tua scelta.","Review the action before continuing."))
    report("C’è una proposta da verificare sul PC. Attendo la conferma.",false)
    return
  }
  if(["passoPC","errorePC","finePC","anticipo"].includes(k)){
    hideApproval();status(msg,k==="finePC"?ui("Risultato","Result"):k==="errorePC"?(msg.endsWith('?')?ui("Ho una domanda","Question"):ui("Attività interrotta","Task stopped")):ui("Attività","Activity"))
    const row=document.createElement("li");row.textContent=msg;$("steps").prepend(row)
    if($("steps").children.length>24)$("steps").lastElementChild.remove()
    if(k==="finePC"){if(!out)voice?.speak(msg);report("Il risultato è disponibile sul PC.")}
    if(!out&&k==="errorePC"&&msg.endsWith("?"))voice?.speak(msg)
    if(k==="errorePC"&&usaC())voice?.quiet()
    if(k==="errorePC")report("Controlla il messaggio sul PC. Il lavoro è interrotto.")
  }
}
