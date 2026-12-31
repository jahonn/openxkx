"""Unit tests for quests.yaoyu using 顾清和 15 岁药浴 logs (2026-12-30 10:31–11:26)."""
import os
import tempfile
import unittest

from quests import yaoyu as y

NOTE_14 = """┌───────────────你的全部笔记📝────────────────┐
│[ 1]14岁时经历药浴                                                          │
└──────────────────────────────────────┘
"""
NOTE_15 = NOTE_14.replace("14岁", "15岁")
SCORE_15 = """│ 膂力：[  22]  悟性：[  20]  根骨：[  22]  身法：[  16]   │
│性别：男性        姻缘：未遇良人      │门忠：零                            │
│年龄：十五岁      生日：十二月二十九  │出师：无                            │
"""
INV_BEFORE = """│牛皮酒袋(Jiudai)×5      烤鸡腿(Bone)×9          烤鸡腿(Jitui)×3          │
│水壶(Pot)                                                                   │
│青锋剑(Qingfeng sword)   生甘草(Sheng gancao)     蛇床子(Shechuang zi)      │
│大扫把(Da saoba)         地骨皮(Digu pi)          说文解字(Shu)             │
│路引(Lu yin)             枸杞(Gouqi)                                        │
│白银×65                 铜板×14                                           │
"""
INV_NOW = """│白银×21                 铜板×14                                           │
│胡饼(Hu bing)×12        牛皮酒袋(Jiudai)         水壶(Pot)                 │
│说文解字(Shu)            枸杞(Gouqi)                                        │
"""
PAWN_GANCAO = """│im_190      │甘草(gancao)              │10铜                │1620        │
│im_342      │生甘草(sheng gancao)      │10铜                │13          │
└──────┴─────────────┴─────────扬州当铺────┘
"""
PAWN_DIGU = "│im_6        │地骨皮(digu pi)           │10铜                │61          │\n"
HAO_ALREADY = "你向郝巴打听有关『木桶』的消息。\n郝巴说道：“你不是刚从我这拿过木桶？”\n"
HAO_GAVE = "你向郝巴打听有关『木桶』的消息。\n郝巴说道：“泡澡用的大木桶我就交给你了。”\n"
TUB = """这是一个大木桶，可以用来泡澡(bath/xizao)。你可以往里面加(add)药材和(pour)热水。
木桶边缘印了个编号：4765532。
"""
TUB_SPRING = TUB + "一滩温泉水(Wenquan shui)\n"
POUR_WINE = "你把牛皮酒袋中的大约零成米酒倒进了大木桶里。\n这种米酒你也往大木桶里倒？\n"
POUR_SPRING = "你把水壶中的大约三成温泉水倒进了大木桶里。\n" * 3


