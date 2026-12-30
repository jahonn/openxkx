"""Unit tests for quests.quanzhen_banggong using 顾清和 2026-12-29 10:41–17:53 logs."""
import tempfile
import unittest

from quests import quanzhen_banggong as b

GATE = """                            三清殿
                              ｜
                             宫门-----中原马车行
                              ↑
                             石阶
宫门 - ★
    这里是全真派重阳宫的宫门。
    这里明显的方向有 southdown、east 和 north。
    全真教道长 杂役道人(Zayi daoren)
"""
STAIRS = {
    1: "石阶 - \n    这里明显的方向有 northup 和 south。\n",
    2: "石阶 - \n    这里明显的方向有 southdown 和 north。\n",
    3: "石阶 - \n    这里明显的方向有 northup 和 southdown。\n",
    4: "石阶 - \n    这里明显的方向有 southeast 和 northup。\n",
    5: "石阶 - \n    这里明显的方向有 south 和 northwest。\n",
    6: "石阶 - \n    这里明显的方向有 north 和 southeast。\n",
    7: "石阶 - \n    这里明显的方向有 southeast、northwest 和 eastdown。\n",
}
DOWN = {1: "s", 2: "sd", 3: "sd", 4: "se", 5: "s", 6: "se", 7: "se"}
UP = {1: "nu", 2: "n", 3: "nu", 4: "nu", 5: "nw", 6: "n", 7: "nw"}
VILLAGE = "西村口 - ☆\n    这里明显的方向有 north、east 和 northwest。\n"
DINING = "斋堂 - \n    这里明显的出口有 south 和 north。\n"
CORRIDOR = "走廊 - \n    这里明显的方向有 north、east 和 west。\n"
HALL = "三清殿 - \n    这里明显的出口有 west、south、north、enter 和 east。\n"
PLATFORM = "崇玄台 - ★\n    这里明显的方向有 south、west、north 和 east。\n"

JOB = "你向杂役道人打听有关『job』的消息。\n杂役道人说道：「你去把从山下石阶到宫门的一段路去扫(sao)干净。」\n杂役道人给你一把大扫把。\n"
CLOSED = "杂役道人说道：「你的经验够多了，去别处看看吧。」\n"
REWARD = """杂役道人说道：「这么快就打扫完了？后生可畏啊。」
完成任务后，你被奖励了：
	一千八百二十八点经验；
	三千三百八十二点潜能；
	二千六百三十四点江湖声望。
	三点内力。
你已经通过全真派入门任务获得了一万二千一百七十七点经验，此任务为可选任务，不影响拜师。
""" + GATE
INV_HELD = "│            大扫把   (+1) [主兵]            [护腿] --                       │\n"
INV_BAG = "│江湖宝典(Jianghu baodian)                         大扫把(Da saoba)          │\n"


def hp_text(food=300, water=300):
    return "│【食物】 %d     / 320      │【潜能】 26671 │\n│【饮水】 %d     / 320      │【经验】 0 │\n" % (food, water)


class ParseTests(unittest.TestCase):
    def test_room_and_exits(self):
        self.assertEqual(b.room_name(GATE), "宫门")
        self.assertEqual(b.parse_exits(STAIRS[7]), frozenset({"southeast", "northwest", "eastdown"}))
        self.assertEqual(b.parse_exits(STAIRS[1]), frozenset({"northup", "south"}))

    def test_stair_segments(self):
        downs = []
        ups = []
        for seg in range(1, 8):
            info = b.stair_info(b.parse_exits(STAIRS[seg]))
            self.assertEqual(info[0], seg)
            downs.append(info[1])
            ups.append(info[2])
        self.assertEqual(downs, ["s", "sd", "sd", "se", "s", "se", "se"])
        self.assertEqual(list(reversed(ups)), ["nw", "n", "nw", "nu", "nu", "n", "nu"])
        self.assertIsNone(b.stair_info(b.parse_exits(GATE)))

    def test_job(self):
        self.assertEqual(b.classify_job(JOB), "assigned")
        self.assertEqual(b.classify_job(CLOSED), "closed")
        self.assertEqual(b.classify_job("这里没有这个人。\n"), "no_npc")

    def test_sweep(self):
        self.assertEqual(b.classify_sweep("你挥舞着大扫把，开始清扫这里的落叶。\n"), "sweeping")
        self.assertEqual(b.classify_sweep("这里已经被打扫的一尘不染了。\n"), "clean")
        self.assertEqual(b.classify_sweep("你正忙着呢。\n"), "busy")
        self.assertEqual(b.classify_sweep("什么？\n"), "cannot")

    def test_reward(self):
        r = b.parse_reward(REWARD)
        self.assertEqual(r["经验"], "一千八百二十八")
        self.assertEqual(r["潜能"], "三千三百八十二")
        self.assertEqual(r["江湖声望"], "二千六百三十四")
        self.assertEqual(r["累计入门任务经验"], "一万二千一百七十七")
        self.assertIsNone(b.parse_reward(GATE))

    def test_broom(self):
        self.assertTrue(b.has_broom(INV_BAG))
        self.assertFalse(b.broom_wielded(INV_BAG))
        self.assertTrue(b.broom_wielded(INV_HELD))

    def test_hp(self):
        self.assertEqual(b.parse_hp(hp_text(133, 0)), {"食物": 133, "饮水": 0, "潜能": 26671, "经验": 0})

    def test_speech_blocked(self):
        bot = b.BanggongBot(object(), data_dir=tempfile.mkdtemp(), sleep=lambda s: None)
        with self.assertRaises(b.BanggongError):
            bot.send("chat hi")


