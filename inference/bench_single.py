"""Single-session HIP benchmark. One warmup, three runs and an exact greedy control."""
import argparse
import hashlib
import json
from pathlib import Path
import signal
import statistics
import subprocess
import time

from bench_mtp import PRIME, parse


def temperature():
    values = {}
    for p in Path('/sys/class/hwmon').glob('*/temp1_input'):
        name = p.with_name('name').read_text().strip()
        if name in ('k10temp', 'amdgpu'):
            values[name] = max(values.get(name, 0), int(p.read_text()) / 1000)
    if len(values) != 2 or not all(0 < v < 130 for v in values.values()):
        raise RuntimeError('missing or invalid CPU/GPU telemetry')
    return max(values.values())


def guarded(command, payload, available=None):
    """Linux only. Never change clocks. Only signal the child we started."""
    start = time.monotonic()
    while temperature() >= 60:
        if time.monotonic() - start > 120:
            raise TimeoutError('machine still warm')
        time.sleep(1)
    if available:
        available(True)
    peak = temperature()
    pauses = 0
    start = time.monotonic()

    def sample():
        nonlocal peak
        current = temperature()
        peak = max(peak, current)
        if current >= 78:
            raise RuntimeError(f'thermal stop at {current:.2f} C')
        if time.monotonic() - start > 360:
            raise TimeoutError('worker timeout')
        if available:
            available(False)
        return current

    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as p:
        try:
            while True:
                try:
                    out, err = p.communicate(payload, timeout=0.075)
                    sample()
                    break
                except subprocess.TimeoutExpired as pending:
                    payload = None
                    if sample() >= 67 and not pending.output:
                        p.send_signal(signal.SIGSTOP)
                        pauses += 1
                        try:
                            while sample() >= 61:
                                time.sleep(0.125)
                        finally:
                            p.send_signal(signal.SIGCONT)
        finally:
            if p.poll() is None:
                p.kill()
    if p.returncode:
        raise RuntimeError(f'worker failed with code {p.returncode}')
    return out, err, peak, pauses


def measure(engine, model, depth, int8=False, available=None, extra=()):
    if type(depth) is not int or not 0 <= depth <= 4:
        raise ValueError('depth must be 0..4')
    args = [str(Path(engine).resolve()), str(Path(model).resolve()), '--ctx', '1024',
            '--tokens', '512', '--user-only', '--trace-ids', *extra]
    if int8:
        args.append('--int8')
    if depth:
        args.extend(['--draft', str(depth)])
    payload = ''.join(f'{budget} {PRIME}\n' for budget in (32, 512, 512, 512)).encode()
    out, err, peak, pauses = guarded(args, payload, available)
    frames = parse(out, err, 4)
    if depth and not all(row[3]['drafted'] for row in frames[1:]):
        raise ValueError('missing proposals')
    if any(row[:3] != frames[1][:3] for row in frames[2:]):
        raise ValueError('repeated outputs differ')
    if frames[0][0] != frames[1][0][:len(frames[0][0])]:
        raise ValueError('warmup differs from full prefix')
    timings = [row[3] for row in frames[1:]]
    return frames, summarize(timings, depth, int8, peak, pauses, frames[1][0])


def summarize(timings, depth, int8, peak, pauses, ids):
    if len(timings) != 3 or any(m['lanes'] != 1 or m['tokens'] <= 1 or
                                not 0 <= m['accepted'] <= m['drafted'] or
                                (m['drafted'] > 0) != bool(depth) for m in timings):
        raise ValueError('invalid single-session sample')
    rates = [m['decode_tps'] for m in timings]
    return dict(depth=depth, int8=int8, peak_c=peak, load_pauses=pauses,
                tokens=timings[0]['tokens'], accepted=timings[0]['accepted'],
                drafted=timings[0]['drafted'], runs=rates, median=statistics.median(rates),
                median_total=statistics.median(m['total_tps'] for m in timings),
                digest=hashlib.sha256(json.dumps(ids).encode()).hexdigest())


def bench(engine, model, depths, int8=False, available=None, draft_vocab=None,
          draft_q4=None, no_fusion=False):
    if draft_q4 is not None and (draft_q4 not in ('head', 'block', 'all') or not int8):
        raise ValueError('invalid Q4 proposal mode or missing --int8')
    baseline, direct = measure(engine, model, 0, int8, available, ['--no-fusion'] if int8 else [])
    yield direct
    extra = ['--draft-vocab', str(Path(draft_vocab).resolve(strict=True))] if draft_vocab else []
    if draft_q4:
        extra.extend(['--draft-q4', draft_q4])
    if no_fusion:
        extra.append('--no-fusion')
    for depth in depths:
        candidate, metrics = measure(engine, model, depth, int8, available, extra)
        if any(a[:3] != b[:3] for a, b in zip(baseline, candidate)):
            raise ValueError(f'draft {depth}: generated IDs, bytes or stopping reason changed')
        yield dict(metrics, draft_q4=draft_q4, no_fusion=no_fusion)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('engine')
    parser.add_argument('model')
    parser.add_argument('--int8', action='store_true')
    parser.add_argument('--depths', type=int, nargs='+', choices=range(1, 5), default=[2, 4])
    parser.add_argument('--draft-vocab', type=Path)
    parser.add_argument('--draft-q4', choices=('head', 'block', 'all'))
    parser.add_argument('--no-fusion', action='store_true')
    args = parser.parse_args()
    for measurement in bench(args.engine, args.model, args.depths, args.int8,
                             draft_vocab=args.draft_vocab, draft_q4=args.draft_q4,
                             no_fusion=args.no_fusion):
        print(json.dumps(measurement), flush=True)
