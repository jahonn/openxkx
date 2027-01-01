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

class SequenceGame:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.sent = []

    def send(self, cmd, wait=4.0):
        self.sent.append(cmd)
        if self.outputs:
            return self.outputs.pop(0)
        return ""


class YaoyuSlowMoveTests(unittest.TestCase):
    def test_repeats_same_direction_after_slow_move(self):
        g = SequenceGame(["你一脚深一脚浅地沿着京口渡向着西方走去，虽然不快，但离目标越来越近了。",
                          "西津渡口 - ", "西津渡口 - "])
        bot = y.YaoyuBot(g, data_dir=tempfile.mkdtemp(), sleep=lambda _: None)
        bot.linan_route(["w"], "西津渡口")
        self.assertEqual(g.sent[:2], ["w", "w"])
        self.assertEqual(bot.room, "西津渡口")

    def test_failed_linan_move_stops_before_next_direction(self):
        g = SequenceGame(["这个方向没有出路。", "京口渡 - "])
        bot = y.YaoyuBot(g, data_dir=tempfile.mkdtemp(), sleep=lambda _: None)
        with self.assertRaisesRegex(y.YaoyuError, "移动未成功"):
            bot.linan_route(["w", "se"], "祚德庙")
        self.assertEqual(g.sent, ["w", "look"])

    def test_slow_move_retry_limit(self):
        msg = "虽然不快，但离目标越来越近了。"
        g = SequenceGame([msg] * 6)
        bot = y.YaoyuBot(g, data_dir=tempfile.mkdtemp(), sleep=lambda _: None)
        with self.assertRaisesRegex(y.YaoyuError, "多次仍未完成"):
            bot.send("w")
        self.assertEqual(g.sent, ["w"] * 6)

class YaoyuReloginTests(unittest.TestCase):
    def test_quit_disables_automatic_replay_and_restores_setting(self):
        class LoginGame:
            auto_reconnect = True
            disconnected = False

            def __init__(self):
                self.sent = []
                self.quit_auto = None

            def send(self, cmd, wait=4.0):
                self.sent.append(cmd)
                if cmd == "quit":
                    self.quit_auto = self.auto_reconnect
                    self.disconnected = True
                if cmd == "look":
                    return "客店 - \n这是一家价钱低廉的客栈。客店的主人从不露面。"
                return ""

            def reconnect(self):
                return True

        g = LoginGame()
        bot = y.YaoyuBot(g, data_dir=tempfile.mkdtemp(), sleep=lambda _: None)
        bot.relogin()
        self.assertEqual(g.sent.count("quit"), 1)
        self.assertFalse(g.quit_auto)
        self.assertTrue(g.auto_reconnect)
        self.assertFalse(g.disconnected)

    def test_yangzhou_inn_returns_to_square(self):
        g = SequenceGame([])
        bot = y.YaoyuBot(g, data_dir=tempfile.mkdtemp(), sleep=lambda _: None)
        bot.room = "客店"
        bot.look_text = "客店 - \n这是一家价钱低廉的客栈。客店的主人从不露面。"
        calls = []
        bot.linan_route = lambda steps, expect: calls.append((steps, expect))
        self.assertTrue(bot.leave_yangzhou_inn())
        self.assertEqual(calls, [(["w", "s"], "中央广场")])
        bot.room = "客店"
        bot.look_text = "客店 - \n另一座城市的客店。"
        self.assertFalse(bot.leave_yangzhou_inn())

    def test_inn_to_jinyang_uses_square_to_carriage_route(self):
        g = SequenceGame([])
        bot = y.YaoyuBot(g, data_dir=tempfile.mkdtemp(), sleep=lambda _: None)
        bot.room = "客店"
        bot.look_text = "客店 - "
        bot.where = lambda: bot.room
        def leave():
            bot.room = "中央广场"
            return True
        bot.leave_yangzhou_inn = leave
        calls = []
        def walk(steps, expect=None):
            calls.append((steps, expect))
            raise y.YaoyuError("stop after checking route")
        bot.walk = walk
        with self.assertRaises(y.YaoyuError):
            bot.goto_jinyang_shop()
        self.assertEqual(calls, [(["s", "s", "w", "w"], "中原马车行")])
