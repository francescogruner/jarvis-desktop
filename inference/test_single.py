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

    def test_mismatch(self):
        ref = ([1, 2], b'hi', 1, {})
        other = ([2, 1], b'hi', 1, {})
        with patch.object(bs, 'measure', side_effect=[([ref]*4, {}), ([other]*4, {})]):
            with self.assertRaisesRegex(ValueError, 'generated IDs'):
                list(bs.bench('engine', 'weights', [1]))
