"""Unit tests for common.free_train (zero-potential climb / read loops)."""
import json
import os
import tempfile
import unittest

from common import free_train as ft

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "free_train", "samples.json")

SKILLS_DODGE = """┌───技能列表(共三项)────────────┬──────┬───────┐
│技能                                          │描述        │级别/上限     │
├───一项基本功夫──────────────┼──────┼───────┤
│  基本轻功(dodge)                             │不堪一击    │    3.00/33   │
├───二项特殊功夫──────────────┼──────┼───────┤
│  金雁功(jinyan-gong)                         │不堪一击    │    1.00/33   │
└─────────────────────────────北大侠客行────┘"""

SKILLS_LIT = """│  读书写字(literate)                          │新学乍用    │    3.37/-    │
│  基本轻功(dodge)                             │不堪一击    │   12.85/96   │"""

HP_LOW = """┌───个人状态────────────┬──────────────────┐
│【精神】 125     / 125      [125%]    │【精力】 1043    / 100     (+   0)  │
│【气血】 106     / 110      [110%]    │【内力】 0       / 0       (+   0)  │
│【食物】 40      / 320      [缺食]    │【潜能】 34490                      │
│【饮水】 30      / 320      [缺水]    │【经验】 4147                       │
├───────────────────┴──────────────────┤
│【状态】 健康、极度疲倦                                                     │
└─────────────────────────────北大侠客行────┘"""


def samples():
    with open(FIX, encoding="utf-8") as f:
        return json.load(f)


class ParseTest(unittest.TestCase):
    def test_real_climb_reply(self):
        for s in samples()["climb tree"]:
            self.assertEqual(ft.classify_climb(s), "ok")

    def test_climb_failures(self):
        self.assertEqual(ft.classify_climb("什么？\n> "), "no_tree")
        self.assertEqual(ft.classify_climb("你现在正忙着呢。> "), "busy")

    def test_real_read_replies(self):
        kinds = {ft.classify_read(s) for s in samples()["du shu for 6"] + samples()["du shu for 20"]}
        self.assertTrue(kinds <= {"ok", "tired"}, kinds)
        self.assertIn("tired", kinds)

    def test_read_failures(self):
        self.assertEqual(ft.classify_read("这样会影响别的客人的。"), "no_read_here")
        self.assertEqual(ft.classify_read("你是个文盲，先学点文化(literate)吧。"), "illiterate")
        self.assertEqual(ft.classify_read("指令格式：du|study <物品id> for <次数>"), "bad_format")

    def test_real_sleep(self):
        kinds = [ft.classify_sleep(s) for s in samples()["sleep"]]
        self.assertTrue(all(k in ("asleep", "woke") for k in kinds), kinds)

    def test_hp_negative_water(self):
        hp = ft.parse_hp(samples()["hp"][0])
        self.assertEqual(hp["食物"], 0)
        self.assertEqual(hp["饮水"], -1)
        self.assertEqual(hp["饮水上限"], 300)

    def test_skills(self):
        self.assertEqual(ft.parse_skill(SKILLS_DODGE, "dodge"), 3.0)
        self.assertEqual(ft.parse_skill(SKILLS_LIT, "literate"), 3.37)
        self.assertIsNone(ft.parse_skill("你目前并没有学会任何技能。", "dodge"))


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class FakeBot:
    def __init__(self, mode="climb", level=10.0, gain=1.0, hp=None, tree=True, tired_every=None,
                 clock=None, seconds_per_cmd=5):
        self.mode = mode
        self.level = level
        self.gain = gain
        self.hp = hp or {"食物": 300, "饮水": 300}
        self.tree = tree
        self.tired_every = tired_every
        self.reads = 0
        self.sent = []
        self.clock = clock
        self.seconds = seconds_per_cmd
        self.asleep_pending = False

    def send(self, cmd, wait=4.0):
        self.sent.append(cmd)
        if self.clock:
            self.clock.t += self.seconds
        if cmd == "hp":
            return ("│【食物】 %d      / 320      [正常]    │【潜能】 1 │\n"
                    "│【饮水】 %d      / 320      [正常]    │【经验】 1 │\n") % (self.hp["食物"], self.hp["饮水"])
        if cmd == "skills":
            sid = "dodge" if self.mode == "climb" else "literate"
            return "│  技能(%s)                             │不堪一击    │   %.2f/50   │" % (sid, self.level)
        if cmd == "climb tree":
            if not self.tree:
                return "什么？"
            self.level += self.gain
            return "你小心翼翼的往上爬了一点，觉得头晕眼花，就赶紧爬了下来。\n你领悟出一些基本轻功方面的窍门。"
        if cmd == "look":
            return "中央广场 - \n    描述\n    大榕树(Rong shu)\n" if self.tree else "三秦客栈 - \n    描述\n"
        if cmd.startswith("du shu for"):
            self.reads += 1
            if self.tired_every and self.reads % self.tired_every == 0:
                return "你从身上拿出一本说文解字准备好好研读。\n你现在过于疲倦，无法专心下来研读新知。"
            self.level += self.gain
            return "你从身上拿出一本说文解字准备好好研读。\n你研读了六次有关读书写字的技巧，似乎有点心得。"
        if cmd == "sleep":
            self.asleep_pending = True
            return "你往床上一躺，开始睡觉。\n不一会儿，你就进入了梦乡。"
        if cmd.startswith("eat"):
            self.hp["食物"] = 300
            return "你拿起烤鸡腿咬了几口。"
        if cmd.startswith("drink"):
            self.hp["饮水"] = 300
            return "你拿起酒袋喝了几口。"
        return ""

    def pull(self):
        if self.asleep_pending:
            self.asleep_pending = False
            return "你一觉醒来，精神抖擞地活动了几下手脚。"
        return ""


