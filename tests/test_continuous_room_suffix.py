import os
import re
import tempfile
import unittest

from common import continuous_train as ct
from tests.test_continuous_train import Clock, FakeBot, ROOMS


class MarkedBot(FakeBot):
    def __init__(self):
        super().__init__()
        self.tired = False

    def send(self, c, wait=4, **kw):
        if c == "sleep":
            self.tired = False
        out = super().send(c, wait=wait, **kw)
        if c in ("look", "n", "s", "e", "w", "up", "down", "enter", "out"):
            suffix = "★" if self.loc in ("inn", "inn2", "bed", "square") else "[晴朗]"
            out = re.sub(r"(?m)^([\u4e00-\u9fff]{1,12}) -$", r"\1 - " + suffix, out)
        if c == "hp" and self.tired:
            out = out.replace("【状态】 健康", "【状态】 健康、极度疲倦")
        return out


class RoomSuffixTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = Clock()
        self.bot = MarkedBot()

    def tearDown(self):
        self.tmp.cleanup()

    def trainer(self, **kw):
        args = dict(max_minutes=1, character="changfengqz",
                    sleep=self.clock.sleep, clock=self.clock)
        args.update(kw)
        t = ct.ContinuousTrainer(self.bot, self.tmp.name, **args)
        t.location = self.bot.loc
        return t

    def test_recorded_inn_reply(self):
        text = ("                           客店二楼\n"
                "                              〓\n"
                "                  北大街-----客店\n"
                "\x1b[1;33m客店 - ★\x1b[0m  \n"
                "    这是一家价钱低廉的客栈，生意非常兴隆。\n"
                "    这里明显的出口有 west 和 up。\n> \n")
        self.assertEqual(ct.identify(text), "inn")
        self.assertEqual(ct.room_title(text), "客店")
        self.assertEqual(ct.room_title("三秦客栈 - ★"), "三秦客栈")

    def test_all_rooms_with_suffixes(self):
        for k, room in ROOMS.items():
            for suffix in ("", " ", " ★", " ☆", " [晴朗]", " [秋风]", " ★ [秋雨]"):
                marked = re.sub(r"(?m)^([\u4e00-\u9fff]{1,12}) -$",
                                lambda m: m.group(0) + suffix, room)
                with self.subTest(room=k, suffix=suffix):
                    self.assertEqual(ct.identify(marked), k)
                    self.assertEqual(ct.room_title(marked), ct.ROOM_NAMES[k])

    def test_unknown_or_unmarked_rooms_still_rejected(self):
        self.assertIsNone(ct.identify("客店 - ★"))
        self.assertIsNone(ct.identify("北大街-----客店\n客店 - 未知文字"))
        self.assertIsNone(ct.identify("扬州钱庄----北大街----客店\n北大街 -\n城墙 - ★"))
        self.assertIsNone(ct.room_title("【江湖】某人：客店 - ★"))
        self.bot.loc = "north1"
        t = self.trainer()
        with self.assertRaises(ct.Halt) as e:
            t.move("n", "tea")
        self.assertEqual(e.exception.reason, "navigation_failed")

    def test_extreme_fatigue_sleeps_and_returns_to_square(self):
        self.bot.tired = True
        t = self.trainer()
        result = t.run()
        self.assertEqual(result["reason"], "max_minutes")
        cmds = self.bot.cmds
        for c in ("up", "enter", "sleep", "out", "down"):
            self.assertIn(c, cmds)
        self.assertEqual(cmds.count("sleep"), 1)
        self.assertGreater(cmds[cmds.index("sleep"):].count("climb tree"), 0)
        self.assertEqual(self.bot.loc, "square")
        with open(os.path.join(self.tmp.name, ct.LOG), encoding="utf8") as f:
            log = f.read()
        self.assertIn("角色疲倦，前往客店里间睡觉", log)
        self.assertIn("睡觉完成", log)
        self.assertEqual(self.bot.potential, 140000)

    def test_startup_in_marked_inn(self):
        self.bot.loc = "inn"
        t = self.trainer()
        t.location = None
        self.assertEqual(t.run()["reason"], "max_minutes")
        self.assertIn("climb tree", self.bot.cmds)

    def test_supply_and_reading_routes_with_marked_rooms(self):
        self.bot.loc = "inn"
        self.bot.food = 30
        self.bot.water = 30
        self.bot.jitui = 0
        self.bot.containers = {"jiudai": "empty", "pot": "empty"}
        t = self.trainer(buy_count=1)
        hp = t.maintain()
        self.assertGreaterEqual(hp["食物"], 288)
        self.assertGreaterEqual(hp["饮水"], 288)
        self.assertIn("buy jitui", self.bot.cmds)
        self.assertIn("fillall", self.bot.cmds)
        self.assertEqual(self.bot.loc, "square")
        t.go("bed")
        self.assertEqual(t.location, "bed")
        t.go("restaurant")
        self.assertEqual(t.location, "restaurant")

    def test_public_chat_links_do_not_trigger_verification(self):
        chat = "【江湖】某人在线发出红包，请到http://fullme.pkuxkx.net/robot.php?filename=x查询口令。"
        self.assertFalse(ct.verification(chat))
        self.assertFalse(ct.verification("> " + chat))
        self.assertTrue(ct.verification(chat + "\nhttp://fullme.pkuxkx.net/robot.php?filename=y"))
        self.assertTrue(ct.verification("怎么又是你！我看你是机器人吧。"))


if __name__ == "__main__":
    unittest.main()
