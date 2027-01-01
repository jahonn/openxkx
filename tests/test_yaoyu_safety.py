import tempfile
import unittest
from unittest.mock import patch

from quests import yaoyu as y


class Game:
    def __init__(self, out):
        self.out = out
        self.sent = []

    def send(self, cmd, wait=4.0):
        self.sent.append(cmd)
        return self.out


class YaoyuSafetyTests(unittest.TestCase):
    def make(self, out):
        g = Game(out)
        return g, y.YaoyuBot(g, data_dir=tempfile.mkdtemp(), sleep=lambda _: None)

    def test_stop_on_verification_does_not_solve(self):
        g, bot = self.make("我看你是机器人吧，请完成验证。")
        bot.stop_on_verification = True
        with patch("common.fullme.solve_fullme") as solver:
            with self.assertRaisesRegex(y.YaoyuError, "verification_required"):
                bot.walk(["n", "e"])
            solver.assert_not_called()
        self.assertEqual(g.sent, ["n"])

    def test_death_stops_remaining_moves(self):
        g, bot = self.make("你气力耗尽，眼前一黑……师门弟子及时赶到，将你送入「三清养元殿」救治。")
        with self.assertRaisesRegex(y.YaoyuError, "死亡"):
            bot.walk(["n", "e"])
        self.assertEqual(g.sent, ["n"])

    def test_public_chat_does_not_stop(self):
        g, bot = self.make("【闲聊】某人: 师门弟子及时赶到，将你送入「三清养元殿」救治。\n中央广场 - ")
        bot.stop_on_verification = True
        bot.send("look")
        self.assertEqual(bot.room, "中央广场")