class LoopTest(unittest.TestCase):
    def trainer(self, bot, **kw):
        kw.setdefault("data_dir_", tempfile.mkdtemp())
        kw.setdefault("use_fullme", False)
        clock = kw.pop("clock", None)
        if clock:
            kw["clock"] = clock
            kw["sleep"] = clock.sleep
        else:
            kw["sleep"] = lambda s: None
        return ft.FreeTrainer(bot, **kw)

    def test_climb_stops_at_target(self):
        bot = FakeBot("climb", level=47, gain=1)
        res = self.trainer(bot, mode="climb", target=50).run()
        self.assertEqual(res["reason"], "target_reached")
        self.assertGreaterEqual(res["level"], 50)
        self.assertEqual(bot.sent.count("climb tree"), 3)

    def test_climb_stops_when_not_at_tree(self):
        bot = FakeBot("climb", tree=False)
        res = self.trainer(bot, mode="climb").run()
        self.assertEqual(res["reason"], "not_at_tree")

    def test_read_sleeps_when_tired_and_stops_at_target(self):
        bot = FakeBot("read", level=98, gain=1, tired_every=2)
        res = self.trainer(bot, mode="read", target=101).run()
        self.assertEqual(res["reason"], "target_reached")
        self.assertIn("sleep", bot.sent)
        self.assertTrue(any(c.startswith("du shu for") for c in bot.sent))

    def test_max_minutes_exits(self):
        clock = FakeClock()
        bot = FakeBot("climb", level=1, gain=0.0, clock=clock, seconds_per_cmd=30)
        res = self.trainer(bot, mode="climb", target=50, max_minutes=2, clock=clock).run()
        self.assertEqual(res["reason"], "max_minutes")
        self.assertLess(clock.t, 2 * 60 + 120)

    def test_no_progress_stops(self):
        bot = FakeBot("climb", level=1, gain=0.0)
        res = self.trainer(bot, mode="climb", max_stall=5, check_every=100).run()
        self.assertEqual(res["reason"], "target_reached" if res["level"] >= 50 else "no_progress")
        self.assertEqual(res["reason"], "no_progress")

    def test_low_food_water_triggers_supply(self):
        bot = FakeBot("climb", level=49, gain=1, hp={"食物": 20, "饮水": 10})
        self.trainer(bot, mode="climb", target=50).run()
        self.assertTrue(any(c.startswith("eat") for c in bot.sent))
        self.assertTrue(any(c.startswith("drink") for c in bot.sent))

    def test_fullme_called_when_supply_low(self):
        calls = []
        bot = FakeBot("climb", level=49, gain=1, hp={"食物": 20, "饮水": 300})
        t = self.trainer(bot, mode="climb", target=50, fullme_solver=lambda b: calls.append(1) or True)
        t.use_fullme = True
        t.run()
        self.assertEqual(calls, [1])

    def test_stop_file(self):
        d = tempfile.mkdtemp()
        open(os.path.join(d, "free_train.stop"), "w").close()
        bot = FakeBot("climb", level=1)
        res = self.trainer(bot, mode="climb", data_dir_=d).run()
        self.assertEqual(res["reason"], "stop_file")
        self.assertNotIn("climb tree", bot.sent)

    def test_signal_stop(self):
        bot = FakeBot("climb", level=1)
        t = self.trainer(bot, mode="climb")
        t.request_stop()
        res = t.run()
        self.assertEqual(res["reason"], "signal")

    def test_log_written_to_data_dir(self):
        d = tempfile.mkdtemp()
        bot = FakeBot("climb", level=49, gain=1)
        self.trainer(bot, mode="climb", target=50, data_dir_=d).run()
        text = open(os.path.join(d, "free_train.log"), encoding="utf-8").read()
        self.assertIn("stop reason=target_reached", text)

    def test_openxkx_dir(self):
        d = tempfile.mkdtemp()
        old = os.environ.get("OPENXKX_DIR")
        os.environ["OPENXKX_DIR"] = d
        try:
            self.assertEqual(ft.data_dir(), d)
        finally:
            if old is None:
                os.environ.pop("OPENXKX_DIR", None)
            else:
                os.environ["OPENXKX_DIR"] = old

    def test_read_blocked_room_stops(self):
        class B(FakeBot):
            def send(self, cmd, wait=4.0):
                if cmd.startswith("du shu"):
                    self.sent.append(cmd)
                    return "这样会影响别的客人的。"
                return super().send(cmd, wait)
        bot = B("read", level=5)
        res = self.trainer(bot, mode="read").run()
        self.assertEqual(res["reason"], "no_read_here")


if __name__ == "__main__":
    unittest.main()
