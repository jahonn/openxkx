import tempfile
import unittest

from quests import yaoyu as y


class BathFinishTests(unittest.TestCase):
    def test_waits_for_bathroom_after_empty_reply_and_recovers_bag(self):
        class Game:
            def __init__(self):
                self.sent = []
                self.looks = [
                     "你现在正在大木桶里面。",
                    "",
                    "你现在正在大木桶里面。",
                    "男浴室 - \n牛皮酒袋(Jiudai)",
                ]
                self.bag = True
                self.done = False

            def send(self, cmd, wait=4.0):
                self.sent.append(cmd)
                if cmd == "look":
                    if self.looks:
                        out = self.looks.pop(0)
                        if "男浴室" in out:
                            self.done = True
                        return out
                    return "男浴室 - " + ("\n牛皮酒袋(Jiudai)" if self.bag else "")
                if cmd == "get jiudai":
                    self.bag = False
                return ""

        g = Game()
        bot = y.YaoyuBot(g, data_dir=tempfile.mkdtemp(), sleep=lambda _: None)
        bot.bathe("123")
        self.assertNotIn("out", g.sent)
        self.assertIn("get jiudai", g.sent)
        self.assertFalse(g.bag)

    def test_timeout_does_not_dress_or_report_completion(self):
        class Game:
            def __init__(self):
                self.sent = []

            def send(self, cmd, wait=4.0):
                self.sent.append(cmd)
                return "你现在正在大木桶里面。" if cmd == "look" else ""

        g = Game()
        bot = y.YaoyuBot(g, data_dir=tempfile.mkdtemp(), sleep=lambda _: None)
        with self.assertRaisesRegex(y.YaoyuError, "等待超时"):
            bot.bathe("123", wait_minutes=0.5)
        self.assertNotIn("wear all", g.sent)
        self.assertNotIn("out", g.sent)
