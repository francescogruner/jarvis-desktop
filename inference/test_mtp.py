"""Exact output comparison must fail closed even when rendered text happens to match."""
import copy
import unittest
from bench_mtp import parse, compare
from resident import Resident
from local_api import Worker


class Pair(unittest.TestCase):
    def setUp(self):
        self.base = parse(
            b'R {}\nT 0 34\nM {"lanes":1,"tokens":1,"streams":[{"n":1,"eos":1}],'
            b'"accepted":0,"drafted":0,"decode_tps":0}\n', b'id 19\nid 248044\n', 1)
        self.fast = copy.deepcopy(self.base)
        self.fast[0][3]['drafted'] = 3

    def test_exact(self):
        self.assertEqual(compare(self.base, self.fast)[0]['tokens'], 1)

    def test_changed_eog(self):
        self.fast[0][0][-1] += 1
        with self.assertRaises(ValueError):
            compare(self.base, self.fast)

    def test_changed_output(self):
        self.fast[0][0][0] = 24
        with self.assertRaises(ValueError):
            compare(self.base, self.fast)

    def test_short_trace(self):
        with self.assertRaises(ValueError):
            parse(b'T 0 34\nM {"lanes":1,"tokens":1,"streams":[{"n":1,"eos":1}]}\n',
                  b'id 19\n', 1)

    def test_no_proposals(self):
        with self.assertRaises(ValueError):
            compare(self.base, self.base)

    def test_opt_in(self):
        self.assertNotIn('--mtp', Worker('bin','model',True).args)
        self.assertIn('--mtp', Worker('bin','model',False,mtp=True).args)
        args = Resident('bin','model','test',lanes=1,ctx=512,mtp=True).args
        self.assertIn('--mtp', args)
        self.assertNotIn('--int8', args)
        with self.assertRaises(ValueError):
            Resident('bin','model','test',lanes=2,mtp=True)
