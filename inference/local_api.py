"""Optional single-user loopback adapter for the native HIP worker, Python 3.11+."""
import argparse
import asyncio
import codecs
import json
import os
from pathlib import Path
import secrets
import time

from aiohttp import web

MODEL = 'jarvis-qwen4'
FIELDS = {'model', 'messages', 'temperature', 'max_tokens', 'max_completion_tokens',
          'stream', 'n'}
SYSTEM = 'Sei un assistente. Rispondi in italiano.'


def request_line(data):
    if (type(data) is not dict or set(data)-FIELDS or data.get('model') != MODEL
            or type(data.get('stream', False)) is not bool
            or type(data.get('temperature', 0)) not in (int, float)
            or data.get('temperature', 0) != 0
            or type(data.get('n', 1)) is not int or data.get('n', 1) != 1
            or 'max_tokens' in data and 'max_completion_tokens' in data):
        raise ValueError()
    limit = data.get('max_completion_tokens', data.get('max_tokens', 96))
    seq = data.get('messages')
    if (type(limit) is not int or not 1 <= limit <= 256
            or type(seq) is not list or not 1 <= len(seq) <= 18):
        raise ValueError()
    fields = [SYSTEM]
    for i, item in enumerate(seq):
        if type(item) is not dict or set(item) != {'role', 'content'}:
            raise ValueError()
        role, text = item['role'], item['content']
        if (type(text) is not str or not text.strip() or len(text.encode()) > 4096
                or any(c in text for c in ('\x00', '<|', '<think>', '</think>'))):
            raise ValueError()
        if not i and role == 'system':
            fields[0] = text
        elif role == ('user' if len(fields) % 2 else 'assistant'):
            fields.append(text)
        else:
            raise ValueError()
    if len(fields) % 2:
        raise ValueError()
    line = [str(limit), *(s.encode().hex() for s in fields)]
    return (' '.join(line)+'\n').encode()


class Worker:
    def __init__(self, engine, gguf, int8, *, mtp=False, draft=0, draft_vocab=None, draft_q4=None):
        self.args = [str(Path(engine).resolve()), str(Path(gguf).resolve()),
                     '--chat', '--ctx', '512', '--tokens', '256']
        if type(draft) is not int or not 0 <= draft <= 4 or (mtp and draft):
            raise ValueError('choose one draft depth in 1..4 or mtp')
        if mtp:
            self.args.append('--mtp')
        if draft:
            self.args.extend(['--draft', str(draft)])
        if draft_q4 is not None:
            if draft_q4 not in ('head', 'block', 'all') or not (draft or mtp) or not int8:
                raise ValueError('Q4 proposal mode requires INT8 and MTP')
            self.args.extend(['--draft-q4', draft_q4])
        if draft_vocab is not None:
            if not (draft or mtp):
                raise ValueError('draft vocabulary requires MTP')
            self.args.extend(['--draft-vocab', str(Path(draft_vocab).resolve(strict=True))])
        if int8:
            self.args.append('--int8')
        self.p = None

    async def close(self):
        p, self.p = self.p, None
        if p:
            if p.returncode is None:
                try:
                    p.kill()
                except ProcessLookupError:
                    pass
            await p.communicate()

    async def start(self):
        if self.p is not None and self.p.returncode is None:
            return
        env = os.environ.copy()
        env.pop('JARVIS_LOCAL_KEY', None)
        self.p = await asyncio.create_subprocess_exec(
            *self.args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, env=env)
        line = await self.p.stdout.readline()
        if not line.startswith(b'R ') or json.loads(line[2:]).get('backend') != 'hip-gfx1151':
            raise RuntimeError()

    async def run(self, line, emit):
        done = False
        try:
            await self.start()
            self.p.stdin.write(line)
            await self.p.stdin.drain()
            dec = codecs.getincrementaldecoder('utf8')('replace')
            count = 0
            while True:
                buf = await self.p.stdout.readline()
                if buf == b'E input\n' and count == 0:
                    done = True
                    return None
                if buf.startswith(b'M '):
                    m = json.loads(buf[2:])
                    if m['tokens'] != count or m['lanes'] != 1:
                        raise RuntimeError()
                    tail = dec.decode(b'', final=True)
                    if tail:
                        await emit(tail)
                    done = True
                    return m
                if not buf.startswith(b'T 0 ') or count >= 256:
                    raise RuntimeError()
                text = dec.decode(bytes.fromhex(buf[4:].decode('ascii')))
                count += 1
                if text:
                    await emit(text)
        finally:
            # Never serve leftover token fragments to a subsequent client.
            if not done:
                await self.close()


