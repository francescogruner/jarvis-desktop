"""Cross-check one HIP session against direct decode, including non-code prompts."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics

from bench_hip import TEXT
from bench_mtp import compare, parse
from bench_single import guarded
from italiano import SYSTEM, CASES, question


def dataset():
    cases = [(64, SYSTEM, question(prompt, expected, True)) for prompt, expected in CASES]
    # Existing Italian suite, with longer outputs allowed. Keep structured
    # lists and free prose separate from the Python benchmark.
    for prompt in TEXT[2:]:
        cases.extend([(384, 'Rispondi brevemente in italiano.', prompt)] * 3)
    return ''.join(f'{budget} {sys.encode().hex()} {prompt.encode().hex()}\n'
                   for budget, sys, prompt in cases).encode()


def check(engine, model, vocab, draft_q4='all', available=None):
    cmd = [str(Path(engine).resolve()), str(Path(model).resolve()), '--int8', '--chat',
           '--ctx', '1024', '--tokens', '384', '--trace-ids']
    data = dataset()

    def run(flags):
        out, err, peak, pauses = guarded(cmd+flags, data, available)
        frames = parse(out, err, len(data.splitlines()))
        print(json.dumps(dict(peak=peak, pauses=pauses, tokens=sum(f[3]['tokens'] for f in frames))),
              flush=True)
        return frames

    ref = run(['--no-fusion'])
    flags = ['--draft', '4', '--draft-vocab', str(Path(vocab).resolve(strict=True))]
    if draft_q4:
        flags.extend(['--draft-q4', draft_q4])
    fast = run(flags)
    n = len(CASES)
    rows = compare(ref[:n], fast[:n], True)
    failed = [r['case'] for r in rows if not r['correct']]
    print(json.dumps(dict(identical=n, failed=failed,
                          digest=hashlib.sha256(json.dumps([r[0] for r in ref[:n]]).encode()).hexdigest())))
    for i, prompt in enumerate(TEXT[2:]):
        start = n+3*i
        runs = compare(ref[start:start+3], fast[start:start+3])
        if len({r['digest'] for r in runs}) != 1:
            raise ValueError('repeated outputs differ')
        print(json.dumps(dict(prompt=prompt, tokens=runs[0]['tokens'],
                              eos=bool(fast[start][2]), digest=runs[0]['digest'],
                              accepted=runs[0]['accepted'], drafted=runs[0]['drafted'],
                              baseline=statistics.median(r['baseline'] for r in runs),
                              accelerated=statistics.median(r['mtp'] for r in runs),
                              rates=[r['mtp'] for r in runs])))
    print('All checks passed', len(ref))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('engine')
    parser.add_argument('model')
    parser.add_argument('vocab')
    parser.add_argument('--draft-q4', choices=('head', 'block', 'all'), default='all')
    args = parser.parse_args()
    check(args.engine, args.model, args.vocab, args.draft_q4)
