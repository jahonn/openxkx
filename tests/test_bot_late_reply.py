"""Tests for Bot.wait_output echo-only handling and probe_alive late-reply recovery."""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from base.bot import Bot


class FakeClock:
    def __init__(self, start=1000.0):
        self.t = start

    def time(self):
        return self.t

    def sleep(self, dt):
        self.t += dt


class BotLateReplyTests(unittest.TestCase):
    def _make_bot(self):
        b = Bot.__new__(Bot)
        b.quiet = 0.5
        b.min_gap = 0.0
        b.last_send = 0.0
        b.allow_speech = False
        b.auto_reconnect = True
        b.disconnected = False
        b.asleep = False
        b._last_tick = 1000.0
        b.note = lambda *a, **kw: None
        b._settle_late_reply = lambda: None
        return b

    def test_wait_output_does_not_return_early_on_echo_only(self):
        """A local '>>> [ts] cmd' echo must not trigger the quiet/2s early return."""
        import base.bot as bot_mod
        clock = FakeClock(1000.0)
        b = self._make_bot()

        # Echo arrives immediately; actual server reply arrives at t=1003.2 (> 2.7s).
        events = [
            (1000.0, ">>> [2026-12-24 11:15:24] ask chongxu about quest\n"),
            (1003.2, "你向冲虚道长打听有关『quest』的消息。\n冲虚道长说道：「阵法演练」\n>\n"),
        ]
        idx = [0]

        def fake_pull():
            out = ""
            while idx[0] < len(events) and clock.t >= events[idx[0]][0]:
                out += events[idx[0]][1]
                idx[0] += 1
            return out

        b.pull = fake_pull
        orig_time, orig_sleep = bot_mod.time.time, bot_mod.time.sleep
        bot_mod.time.time = clock.time
        bot_mod.time.sleep = clock.sleep
        try:
            out = b.wait_output(maxwait=5.0, quiet=0.9)
        finally:
            bot_mod.time.time = orig_time
            bot_mod.time.sleep = orig_sleep

        self.assertIn("阵法演练", out)

    def test_extract_late_reply_recovers_delayed_turnin_before_look(self):
        probe_out = (
            ">>> [2026-12-24 11:08:57] look\n"
            "你向冲虚道长打听有关『success』的消息。\n"
            "冲虚道长对道兄拱了拱手，由于你在炼丹任务中的表现特奖励：\n"
            "      一百六十三点经验。\n"
            "      五十九点潜能。\n"
            "冲虚道长说道：「你非常出色地完成了炼丹任务。」\n"
            "> 十方堂 - ★\n"
            "    这里是紫霄宫的朝拜殿——十方堂。\n"
            "    这里明显的方向有 east 和 north。\n"
            ">\n"
        )
        late = Bot._extract_late_reply(probe_out)
        self.assertIn("一百六十三点经验", late)
        self.assertIn("完成了炼丹任务", late)
        self.assertNotIn("十方堂", late)

    def test_extract_late_reply_ignores_plain_look_and_trailing_chat(self):
        plain_look = (
            ">>> [2026-12-24 11:08:57] look\n"
            "十方堂 - ★\n"
            "    这里是紫霄宫的朝拜殿——十方堂。\n"
            "    这里明显的方向有 east 和 north。\n"
            ">\n"
            "【北侠QQ群】路人: 聊天\n"
        )
        self.assertEqual(Bot._extract_late_reply(plain_look), "")

    def test_send_attaches_late_reply_captured_by_probe_alive(self):
        b = self._make_bot()
        b.pull = lambda: ""
        b._raw_send = lambda cmd, secret=False: {"ok": True}
        b.wait_output = lambda wait=6.0, until=None, quiet=None: ">>> [2026-12-24 11:08:54] ask chongxu about success\n"
        b.check_stall = lambda: False

        def fake_probe():
            b._last_probe_out = (
                ">>> [2026-12-24 11:08:57] look\n"
                "你向冲虚道长打听有关『success』的消息。\n"
                "冲虚道长说道：「你非常出色地完成了炼丹任务。」\n"
                "> 十方堂 - ★\n"
                "    这里明显的方向有 north。\n"
                ">\n"
            )
            return True

        b.probe_alive = fake_probe
        out = b.send("ask chongxu about success", wait=4.0, quiet=0.8)
        self.assertIn("完成了炼丹任务", out)
        self.assertNotIn("十方堂", out)


if __name__ == "__main__":
    unittest.main()
