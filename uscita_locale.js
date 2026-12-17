"use strict";
// Riproduzione e acquisizione hanno code indipendenti. Nessuna registrazione.
class UscitaJarvis {
  constructor(state){
    this.state=state;this.nodes=new Set();this.until=0;this.ctx=null
  }
  async open(){
    this.ctx=new AudioContext()
    this.volume=this.ctx.createGain()
    this.volume.connect(this.ctx.destination)
    await this.ctx.resume()
  }
  attenua(on){
    if(!this.ctx||this.low===on)return
    this.low=on
    const gain=this.volume.gain,now=this.ctx.currentTime
    gain.cancelScheduledValues(now)
    gain.setTargetAtTime(on ? .17 : 1,now,.028)
  }
  add(data){
    const c=this.ctx
    if(!c||c.state!=="running")return
    const raw=new Int16Array(Uint8Array.from(atob(data),ch=>ch.charCodeAt(0)).buffer)
    if(this.until-c.currentTime>1.3)this.clear()
    const b=c.createBuffer(1,raw.length,24000),values=b.getChannelData(0)
    for(let i=0;i<raw.length;i++)values[i]=raw[i]/32768
    const src=c.createBufferSource()
    src.buffer=b;src.connect(this.volume);this.nodes.add(src)
    src.onended=()=>{if(this.nodes.delete(src)&&!this.nodes.size)this.state(false);src.disconnect()}
    this.until=Math.max(this.until,c.currentTime+.035)
    src.start(this.until);this.until+=b.duration;this.state(true)
  }
  clear(){
    for(const n of this.nodes){try{n.stop();n.disconnect()}catch{}}
    this.attenua(false);this.nodes.clear();this.until=0;this.state(false)
  }
  close(){
    this.clear();this.ctx?.close().catch(()=>{});this.ctx=null
  }
}
