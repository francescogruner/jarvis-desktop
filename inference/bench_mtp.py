"""Paired greedy runs of the HIP target with and without MTP. No network access."""
from pathlib import Path
import argparse
import hashlib
import json
import statistics
import subprocess
import time

from bench_hip import TEXT
from italiano import SYSTEM, CASES, question

# Short programming workload from sudoingX/qwen4-35b-mtp (probe.py).
PRIME = "Write a Python function is_prime(n), then say in one sentence how it works."


def parse(out, err, count):
    ids = [int(line[3:]) for line in err.splitlines() if line.startswith(b'id ')]
    frames, pieces = [], []
    offset = 0
    for line in out.splitlines():
        if line.startswith(b'R '):
            continue
        if line.startswith(b'T 0 '):
            pieces.append(bytes.fromhex(line[4:].decode('ascii')))
            continue
        if not line.startswith(b'M '):
            raise ValueError('unknown output')
        m = json.loads(line[2:])
        stream, = m['streams']
        if (m['lanes'] != 1 or len(pieces) != m['tokens'] or stream['n'] != m['tokens']
                or stream['eos'] not in (0, 1) or not pieces):
            raise ValueError('bad completion')
        end = offset + len(pieces) + stream['eos']
        if end > len(ids):
            raise ValueError('missing token ID')
        frames.append((ids[offset:end], b''.join(pieces), stream['eos'], m))
        offset = end
        pieces = []
    if offset != len(ids) or pieces or len(frames) != count:
        raise ValueError('incomplete run')
    return frames


def compare(baseline, candidate, quality=False):
    if len(baseline) != len(candidate) or not baseline:
        raise ValueError('missing measurement')
    rows = []
    for i, (a, b) in enumerate(zip(baseline, candidate)):
        if a[:3] != b[:3]:
            raise ValueError(f'case {i+1}: IDs, bytes or stopping reason changed')
        ref, fast = a[3], b[3]
        if ref['drafted'] or not 0 <= fast['accepted'] <= fast['drafted']:
            raise ValueError('bad proposal counts')
        row = dict(case=i+1, tokens=ref['tokens'], baseline=ref['decode_tps'],
                   mtp=fast['decode_tps'], accepted=fast['accepted'], drafted=fast['drafted'],
                   digest=hashlib.sha256(json.dumps(a[0]).encode()).hexdigest())
        if quality:
            try:
                got = json.loads(a[1])
            except ValueError:
                got = None
            row['correct'] = json.dumps(got, sort_keys=True) == json.dumps(CASES[i][1], sort_keys=True)
        rows.append(row)
    if not any(r['drafted'] for r in rows):
        raise ValueError('no speculation occurred')
    return rows


def trial(engine, model, text, count, limit, flags, check=None):
    if check:
        check(True)
    begin = time.monotonic()
    args = [str(Path(engine).resolve()), str(Path(model).resolve()), '--ctx', '1024',
            '--tokens', str(limit), '--trace-ids', *flags]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as p:
        try:
            while True:
                try:
                    out, err = p.communicate(text, timeout=0.5)
                    break
                except subprocess.TimeoutExpired:
                    text = None
                    if check:
                        check(False)
                    if time.monotonic()-begin > 240:
                        raise TimeoutError()
        finally:
            if p.poll() is None:
                p.kill()
    if p.returncode:
        raise RuntimeError(f'worker failed with code {p.returncode}')
    return parse(out, err, count)


def run(engine, model, task, int8=False, check=None):
    prompts, system, limit = TEXT, 'Rispondi brevemente in italiano.', 96
    if task == 'code':
        prompts, limit = [PRIME], 512
    elif task == 'quality':
        prompts = [question(t, e, True) for t, e in CASES]
        system, limit = SYSTEM, 64
    data = ('\n'.join([system, *prompts])+'\n').encode()
    flags = ['--int8'] if int8 else []
    ref = trial(engine, model, data, len(prompts), limit, flags, check)
    fast = trial(engine, model, data, len(prompts), limit, flags+['--mtp'], check)
    rows = compare(ref, fast, task == 'quality')
    result = dict(task=task, int8=int8, rows=rows)
    if task == 'quality':
        result['correct'] = sum(r['correct'] for r in rows)
    else:
        subset = rows[2:] if task == 'text' else rows
        for key in ('baseline', 'mtp'):
            result[key] = statistics.median(r[key] for r in subset)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('engine')
    parser.add_argument('model')
    parser.add_argument('--task', choices=['code', 'quality', 'text'], default='text')
    parser.add_argument('--int8', action='store_true')
    args = parser.parse_args()
    print(json.dumps(run(args.engine, args.model, args.task, args.int8)))