class FakeQuanzhen:
    """Seven stair segments; each needs two sweeps. Palace rooms for 斋堂."""

    PALACE = {
        ("宫门", "n"): ("三清殿", HALL),
        ("三清殿", "n"): ("崇玄台", PLATFORM),
        ("崇玄台", "e"): ("走廊", CORRIDOR),
        ("走廊", "e"): ("走廊2", CORRIDOR),
        ("走廊2", "n"): ("斋堂", DINING),
        ("斋堂", "s"): ("走廊2", CORRIDOR),
        ("走廊2", "w"): ("走廊", CORRIDOR),
        ("走廊", "w"): ("崇玄台", PLATFORM),
        ("崇玄台", "s"): ("三清殿", HALL),
        ("三清殿", "s"): ("宫门", GATE),
    }

    def __init__(self, closed=False, food=300, water=300, held=True):
        self.pos = 0  # 0 gate, 1..7 stairs, 8 village, or palace room name
        self.clean = set()
        self.progress = {}
        self.closed = closed
        self.food = food
        self.water = water
        self.held = held
        self.broom = True
        self.sent = []
        self.rewards = 0
        self.job = False
        self.zuo = 0

    def describe(self):
        if self.pos == 0:
            return GATE
        if self.pos == 8:
            return VILLAGE
        if isinstance(self.pos, int):
            return STAIRS[self.pos]
        return {"三清殿": HALL, "崇玄台": PLATFORM, "走廊": CORRIDOR, "走廊2": CORRIDOR, "斋堂": DINING}[self.pos]

    def send(self, cmd, wait=4.0):
        self.sent.append(cmd)
        if cmd == "look":
            return self.describe()
        if cmd == "hp":
            return hp_text(self.food, self.water)
        if cmd == "i":
            return INV_HELD if self.held else INV_BAG
        if cmd == "wield da saoba":
            self.held = True
            return "你双手把一柄大扫把握在手中。\n"
        if cmd == b.JOB_CMD:
            if self.closed:
                return CLOSED
            self.job = True
            return JOB
        if cmd == "zuo":
            self.zuo += 1
            self.food = self.water = 320
            return "你享用了斋堂提供的咸菜大黄鱼和沙枣，站起身来。\n"
        if cmd == "sao":
            if not isinstance(self.pos, int) or self.pos in (0, 8):
                return "什么？\n"
            if not self.held:
                return "什么？\n"
            if self.pos in self.clean:
                return "这里已经被打扫的一尘不染了。\n"
            self.progress[self.pos] = self.progress.get(self.pos, 0) + 1
            if self.progress[self.pos] >= 2:
                self.clean.add(self.pos)
            return "你挥舞着大扫把，开始清扫这里的落叶。\n"
        return self.move(cmd)

    def move(self, cmd):
        if isinstance(self.pos, str):
            nxt = self.PALACE.get((self.pos, cmd))
            if not nxt:
                return "这个方向没有出路。\n"
            self.pos = 0 if nxt[0] == "宫门" else nxt[0]
            return nxt[1]
        if self.pos == 0:
            if cmd == "sd":
                self.pos = 1
                return STAIRS[1]
            nxt = self.PALACE.get(("宫门", cmd))
            if nxt:
                self.pos = 0 if nxt[0] == "宫门" else nxt[0]
                return nxt[1]
            return "这个方向没有出路。\n"
        if self.pos == 8:
            if cmd == "nw":
                self.pos = 7
                return STAIRS[7]
            return "这个方向没有出路。\n"
        seg = self.pos
        if cmd == DOWN[seg]:
            self.pos = seg + 1
            return VILLAGE if self.pos == 8 else STAIRS[self.pos]
        if cmd == UP[seg]:
            if seg == 1:
                self.pos = 0
                if self.job and self.clean >= set(range(1, 8)):
                    self.job = False
                    self.rewards += 1
                    self.clean = set()
                    self.progress = {}
                    return REWARD
                return GATE
            self.pos = seg - 1
            return STAIRS[self.pos]
        return "这个方向没有出路。\n"


class RunTests(unittest.TestCase):
    def make(self, game, **kw):
        return b.BanggongBot(game, data_dir=tempfile.mkdtemp(), sleep=lambda s: None, **kw)

    def test_two_rounds(self):
        g = FakeQuanzhen(held=False)
        bot = self.make(g)
        res = bot.run(rounds=2)
        self.assertTrue(res["ok"])
        self.assertEqual(g.rewards, 2)
        self.assertEqual(len(res["rounds"]), 2)
        self.assertEqual(res["rounds"][0]["segments"], [1, 2, 3, 4, 5, 6, 7])
        self.assertIsNotNone(res["rounds"][1]["reward"])
        self.assertIn("wield da saoba", g.sent)
        self.assertEqual(g.pos, 0)

    def test_closed(self):
        g = FakeQuanzhen(closed=True)
        res = self.make(g).run(rounds=1)
        self.assertIn("closed", res)
        self.assertEqual(g.rewards, 0)
        self.assertNotIn("sao", g.sent)

    def test_supplies_use_dining_hall(self):
        g = FakeQuanzhen(food=100, water=0)
        res = self.make(g).run(rounds=1)
        self.assertTrue(res["ok"])
        self.assertGreaterEqual(g.zuo, 1)
        self.assertNotIn("drink", g.sent)

    def test_dry_run_sends_no_job(self):
        g = FakeQuanzhen()
        res = self.make(g).run(dry_run=True)
        self.assertTrue(res["ok"])
        self.assertNotIn(b.JOB_CMD, g.sent)

    def test_status(self):
        g = FakeQuanzhen()
        g.pos = 4
        st = self.make(g).status()
        self.assertEqual(st["room"], "石阶")
        self.assertEqual(st["stair_segment"], 4)


if __name__ == "__main__":
    unittest.main()