class ParseTests(unittest.TestCase):
    def test_age(self):
        self.assertEqual(y.parse_age(SCORE_15), 15)
        self.assertEqual(y.parse_age("年龄：二十岁"), 20)
        self.assertEqual(y.parse_age("年龄：十四岁"), 14)
        self.assertIsNone(y.parse_age("nothing"))

    def test_gender_and_gengu(self):
        self.assertEqual(y.parse_gender(SCORE_15), "男")
        self.assertEqual(y.parse_gengu(SCORE_15), 22)

    def test_note(self):
        self.assertEqual(y.parse_note_baths(NOTE_14), [14])
        self.assertEqual(y.parse_note_baths(NOTE_15), [15])
        self.assertNotIn(15, y.parse_note_baths(NOTE_14))
        self.assertIn(15, y.parse_note_baths(NOTE_15))

    def test_inventory(self):
        inv = y.parse_inventory(INV_BEFORE)
        self.assertEqual(inv["生甘草"], 1)
        self.assertEqual(inv["地骨皮"], 1)
        self.assertEqual(inv["蛇床子"], 1)
        self.assertEqual(inv["枸杞"], 1)
        self.assertEqual(inv["酒袋"], 5)
        self.assertEqual(inv["水壶"], 1)
        self.assertEqual(inv["白银"], 65)
        self.assertEqual(y.missing_herbs(inv), [])
        now = y.parse_inventory(INV_NOW)
        self.assertEqual(now["酒袋"], 1)
        self.assertEqual(sorted(y.missing_herbs(now)), sorted(["生甘草", "地骨皮", "蛇床子"]))

    def test_pawn_list(self):
        self.assertEqual(y.parse_pawn_list(PAWN_GANCAO, "生甘草"), "im_342")
        self.assertEqual(y.parse_pawn_list(PAWN_GANCAO, "甘草"), "im_190")
        self.assertEqual(y.parse_pawn_list(PAWN_DIGU, "地骨皮"), "im_6")
        self.assertIsNone(y.parse_pawn_list(PAWN_GANCAO, "蛇床子"))
        self.assertIsNone(y.parse_pawn_list(PAWN_DIGU.replace("61", "0"), "地骨皮"))

    def test_hao(self):
        self.assertEqual(y.classify_hao(HAO_ALREADY), "already")
        self.assertEqual(y.classify_hao(HAO_GAVE), "gave")
        self.assertEqual(y.classify_hao("郝巴说道：“你好。”"), "other")

    def test_tub_and_pour(self):
        self.assertEqual(y.parse_tub_id(TUB), "4765532")
        self.assertEqual(y.classify_pour(POUR_WINE), "wine")
        self.assertEqual(y.classify_pour(POUR_SPRING), "spring")
        self.assertEqual(y.count_spring_pours(POUR_SPRING), 3)
        self.assertFalse(y.tub_has_spring(TUB))
        self.assertTrue(y.tub_has_spring(TUB_SPRING))

    def test_room_name(self):
        self.assertEqual(y.room_name("                          京兆府侧厅--京兆府\n京兆府侧厅 - \n"), "京兆府侧厅")
        self.assertEqual(y.room_name("中央广场 - ★\n"), "中央广场")

    def test_speech_blocked(self):
        bot = y.YaoyuBot(object(), data_dir=tempfile.mkdtemp(), sleep=lambda s: None)
        with self.assertRaises(y.YaoyuError):
            bot.send("chat hi")


class FakeGame:
    """Scripted bath-house game for prepare_tub / status."""

    def __init__(self, bags=5, note=NOTE_14, herbs=True):
        self.bags = bags
        self.note = note
        self.herbs = herbs
        self.sent = []
        self.added = []
        self.spring = 0
        self.tub_dropped = False

    def send(self, cmd, wait=4.0):
        self.sent.append(cmd)
        if cmd == "score":
            return SCORE_15
        if cmd == "note":
            return self.note
        if cmd == "look":
            return "男浴室 - \n"
        if cmd == "i":
            herbs = ("生甘草(Sheng gancao) 地骨皮(Digu pi) 蛇床子(Shechuang zi)" if self.herbs else "")
            bags = ("牛皮酒袋(Jiudai)×%d" % self.bags) if self.bags > 1 else ("牛皮酒袋(Jiudai)" if self.bags == 1 else "")
            return "│白银×40│\n│%s 水壶(Pot)│\n│%s│\n" % (bags, herbs)
        if cmd == "drop mu tong":
            self.tub_dropped = True
            return "你丢下一个大木桶。"
        if cmd == "look mu tong":
            return TUB_SPRING if self.spring else TUB
        if cmd.startswith("add "):
            self.added.append(cmd)
            return "你将一份药材放入大木桶。"
        if cmd == "drop jiudai":
            if self.bags:
                self.bags -= 1
                return "你丢下一个牛皮酒袋。"
            return "你身上没有这样东西。"
        if cmd == "pour tong":
            if self.bags:
                return POUR_WINE
            self.spring += 1
            return "你把水壶中的大约三成温泉水倒进了大木桶里。\n"
        return ""


def make(game):
    return y.YaoyuBot(game, data_dir=tempfile.mkdtemp(), sleep=lambda s: None)


