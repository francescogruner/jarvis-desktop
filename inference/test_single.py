import unittest
from unittest.mock import patch
from pathlib import Path
import bench_single as bs
from local_api import Worker
from resident import Resident


class Single(unittest.TestCase):
    def test_depth_and_vocab(self):
        for depth in range(1, 5):
            for cli in (Worker('bin', 'weights', True, draft=depth, draft_vocab=__file__),
                        Resident('bin', 'weights', 'hello', lanes=1, ctx=512, draft=depth,
                                 draft_vocab=__file__)):
                self.assertIn('--draft', cli.args)
                self.assertEqual(cli.args[cli.args.index('--draft')+1], str(depth))
                self.assertNotIn('--mtp', cli.args)
                self.assertEqual(cli.args[cli.args.index('--draft-vocab')+1], str(Path(__file__).resolve()))
        for kwargs in ({'draft': -1}, {'draft': 5}, {'draft': 1.5}, {'draft': True},
                       {'draft': 2, 'mtp': True}, {'draft_vocab': __file__}):
            with self.assertRaises(ValueError):
                Worker('bin', 'weights', True, **kwargs)
            with self.assertRaises(ValueError):
                Resident('bin', 'weights', 'hello', lanes=1, **kwargs)

    def test_q4_proposals(self):
        for mode in ('head', 'block', 'all'):
            for cli in (Worker('bin', 'weights', True, draft=4, draft_q4=mode),
                        Resident('bin', 'weights', 'ok', int8=True, draft=4, lanes=1,
                                 ctx=512, draft_q4=mode)):
                self.assertEqual(cli.args[cli.args.index('--draft-q4')+1], mode)
        for enabled, depth, mode in ((False, 4, 'head'), (True, 0, 'all'), (True, 4, 'target')):
            with self.assertRaises(ValueError):
                Worker('bin', 'weights', enabled, draft=depth, draft_q4=mode)
            with self.assertRaises(ValueError):
                Resident('bin', 'weights', 'ok', lanes=1, ctx=512, int8=enabled, draft=depth,
                         draft_q4=mode)

    def test_unfused_reference(self):
        ref = ([1, 2], b'hi', 1, {})
        with patch.object(bs, 'measure', return_value=([ref]*4, {})) as measure:
            list(bs.bench('engine', 'weights', [4], int8=True, draft_q4='all'))
        self.assertEqual(measure.call_args_list[0].args[-1], ['--no-fusion'])
        self.assertEqual(measure.call_args_list[1].args[-1], ['--draft-q4', 'all'])

    def test_median(self):
        samples = [dict(lanes=1, tokens=4, decode_tps=v, total_tps=v-1, accepted=1,
                        drafted=3) for v in (32, 99, 31)]
        row = bs.summarize(samples, 3, True, 67, 1, [1, 2, 3, 4])
        self.assertEqual((row['median'], row['median_total']), (32, 31))
        samples[-1]['lanes'] = 2
        with self.assertRaises(ValueError):
            bs.summarize(samples, 3, True, 67, 1, [1, 2, 3, 4])

    def test_unknown_temperature(self):
        with patch.object(Path, 'glob', return_value=[]), self.assertRaises(RuntimeError):
            bs.temperature()

    def test_hot_load(self):
        # Linux process signals are mocked so these checks run on Windows too.
        with patch.object(bs, 'temperature', side_effect=[52, 52, 67, 63, 60, 69]), \
                patch.object(bs.subprocess, 'Popen') as launch, \
                patch.object(bs.time, 'sleep'), \
                patch.object(bs.signal, 'SIGSTOP', 19, create=True), \
                patch.object(bs.signal, 'SIGCONT', 18, create=True):
            proc = launch.return_value.__enter__.return_value
            proc.communicate.side_effect = [bs.subprocess.TimeoutExpired('hip', .075),
                                            (b'output', b'')]
            proc.returncode = 0
            self.assertEqual(bs.guarded(['hip'], b'data'), (b'output', b'', 69, 1))
            self.assertEqual([c.args[0] for c in proc.send_signal.call_args_list], [19, 18])

    def test_thermal_abort(self):
        with patch.object(bs, 'temperature', side_effect=[55, 55, 78]), \
                patch.object(bs.subprocess, 'Popen') as launch:
            proc = launch.return_value.__enter__.return_value
            proc.communicate.side_effect = bs.subprocess.TimeoutExpired('hip', .075, output=b'R ')
            proc.poll.return_value = None
            with self.assertRaisesRegex(RuntimeError, 'thermal stop'):
                bs.guarded(['hip'], b'data')
            proc.kill.assert_called_once_with()
            proc.send_signal.assert_not_called()

    def test_mismatch(self):
        ref = ([1, 2], b'hi', 1, {})
        other = ([2, 1], b'hi', 1, {})
        with patch.object(bs, 'measure', side_effect=[([ref]*4, {}), ([other]*4, {})]):
            with self.assertRaisesRegex(ValueError, 'generated IDs'):
                list(bs.bench('engine', 'weights', [1]))
