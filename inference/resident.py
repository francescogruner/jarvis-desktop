"""Local asyncio client for the Jarvis GGUF worker. One trusted user per process."""
import asyncio
import codecs
import json
from pathlib import Path
import subprocess


def line(text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError('empty prompt')
    if any(t in text for t in ('<|', '<think>', '</think>', '\0', '\x1a', '\r', '\n')):
        raise ValueError('one plain line per prompt')
    raw = text.encode('utf8')
    if len(raw) >= 262144:
        raise ValueError('oversized prompt')
    return raw + b'\n'


class Resident:
    """Group requests received in the same event loop tick. No server, no disk cache."""
    def __init__(self, engine, model, system, *, lanes=4, ctx=2048, tokens=128,
                 gpu=False, lazy=False, int8=False, mtp=False, draft=0, draft_vocab=None, draft_q4=None, timeout=120):
        if not (1 <= lanes <= 128 and 128 <= ctx <= 131072 and (lanes+1)*ctx <= 262144
                and 1 <= tokens < ctx and tokens <= 8192 and timeout > 0):
            raise ValueError('invalid budget')
        self.system = line(system)
        self.args = [str(Path(engine).resolve()), str(Path(model).resolve()), '--variable',
                     '--lanes', str(lanes), '--ctx', str(ctx), '--tokens', str(tokens)]
        if (int8 or mtp or draft) and lanes != 1:
            raise ValueError('HIP requires one lane')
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
        if gpu:
            self.args.append('--gpu-sample')
        if lazy:
            self.args.append('--lazy')
        self.lanes, self.timeout = lanes, timeout
        self.proc = self.task = self.metrics = self.ready = None
        self.pending = asyncio.Queue(maxsize=lanes*4)

    async def __aenter__(self):
        if self.task is not None:
            raise RuntimeError('already running')
        self.proc = await asyncio.create_subprocess_exec(
            *self.args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            head = await asyncio.wait_for(self.proc.stdout.readline(), self.timeout)
            if not head.startswith(b'R '):
                raise RuntimeError('worker did not start, check model and backend via CLI')
            self.ready = json.loads(head[2:])
            self.proc.stdin.write(self.system)
            await self.proc.stdin.drain()
            self.task = asyncio.create_task(self._run())
        except BaseException:
            await self.close()
            raise
        return self

    async def __aexit__(self, *_):
        await self.close()

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
        while not self.pending.empty():
            self.pending.get_nowait()[1].put_nowait(RuntimeError('worker closed'))
        if self.proc:
            if self.proc.returncode is None:
                try:
                    self.proc.kill()
                except ProcessLookupError:
                    pass
            await self.proc.communicate()
            self.proc = None

    async def stream(self, text):
        """Yield Unicode fragments. Closing this iterator drops only its own output."""
        if not self.task or self.task.done():
            raise RuntimeError('worker unavailable')
        q = asyncio.Queue()
        cancelled = asyncio.Event()
        self.pending.put_nowait((line(text), q, cancelled))
        try:
            while True:
                chunk = await q.get()
                if chunk is None:
                    return
                if isinstance(chunk, Exception):
                    raise chunk
                yield chunk
        finally:
            cancelled.set()

    async def complete(self, text):
        return ''.join([part async for part in self.stream(text)])

    async def _run(self):
        group = []
        try:
            while True:
                group = [await self.pending.get()]
                await asyncio.sleep(0)
                while len(group) < self.lanes and not self.pending.empty():
                    group.append(self.pending.get_nowait())
                group = [item for item in group if not item[2].is_set()]
                if group:
                    await asyncio.wait_for(self._read(group), self.timeout)
                group = []
        except (Exception, asyncio.CancelledError) as exc:
            while not self.pending.empty():
                group.append(self.pending.get_nowait())
            for _, q, _ in group:
                q.put_nowait(RuntimeError('interrupted worker: '+type(exc).__name__))
            if self.proc.returncode is None:
                try:
                    self.proc.kill()
                except ProcessLookupError:
                    pass

    async def _read(self, group):
        n = len(group)
        self.proc.stdin.write(f'@{n}\n'.encode() + b''.join(item[0] for item in group))
        await self.proc.stdin.drain()
        decoders = [codecs.getincrementaldecoder('utf8')('replace') for _ in group]
        while True:
            buf = await self.proc.stdout.readline()
            if buf.startswith(b'M '):
                self.metrics = json.loads(buf[2:])
                if self.metrics['lanes'] != n:
                    raise ValueError('bad lane count')
                for i, (_, q, _) in enumerate(group):
                    tail = decoders[i].decode(b'', final=True)
                    if tail:
                        q.put_nowait(tail)
                    q.put_nowait(None)
                return
            if not buf.startswith(b'T '):
                raise RuntimeError('worker exited or bad protocol')
            _, idx, data = buf.split(b' ', 2)
            i = int(idx)
            if not 0 <= i < n:
                raise ValueError('unexpected lane')
            part = decoders[i].decode(bytes.fromhex(data.decode('ascii')))
            if part and not group[i][2].is_set():
                group[i][1].put_nowait(part)