def error(status, msg):
    return web.json_response({'error': {'message': msg, 'type': 'local_error'}}, status=status)


def application(worker, key):
    if len(key) < 32 or not key.isascii() or not key.isprintable() or ' ' in key:
        raise ValueError('Set a random JARVIS_LOCAL_KEY of at least 32 ASCII characters')
    lock = asyncio.Lock()

    @web.middleware
    async def auth(request, handler):
        value = request.headers.get('Authorization', '').encode()
        if 'Origin' in request.headers or not secrets.compare_digest(value, ('Bearer '+key).encode()):
            return error(401, 'Local authorization required')
        return await handler(request)

    async def models(request):
        return web.json_response({'object': 'list', 'data': [
            {'id': MODEL, 'object': 'model', 'created': 0, 'owned_by': 'local'}]})

    async def complete(request):
        if request.content_type != 'application/json':
            return error(415, 'Expected application/json')
        try:
            data = json.loads(await request.read())
            line = request_line(data)
        except (ValueError, RecursionError):
            return error(400, 'Check model, roles, greedy options and token budget')
        if lock.locked():
            return error(429, 'One generation is already running')
        stream = data.get('stream', False)
        result = []
        response = web.StreamResponse(headers={
            'Content-Type': 'text/event-stream', 'Cache-Control': 'no-store'})
        meta = {'id': 'chatcmpl-'+secrets.token_hex(12), 'model': MODEL,
                'created': int(time.time()),
                'object': 'chat.completion.chunk' if stream else 'chat.completion'}

        def frame(contents, reason=None):
            return {**meta, 'choices': [{'index': 0, 'finish_reason': reason,
                                         'delta' if stream else 'message': contents}]}

        async def send(value):
            if not response.prepared:
                await response.prepare(request)
                await response.write(b'data: '+json.dumps(frame({'role': 'assistant'})).encode()+b'\n\n')
            await response.write(b'data: '+json.dumps(value).encode()+b'\n\n')

        async def emit(text):
            if stream:
                await send(frame({'content': text}))
            else:
                result.append(text)

        async with lock:
            try:
                async with asyncio.timeout(120):
                    metrics = await worker.run(line, emit)
                    if metrics is None:
                        return error(400, 'Invalid text or context exceeds 512 tokens')
                    reason = 'stop' if metrics['streams'][0]['eos'] else 'length'
                    if stream:
                        await send(frame({}, reason))
                        await response.write(b'data: [DONE]\n\n')
                        await response.write_eof()
                        return response
                    prompt = metrics['evaluated'] + metrics['reused']
                    tokens = metrics['tokens']
                    value = frame({'role': 'assistant', 'content': ''.join(result)}, reason)
                    value['usage'] = {'prompt_tokens': prompt, 'completion_tokens': tokens,
                                      'total_tokens': prompt+tokens}
                    return web.json_response(value, headers={'Cache-Control': 'no-store'})
            except (OSError, ValueError, RuntimeError, KeyError, TypeError, IndexError):
                if response.prepared:
                    response.force_close()
                    return response
                return error(503, 'Local inference unavailable')

    async def stop(app):
        await worker.close()

    app = web.Application(client_max_size=32768, middlewares=[auth])
    app.router.add_get('/v1/models', models)
    app.router.add_post('/v1/chat/completions', complete)
    app.on_cleanup.append(stop)
    return app


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('engine')
    parser.add_argument('gguf')
    parser.add_argument('--int8', action='store_true')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--mtp', action='store_true')
    mode.add_argument('--draft', type=int, choices=range(1, 5), default=0)
    parser.add_argument('--draft-vocab', type=Path)
    parser.add_argument('--draft-q4', choices=('head', 'block', 'all'))
    parser.add_argument('--port', type=int, default=8745)
    options = parser.parse_args()
    key = os.getenv('JARVIS_LOCAL_KEY', '')
    app = application(Worker(options.engine, options.gguf, options.int8, mtp=options.mtp,
                             draft=options.draft, draft_vocab=options.draft_vocab,
                             draft_q4=options.draft_q4), key)
    web.run_app(app, host='127.0.0.1', port=options.port, handler_cancellation=True,
                access_log=None, print=None)
