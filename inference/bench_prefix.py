"""Replay a classification prompt mixed with short dialogue. No commands run."""
from pathlib import Path
import argparse
import json
import statistics
import subprocess
import time

from bench_hip import TEXT

RULE = ('Classifica la frase italiana detta a un assistente. Rispondi solo in JSON. '
        'Usa {"tipo":"pc"} se vuole compiere un’operazione, fare una ricerca, '
        'agire su un’app o leggere lo schermo. Per domande generali, dialogo '
        'o dubbio usa {"tipo":"chat"}. Non impartire comandi. Frase: ')
CASES = [
    RULE + '"Quanto fa due più due?"',
    TEXT[0],
    RULE + '"Spiegami le aurore."',
    TEXT[1],
    RULE + '"Apri il calendario."',
    RULE + '"Che cosa sono i pianeti?"',
    RULE + '"Mostrami il desktop."',
    'Rispondi brevemente. ' + RULE + '"Spiegami le aurore."',
    RULE + '"Scrivi un documento."',
    'Leggi questa nota. ' + 'La nota è in italiano. '*52 + 'In che lingua è scritta?',
    RULE + '"Il ghiaccio galleggia?"',
]
WARM = (2, 4, 5, 6, 8)


def trial(engine, model, options, check=None):
    data = ('Rispondi brevemente in italiano.\n'+'\n'.join(CASES)+'\n').encode()
    args = [str(Path(engine).resolve()), str(Path(model).resolve()), '--int8',
            '--ctx', '512', '--tokens', '16', *options]
    if check:
        check(True)
    begin = time.monotonic()
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as p:
        try:
            while True:
                try:
                    out, err = p.communicate(data, timeout=1.5)
                    break
                except subprocess.TimeoutExpired:
                    data = None
                    if check:
                        check(False)
                    if time.monotonic()-begin > 180:
                        raise TimeoutError()
        finally:
            if p.poll() is None:
                p.kill()
    if p.returncode:
        raise RuntimeError(err.decode(errors='replace')[-250:])
    metrics, tokens, parts = [], [], []
    for line in out.splitlines():
        if line.startswith(b'T 0 '):
            parts.append(line[4:])
        elif line.startswith(b'M '):
            m = json.loads(line[2:])
            if m['lanes'] != 1 or m['tokens'] != len(parts) or not parts:
                raise ValueError('incomplete answer')
            metrics.append(m)
            tokens.append((parts, m['streams'][0]['eos']))
            parts = []
        elif not line.startswith(b'R '):
            raise ValueError('unexpected output')
    if len(tokens) != len(CASES) or parts:
        raise ValueError('missing answer')
    return metrics, tokens


def run(engine, model, check=None):
    rows = []
    baseline = None
    for name, flags in [('serial', ['--serial', '--no-checkpoints']),
                        ('tiled', ['--no-checkpoints']), ('reuse', [])]:
        metrics, tokens = trial(engine, model, flags, check)
        if baseline is None:
            baseline = tokens
        if tokens != baseline:
            raise ValueError('generated tokens or stop reason differ')
        extra = [m['reused'] - m['prefix'] if m['warm'] else 0 for m in metrics]
        if name == 'reuse':
            if min(extra[i] for i in WARM) < 32 or extra[7]:
                raise ValueError('bad prefix selection')
        elif any(extra):
            raise ValueError('unexpected checkpoint')
        rows.append(dict(mode=name, checks=len(tokens), extra=extra,
                         ttft_ms=[m['ttft_ms'] for m in metrics],
                         median_ms=statistics.median(metrics[i]['ttft_ms'] for i in WARM)))
    return rows


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('engine')
    parser.add_argument('model')
    cfg = parser.parse_args()
    print(json.dumps(run(cfg.engine, cfg.model)))
