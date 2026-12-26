"""Offline tests for common/chain_watch.py. Never touches the game connection."""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from common import chain_watch as cw  # noqa: E402


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class ChainWatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.clock = FakeClock()
        self.bots = {}
        self.starts = []
        self.keepalives = []
        self._log = cw.LOG_PATH
        cw.LOG_PATH = os.path.join(self.tmp, "chain_watch.log")
        self.w = cw.Watcher(wdq_minutes=180, bots_fn=lambda: dict(self.bots),
                            start_fn=self._start, keepalive_fn=lambda: self.keepalives.append(self.clock.t),
                            clock=self.clock, data_dir=self.tmp)

    def tearDown(self):
        cw.LOG_PATH = self._log

    def _start(self, kind):
        self.starts.append(kind)
        self.bots = {kind: [4242]}
        return 4242

    def tick(self, seconds=10):
        self.clock.t += seconds
        return self.w.step()

    def test_running_loop_is_left_alone(self):
        self.bots = {"wdq": [1]}
        for _ in range(30):
            self.assertEqual(self.tick(60), "busy")
        self.assertEqual(self.starts, [])
        self.assertEqual(self.keepalives, [])

    def test_loop_end_starts_next_quest_loop(self):
        self.bots = {"wdq": [1]}
        self.tick()
        self.bots = {}
        self.tick()
        # grace period: nothing started yet
        self.tick(20)
        self.assertEqual(self.starts, [])
        self.tick(30)
        self.assertEqual(self.starts, ["wdq"])

    def test_train_end_chains_to_quest_loop(self):
        self.bots = {"train": [2]}
        self.tick()
        self.bots = {}
        for _ in range(8):
            self.tick(10)
        self.assertEqual(self.starts, ["wdq"])

    def test_manual_restart_during_grace_wins(self):
        self.bots = {"wdq": [1]}
        self.tick()
        self.bots = {}
        self.tick()
        self.tick(20)
        self.bots = {"train": [9]}  # operator started training
        for _ in range(10):
            self.assertEqual(self.tick(10), "busy")
        self.assertEqual(self.starts, [])

    def test_keepalive_while_idle_before_grace_and_pause(self):
        open(os.path.join(self.tmp, "chain_watch.pause"), "w").close()
        self.bots = {"wdq": [1]}
        self.tick()
        self.bots = {}
        for _ in range(60):
            self.tick(10)
        self.assertEqual(self.starts, [])
        self.assertGreaterEqual(len(self.keepalives), 3)
        gaps = [b - a for a, b in zip(self.keepalives, self.keepalives[1:])]
        self.assertTrue(all(g <= cw.KEEPALIVE + 10 for g in gaps))
        self.assertLess(cw.KEEPALIVE, 9 * 60)

    def test_short_runs_back_off(self):
        self.bots = {}
        for _ in range(cw.MAX_SHORT_RUNS):
            for _ in range(8):
                self.tick(10)
            self.bots = {}  # segment died quickly
            self.tick(10)
        n = len(self.starts)
        self.assertEqual(n, cw.MAX_SHORT_RUNS)
        for _ in range(30):
            self.tick(10)
        self.assertEqual(len(self.starts), n)

    def test_running_bots_reads_proc(self):
        root = tempfile.mkdtemp()
        def mk(pid, args):
            os.mkdir(os.path.join(root, str(pid)))
            with open(os.path.join(root, str(pid), "cmdline"), "wb") as f:
                f.write(b"\0".join(a.encode() for a in args) + b"\0")
        mk(10, ["python3", "-u", "menpai/wudang/wdq.py", "loop", "180"])
        mk(11, ["python3", "/home/ubuntu/openxkx/menpai/wudang/train_wudang.py", "martial"])
        mk(12, ["bash", "-c", "tail menpai/wudang/wdq.py"])
        mk(13, ["python3", "-m", "common.chain_watch"])
        mk(14, ["python3", "-u", "-m", "menpai.wudang.wdq", "loop", "180"])
        mk(15, ["python3", "-m", "menpai.wudang.train_wudang", "martial"])
        mk(16, ["python3", "-u", "menpai/wudang/practice_combat.py"])
        got = cw.running_bots(root)
        self.assertEqual({k: sorted(v) for k, v in got.items()},
                         {"wdq": [10, 14], "train": [11, 15], "practice": [16]})


if __name__ == "__main__":
    unittest.main()
