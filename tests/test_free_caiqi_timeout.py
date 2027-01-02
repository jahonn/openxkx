import tempfile
import unittest

from menpai.wudang import free_caiqi as f
from tests.test_free_caiqi import FakeBot

DONE = "道长大脑一片空明，感觉一股热气在任督二脉盘旋，发现自己对道家炼气要诀又有了进一步的理解！"
PROGRESS = "道长正在慢慢采集阴阳交替先天混沌之气，一股真气沿着大周天慢慢归集丹田！"


class TimelineBot(FakeBot):
    def __init__(self, test, finish=None, messages=None, interleaved=None):
        super().__init__()
        self.test = test
        self.finish = finish
        self.messages = dict(messages or {})
        self.interleaved = dict(interleaved or {})
        self.started = None
        self.left_at = None
        self.checks = 0

    def sync(self):
        if self.started is not None and self.finish is not None:
            if self.test.t - self.started >= self.finish:
                self.done = True

    def send(self, cmd, **kw):
        self.sync()
        out = super().send(cmd, **kw)
        if cmd == "caiqi":
            self.started = self.test.t
        elif self.started is not None and cmd == "skills":
            self.checks += 1
            extra = self.interleaved.get(self.checks)
            if extra:
                advance, message = extra
                self.test.t += advance
                self.sync()
                out += "\n" + message
        elif self.started is not None and cmd == "nd" and self.left_at is None:
            self.left_at = self.test.t - self.started
        return out

    def wait_output(self, *args, **kw):
        begin = self.test.t - self.started
        self.test.t += 5
        self.sync()
        end = self.test.t - self.started
        lines = [PROGRESS]
        for at in sorted(self.messages):
            if begin < at <= end:
                lines.append(self.messages[at])
        return "\n".join(lines)


class FreeCaiqiTimeoutTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = 0
        self.logs = []

    def tearDown(self):
        self.tmp.cleanup()

    def run_bot(self, **kw):
        b = TimelineBot(self, **kw)
        def sleep(n):
            self.t += max(n, .1)
        j = f.FreeCaiqi(b, self.tmp.name, clock=lambda: self.t, sleep=sleep)
        j.log = self.logs.append
        return b, j.run()

    def test_other_player_early_completion_keeps_waiting_beyond_45_seconds(self):
        # 2027-01-02 17:20:51：约 9 秒后其他玩家输出完全相同的完成提示。
        b, r = self.run_bot(finish=65, messages={10: DONE, 65: DONE})
        self.assertTrue(r["ok"])
        self.assertTrue(r["home"])
        self.assertEqual(r["after"]["taoism"], 84.20)
        self.assertGreaterEqual(b.left_at, 65)
        self.assertLess(b.left_at, 80)
        self.assertEqual(b.cmds.count("caiqi"), 1)
        self.assertFalse(any("超时" in x for x in self.logs))

    def test_completion_during_state_query_is_retained(self):
        b, r = self.run_bot(
            finish=63,
            messages={60: DONE},
            interleaved={1: (3, DONE + "\n你的「道家养生术」进步了！")},
        )
        self.assertTrue(r["ok"])
        self.assertEqual(r["after"]["taoism"], 84.20)
        self.assertEqual(b.left_at, 63)
        self.assertEqual(b.checks, 2)

    def test_retained_other_player_message_does_not_count_as_success(self):
        b, r = self.run_bot(
            finish=110,
            messages={10: DONE, 110: DONE},
            interleaved={1: (1, DONE)},
        )
        self.assertTrue(r["ok"])
        self.assertGreaterEqual(b.left_at, 110)

    def test_missing_completion_message_recovered_by_attribute_check(self):
        b, r = self.run_bot(finish=65, messages={10: DONE})
        self.assertTrue(r["ok"])
        self.assertGreaterEqual(b.left_at, 65)
        self.assertLess(b.left_at, 80)

    def test_no_gain_timeout_is_failure(self):
        b, r = self.run_bot(messages={10: DONE, 70: DONE})
        self.assertFalse(r["ok"])
        self.assertEqual(r["reason"], "timeout")
        self.assertTrue(r["home"])
        self.assertEqual(b.node, f.HOME)
        self.assertGreaterEqual(b.left_at, f.GATHER_TIMEOUT)
        self.assertEqual(b.cmds.count("caiqi"), 1)
        self.assertFalse(any(x.startswith("采气完成：") for x in self.logs))

    def test_timeout_without_any_completion_message_is_failure(self):
        b, r = self.run_bot()
        self.assertFalse(r["ok"])
        self.assertEqual(r["reason"], "timeout")
        self.assertTrue(r["home"])
        self.assertGreaterEqual(b.left_at, f.GATHER_TIMEOUT)

    def test_gain_detected_by_final_check_is_success(self):
        b, r = self.run_bot(finish=150)
        self.assertTrue(r["ok"])
        self.assertEqual(r["after"]["taoism"], 84.20)


if __name__ == "__main__":
    unittest.main()