class FlowTests(unittest.TestCase):
    def test_status_detects_not_bathed(self):
        st = make(FakeGame(note=NOTE_14)).status()
        self.assertEqual(st["age"], 15)
        self.assertFalse(st["bathed_this_age"])
        self.assertEqual(st["missing_herbs"], [])

    def test_run_skips_when_already_bathed(self):
        g = FakeGame(note=NOTE_15)
        res = make(g).run()
        self.assertTrue(res["ok"])
        self.assertIn("15岁", res["skipped"])
        self.assertNotIn("pour tong", g.sent)

    def test_dry_run_returns_plan(self):
        g = FakeGame(note=NOTE_14)
        res = make(g).run(dry_run=True)
        self.assertTrue(res["plan"])
        self.assertNotIn("gu qufu", g.sent)

    def test_prepare_drops_wine_bags_before_pouring(self):
        g = FakeGame(bags=5)
        prep = make(g).prepare_tub()
        self.assertEqual(prep["tub"], "4765532")
        self.assertEqual(prep["added"], ["蛇床子", "地骨皮", "生甘草"])
        self.assertGreaterEqual(prep["spring_pours"], 3)
        self.assertEqual(g.bags, 0)
        first_pour = g.sent.index("pour tong")
        drops = [i for i, c in enumerate(g.sent) if c == "drop jiudai"]
        self.assertEqual(len(drops), 5)
        self.assertLess(max(drops), first_pour)
        self.assertEqual([c for c in g.sent if c.startswith("add ")],
                         ["add zi to 4765532", "add pi to 4765532", "add sheng gancao to 4765532"])

    def test_wine_interception_drops_bags_and_retries(self):
        g = FakeGame(bags=0)
        bot = make(g)
        # Simulate a bag that inventory missed once: pour sees wine first.
        orig = g.send
        state = {"wine": True}

        def send(cmd, wait=4.0):
            if cmd == "pour tong" and state["wine"]:
                g.sent.append(cmd)
                state["wine"] = False
                g.bags = 1
                return POUR_WINE
            return orig(cmd, wait)
        g.send = send
        prep = bot.prepare_tub()
        self.assertGreaterEqual(prep["spring_pours"], 3)
        self.assertEqual(g.bags, 0)

    def test_missing_herb_stops_before_bath(self):
        g = FakeGame()
        orig = g.send

        def send(cmd, wait=4.0):
            if cmd.startswith("add pi"):
                g.sent.append(cmd)
                return "你身上没有这样东西。"
            return orig(cmd, wait)
        g.send = send
        with self.assertRaises(y.YaoyuError):
            make(g).prepare_tub()
        self.assertNotIn("xizao 4765532", g.sent)

    def test_hao_already_triggers_relogin(self):
        class HaoGame(FakeGame):
            def __init__(self):
                super().__init__()
                self.asked = 0
                self.has_tub = False
                self.logged = False

            def send(self, cmd, wait=4.0):
                if cmd == "ask hao about 木桶":
                    self.sent.append(cmd)
                    self.asked += 1
                    if self.logged:
                        self.has_tub = True
                        return HAO_GAVE
                    return HAO_ALREADY
                if cmd == "i":
                    base = super().send(cmd, wait)
                    return base + ("大木桶(Mu tong)\n" if self.has_tub else "")
                if cmd == "look":
                    self.sent.append(cmd)
                    return "药铺 - \n    郝巴\n"
                return super().send(cmd, wait)

        g = HaoGame()
        calls = []

        def relogin(bot):
            calls.append(1)
            g.logged = True
            bot.room = "三秦客栈"
            return bot.room

        bot = y.YaoyuBot(g, data_dir=tempfile.mkdtemp(), sleep=lambda s: None, relogin=relogin)
        bot.goto_jinyang_shop = lambda: None
        res = bot.get_tub()
        self.assertEqual(res["tub"], "got")
        self.assertEqual(res["relogins"], 1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(g.asked, 2)

    def test_data_dir_isolation(self):
        d = tempfile.mkdtemp()
        bot = y.YaoyuBot(FakeGame(), data_dir=d, sleep=lambda s: None)
        bot.log("x")
        self.assertTrue(os.path.exists(os.path.join(d, "yaoyu.log")))
        old = os.environ.get("OPENXKX_DIR")
        os.environ["OPENXKX_DIR"] = d
        try:
            import importlib
            mod = importlib.reload(y)
            self.assertEqual(mod.DATA_DIR, d)
        finally:
            if old is None:
                os.environ.pop("OPENXKX_DIR", None)
            else:
                os.environ["OPENXKX_DIR"] = old
            import importlib
            importlib.reload(y)


class HerbFallbackTests(unittest.TestCase):
    def simulate(self, linan_stock=True, initial_gouqi=False):
        class Game:
            def __init__(self):
                self.room = "中央广场"
                self.sent = []
                self.items = set(["生甘草", "地骨皮"])
                if initial_gouqi:
                    self.items.remove("地骨皮")
                    self.items.add("枸杞")
                    self.items.add("蛇床子")

            def send(self, cmd, wait=4.0):
                self.sent.append(cmd)
                if cmd == "look":
                    return self.room + " - \n"
                if cmd == "xiao gouqi":
                    self.items.remove("枸杞")
                    self.items.add("地骨皮")
                    return "你削去枸杞的根皮，得到一片地骨皮。"
                if cmd == "i":
                    names = {"生甘草": "生甘草(Sheng gancao)", "地骨皮": "地骨皮(Digu pi)",
                             "蛇床子": "蛇床子(Shechuang zi)", "枸杞": "枸杞(Gouqi)"}
                    return " ".join(names[x] for x in self.items)
                if cmd == "list 蛇床子" and self.room == "祚德庙" and linan_stock:
                    return "│im_359      │蛇床子(shechuang zi)      │5银                 │523         │"
                if cmd == "buy im_359":
                    self.items.add("蛇床子")
                    return "你向当铺买下一枚蛇床子。"
                if cmd.startswith("list "):
                    return ""
                return self.room + " - \n"

        g = Game()
        bot = make(g)

        def walk(steps, expect=None):
            for step in steps:
                bot.send(step)
            if expect:
                g.room = expect
            elif steps == ["w", "n"]:
                g.room = "中央广场"
            bot.room = g.room

        def route(steps, expect):
            for step in steps:
                bot.send(step)
            g.room = bot.room = expect

        def cross(northbound=False):
            g.room = bot.room = "扬子津" if northbound else "京口渡"

        bot.walk = walk
        bot.linan_route = route
        bot.cross_yangtze = cross
        return g, bot

    def test_yangzhou_out_of_stock_buys_in_linan_and_returns(self):
        g, bot = self.simulate()
        result = bot.buy_missing_herbs(["蛇床子"])
        self.assertEqual(result, {"蛇床子": "linan:im_359"})
        self.assertEqual(g.sent.count("buy im_359"), 1)
        self.assertEqual(g.room, "中央广场")

    def test_linan_out_of_stock_returns_and_stops(self):
        g, bot = self.simulate(linan_stock=False)
        with self.assertRaises(y.YaoyuError):
            bot.buy_missing_herbs(["蛇床子"])
        self.assertEqual(g.room, "中央广场")
        self.assertFalse(any(c.startswith("buy ") for c in g.sent))

    def test_uses_existing_gouqi_without_buying(self):
        g, bot = self.simulate(initial_gouqi=True)
        bot.buy_missing_herbs(["地骨皮"])
        self.assertIn("xiao gouqi", g.sent)
        self.assertFalse(any(c.startswith("buy ") or c.startswith("list ") for c in g.sent))

    def test_yangtze_crossing_retries_after_boat_unavailable(self):
        class Ferry:
            def __init__(self):
                self.asks = 0
                self.room = "京口渡"
                self.sent = []

            def send(self, cmd, wait=4.0):
                self.sent.append(cmd)
                if cmd == "ask liang about 过江":
                    self.asks += 1
                    return ""
                if cmd == "enter":
                    if self.asks < 2:
                        return "什么？"
                    self.room = "长江渡船"
                    return "长江渡船 - \n"
                if cmd == "look":
                    out = self.room + " - \n"
                    if self.room == "长江渡船":
                        self.room = "扬子津"
                    return out
                return ""

        f = Ferry()
        bot = make(f)
        bot.cross_yangtze(northbound=True)
        self.assertEqual(f.asks, 2)
        self.assertEqual(bot.room, "扬子津")


class SpringRouteTests(unittest.TestCase):
    def test_return_from_spring_uses_four_west_steps(self):
        rooms = ["金刚台", "官道", "东门", "东市", "小广场", "西市", "中原马车行"]
        expected = ["nu", "nw", "w", "w", "w", "w", "n"]
        self.assertEqual(y.SPRING_TO_XINYANG_STATION, expected)

    def test_resume_preserves_existing_spring_water(self):
        g = FakeGame()
        orig = g.send

        def send(cmd, wait=4.0):
            if cmd == "look pot":
                g.sent.append(cmd)
                return "水壶(Pot)\n里面装满了温泉水。"
            if cmd == "i":
                return orig(cmd, wait) + "大木桶(Mu tong)\n"
            return orig(cmd, wait)

        g.send = send
        bot = make(g)
        calls = []
        bot.ensure_supplies = lambda: calls.append("supplies")
        bot.fill_spring_water = lambda: calls.append("fill")
        bot.enter_bathhouse = lambda gender=None: calls.append("bathhouse")
        bot.bathe = lambda tub: calls.append("bathe")
        bot.run()
        self.assertEqual(calls, ["supplies", "bathhouse", "bathe"])


if __name__ == "__main__":
    unittest.main()
