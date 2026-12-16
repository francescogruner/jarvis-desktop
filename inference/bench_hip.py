"""Single-stream ablation, timing and short Italian checks. No remote endpoint."""
from pathlib import Path
import argparse
import json
import statistics
import subprocess
import time

from italiano import CASES, SYSTEM, question

TEXT = [
    'Quanto fa 2+2? Rispondi solo in cifre.',
    'Qual è la capitale della Francia?',
    'Spiega come si formano le aurore polari.',
    'Racconta in 150 parole la storia di una biblioteca sul mare.',
    'Scrivi un elenco numerato da 1 a 100 separando i numeri con virgole.',
]


def test(engine, model, flags, *, check=None, quality=False):
    prompts = ([SYSTEM] + [question(t, e, True) for t, e in CASES] if quality else
               ['Rispondi brevemente in italiano.', *TEXT])
    buf = ('\n'.join(prompts)+'\n').encode()
    args = [str(Path(engine).resolve()), str(Path(model).resolve()), '--ctx', '512',
            '--tokens', '64' if quality else '96', *flags]
    if check:
        check(True)
    begin = time.monotonic()
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as p:
        try:
            while True:
                try:
                    out, err = p.communicate(buf, timeout=1.5)
                    break
                except subprocess.TimeoutExpired:
                    buf = None
                    if check:
                        check(False)
                    if time.monotonic()-begin > 240:
                        raise TimeoutError()
        finally:
            if p.poll() is None:
                p.kill()
    if p.returncode:
        raise RuntimeError(err.decode(errors='replace')[-600:])
    return report(out, quality)


def report(out, quality):
    answers, metrics, ready = [], [], None
    data = bytearray()
    count = 0
    for line in out.decode('ascii').splitlines():
        if line.startswith('R '):
            ready = json.loads(line[2:])
        elif line.startswith('T 0 '):
            data += bytes.fromhex(line[4:])
            count += 1
        elif line.startswith('M '):
            m = json.loads(line[2:])
            if m['lanes'] != 1 or m['tokens'] != count or m['streams'][0]['n'] != count:
                raise ValueError('bad token count')
            answers.append(data.decode(errors='replace').strip())
            metrics.append(m)
            data.clear()
            count = 0
        else:
            raise ValueError('unknown output')
    if not ready or count or len(answers) != (len(CASES) if quality else len(TEXT)):
        raise ValueError('incomplete run')
    result = dict(ready=ready, answers=answers, metrics=metrics)
    if quality:
        failed = []
        for i, (_, expected) in enumerate(CASES):
            try:
                value = json.loads(answers[i])
            except ValueError:
                value = None
            if json.dumps(value, sort_keys=True) != json.dumps(expected, sort_keys=True):
                failed.append(i+1)
        result.update(correct=len(CASES)-len(failed), failed=failed)
    else:
        if answers[0] != '4' or 'parigi' not in answers[1].casefold():
            raise ValueError('wrong control answer')
        result.update(decode_tps=statistics.median(m['decode_tps'] for m in metrics[2:]),
                      total_tps=statistics.median(m['total_tps'] for m in metrics[2:]))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('engine')
    parser.add_argument('model')
    parser.add_argument('--quality', action='store_true')
    parser.add_argument('--int8', action='store_true')
    parser.add_argument('--eager', action='store_true')
    parser.add_argument('--lazy', action='store_true')
    parser.add_argument('--serial', action='store_true')
    parser.add_argument('--no-checkpoints', action='store_true')
    cfg = parser.parse_args()
    flags = ['--'+f for f in ('int8','eager','lazy') if getattr(cfg, f)]
    if cfg.serial:
        flags.append('--serial')
    if cfg.no_checkpoints:
        flags.append('--no-checkpoints')
    print(json.dumps(test(cfg.engine, cfg.model, flags, quality=cfg.quality), ensure_ascii=False))
