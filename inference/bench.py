"""Repeatable local benchmark. No sockets, no telemetry. Python 3.10+."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import time


def measure(engine, model, width, rounds=3, tokens=64, gpu=False, cache=True, guard=None,
            threads=4, blocks=36, load='auto', split_last=False):
    widths = list(width) if isinstance(width, (list, tuple)) else [width]
    width = max(widths)
    args = [str(Path(engine).resolve()), str(Path(model).resolve()), '--lanes', str(width),
            '--ctx', '1536', '--threads', str(threads), '--tokens', str(tokens)]
    if load in ('lazy', 'direct'):
        args.append('--'+load)
    if len(widths)>1:
        args.append('--variable')
    if split_last:
        args.append('--split-last')
    if not cache:
        args.append('--no-cache')
    if gpu:
        args.append('--gpu-sample')
    if guard:
        guard(True)
    # First group checks branch isolation and EOS. No timing data from this
    # short correctness check is mixed into the long-answer throughput.
    system = ('Rispondi in italiano. Segui la richiesta presente nel messaggio utente. ' +
              ''.join(f'Appunto {i}: nella biblioteca sono disponibili libri di scienze, arte e storia. '
                      for i in range(blocks)))
    data = [system]
    for width in widths:
        for j in range(-1, rounds):
            if len(widths)>1:
                data.append('@'+str(width))
            if j < 0:
                data += [f'Scrivi solo il numero {100+i} senza spiegazioni o punteggiatura.'
                         for i in range(width)]
            else:
                data += [f'Scrivi un racconto di 500 parole sulla biblioteca numero {100+i}, giorno {10+j}. '
                         'Inizia subito con la storia.' for i in range(width)]
    raw = ('\n'.join(data)+'\n').encode()
    start = time.monotonic()
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as p:
        try:
            while True:
                try:
                    out, err = p.communicate(raw, timeout=1.5)
                    break
                except subprocess.TimeoutExpired:
                    raw = None
                    if guard:
                        guard(False)
                    if time.monotonic()-start > 240*len(widths):
                        raise TimeoutError('worker timeout')
        finally:
            if p.poll() is None:
                p.kill()
    if p.returncode:
        raise RuntimeError(f'worker {p.returncode}: '+err[-1100:].decode(errors='replace'))
    if len(widths)==1:
        return parse(out, width, rounds, cache, gpu, threads)
    records = out.splitlines(keepends=True)
    ready = records.pop(0)
    results, lines, count = [], [ready], 0
    for line in records:
        lines.append(line)
        if line.startswith(b'M '):
            count += 1
        if count == rounds+1:
            results.append(parse(b''.join(lines), widths[len(results)], rounds, cache,
                                 gpu, threads, bool(results)))
            lines, count = [ready], 0
    if len(results) != len(widths) or len(lines)!=1:
        raise ValueError('incomplete variable batch')
    return results


def parse(out, width, rounds, cache, gpu, threads, hot=False):
    pieces = [bytearray() for _ in range(width)]
    rows = []
    ready = None
    for line in out.decode('ascii').splitlines():
        if line.startswith('R '):
            ready = json.loads(line[2:])
        elif line.startswith('T '):
            _, i, chunk = line.split(' ', 2)
            pieces[int(i)].extend(bytes.fromhex(chunk))
        elif line.startswith('M '):
            m = json.loads(line[2:])
            streams = m.pop('streams')
            if m['lanes'] != width or len(streams) != width or sum(v['n'] for v in streams) != m['tokens']:
                raise ValueError('bad stream count')
            if m['warm'] != int((hot or bool(rows)) and cache):
                raise ValueError('bad prefix state')
            m['median_stream_tps'] = round(statistics.median(v['tps'] for v in streams), 3)
            m['min_tokens'] = min(v['n'] for v in streams)
            if not rows:
                m['exact'] = sum(s.strip() == str(i+100).encode() for i, s in enumerate(pieces))
            m['sha256'] = hashlib.sha256(b'\0'.join(pieces)).hexdigest()
            rows.append(m)
            pieces = [bytearray() for _ in range(width)]
        else:
            raise ValueError('unknown output')
    if ready is None or len(rows) != rounds+1 or any(pieces):
        raise ValueError('incomplete output')
    return dict(lanes=width, ready=ready, cache=cache, gpu_requested=gpu, threads=threads, check=rows[0],
                runs=rows[1:], **{key: statistics.median(m[key] for m in rows[1:])
                                for key in ('ttft_ms', 'total_tps', 'decode_tps', 'median_stream_tps')})


if __name__ == '__main__':
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument('engine')
    a.add_argument('model')
    a.add_argument('--lanes', type=int, nargs='+', default=[1])
    a.add_argument('--rounds', type=int, default=3)
    a.add_argument('--tokens', type=int, default=64)
    a.add_argument('--threads', type=int, default=4)
    a.add_argument('--gpu-sample', action='store_true')
    a.add_argument('--no-cache', action='store_true')
    a.add_argument('--load', choices=['auto','lazy','direct'], default='auto')
    a.add_argument('--blocks', type=int, default=36)
    a.add_argument('--split-last', action='store_true')
    a.add_argument('--resident', action='store_true', help='reuse one process across lane counts')
    v = a.parse_args()
    if not 0 <= v.blocks <= 50 or v.rounds < 1 or v.rounds > 50 or not all(1 <= i <= 128 for i in v.lanes):
        a.error('blocks 0..50, rounds 1..50, lanes 1..128')
    for n in ([v.lanes] if v.resident else v.lanes):
        result = measure(v.engine, v.model, n, v.rounds, v.tokens, v.gpu_sample, not v.no_cache,
                         threads=v.threads, load=v.load, blocks=v.blocks, split_last=v.split_last)
        for row in result if isinstance(result, list) else [result]:
            print(json.dumps(row), flush=True)
