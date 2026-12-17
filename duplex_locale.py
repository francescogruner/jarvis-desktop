"""Ponte PCM per un modello vocale full duplex eseguito sul medesimo PC.

Il canale del modello può produrre esclusivamente audio. Le richieste desktop
provengono dalla trascrizione indipendente del microfono, mai dal server vocale.
"""
import asyncio as A
import base64
import json
import os
import re
import aiohttp


def indirizzo():
    # L'URL viene deciso all'avvio dello script. Niente credenziali, indirizzi
    # remoti, proxy d'ambiente o reindirizzamenti WebSocket.
    url = os.getenv('JARVIS_DUPLEX_URL', 'ws://127.0.0.1:8780/v1/realtime')
    m = re.fullmatch(r'ws://(?:127\.0\.0\.1|localhost):([0-9]{1,5})/v1/realtime', url)
    if not m or not 1 <= int(m[1]) <= 65535:
        raise ValueError('Il modello vocale deve essere sul PC.')
    return f'ws://127.0.0.1:{int(m[1])}/v1/realtime'


async def _no_redirect(session, ctx, params):
    raise ValueError('Reindirizzamento non ammesso.')


class Duplex:
    def __init__(self, emit):
        self.emit = emit
        self.task = None
        self.epoch = 0
        self.ready = False
        self.queue = A.Queue(maxsize=24)
        self.blocked = self.responding = False

    def stop(self):
        self.epoch += 1
        self.ready = False
        self.blocked = self.responding = False
        old, self.task = self.task, None
        if old and old is not A.current_task():
            old.cancel()
        self.queue = A.Queue(maxsize=24)
        return old

    def start(self):
        self.stop()
        self.task = A.create_task(self._run(self.epoch, self.queue))

    def input(self, pcm):
        if not self.ready or len(pcm) not in (640, 1280):
            return
        for offset in range(0, len(pcm), 640):
            if self.queue.full():
                self.queue.get_nowait()
            self.queue.put_nowait(bytes(pcm[offset:offset+640]))

    async def _send(self, ws, queue):
        while True:
            pcm = await queue.get()
            await ws.send_json({'type':'input_audio_buffer.append',
                                'audio':base64.b64encode(pcm).decode('ascii')})

    async def _run(self, epoch, queue):
        trace = aiohttp.TraceConfig()
        trace.on_request_redirect.append(_no_redirect)
        sender = None
        try:
            profile = os.getenv('JARVIS_DUPLEX_PROFILE', 'sophon')
            if profile not in ('sophon','voicechat'):
                raise ValueError()
            timeout = aiohttp.ClientTimeout(total=None, connect=5)
            async with aiohttp.ClientSession(timeout=timeout, trust_env=False,
                    cookie_jar=aiohttp.DummyCookieJar(),trace_configs=[trace]) as http:
                async with http.ws_connect(indirizzo(),max_msg_size=192000,heartbeat=15) as ws:
                    config = {'instructions':'Parla italiano. Rispondi brevemente. Le operazioni sul PC '
                              'sono gestite dal client. Non dire di averle eseguite o approvate.'}
                    # Il gateway Live di Sophon assume 24 kHz anche in ingresso se
                    # manca il formato. Il microfono di Jarvis produce sempre 16 kHz.
                    config['audio']={k:{'format':{'type':'audio/pcm','rate':rate}}
                                     for k,rate in [('input',16000),('output',24000)]}
                    if profile=='sophon':
                        config['extra_body']={'language':'it'}
                    await ws.send_json({'type':'session.update','session':config})
                    if profile=='sophon':
                        # Il gateway può rifiutare l'aggiornamento dopo l'apertura del socket.
                        async with A.timeout(18):
                            while True:
                                ack=await ws.receive_json()
                                if ack.get('type')=='session.created':continue
                                if ack.get('type')!='session.updated':raise ValueError()
                                audio=ack['session']['audio']
                                for side in ('input','output'):
                                    fmt=audio[side]['format']
                                    if fmt.get('type')!='audio/pcm' or fmt.get('rate')!=config['audio'][side]['format']['rate']:
                                        raise ValueError()
                                break
                    if epoch!=self.epoch:return
                    active_id=None
                    self.ready=True
                    await self.emit('duplexPronto','Voce full duplex collegata sul PC.')
                    sender=A.create_task(self._send(ws,queue))
                    async for msg in ws:
                        if epoch!=self.epoch:return
                        if sender.done() or msg.type!=aiohttp.WSMsgType.TEXT:
                            break
                        data=json.loads(msg.data)
                        event=data.get('type')
                        if event in ('error','session.error','session.end'):break
                        if event=='input_audio_buffer.speech_started':
                            if self.responding:self.blocked=True
                            await self.emit('tagliaAudio','')
                        elif event=='response.created':
                            active_id=(data.get('response') or {}).get('id')
                            self.responding=True
                            self.blocked=False
                        elif event=='response.done':
                            done_id=(data.get('response') or {}).get('id')
                            if active_id and done_id and done_id!=active_id:continue
                            self.responding=False
                            # Non riaprire la risposta interrotta all'arrivo di un
                            # vecchio done. La successiva created sblocca il player.
                            if active_id:self.blocked=True
                        elif event in ('response.audio.delta','response.output_audio.delta') and not self.blocked:
                            if active_id and data.get('response_id')!=active_id:continue
                            self.responding=True
                            chunk=data['delta']
                            pcm=base64.b64decode(chunk,validate=True)
                            if len(pcm)%2 or not 2<=len(pcm)<=96000:
                                raise ValueError()
                            await self.emit('pcmLocale','',b=chunk)
                        # Ignora trascrizioni e tool call. Non ricevono accesso al PC.
        except (ValueError, KeyError, TypeError, AttributeError, OSError, A.TimeoutError, aiohttp.ClientError):
            pass
        finally:
            if sender:
                sender.cancel()
                await A.gather(sender,return_exceptions=True)
            if epoch==self.epoch:
                self.stop()
                await self.emit('duplexErrore','Servizio vocale full duplex non disponibile sul PC. Verifica il server locale oppure usa la voce italiana.')
