import os
import tempfile
import unittest

from common import continuous_train as ct


ROOMS = {
    "square": "中央广场 -\n这里是扬州城的中心，一个很宽阔的广场。\n大榕树(Rong shu)",
    "north1": "扬州钱庄----北大街----客店\n北大街 -",
    "north2": "武庙----北大街----醉仙楼\n北大街 -",
    "restaurant": "北大街----醉仙楼\n醉仙楼 -",
    "inn": "北大街-----客店\n客店 -",
    "inn2": "客店二楼 -\n你正走在客店二楼的走廊上，可以听到呼呼的打鼾声。",
    "bed": "客店里间 -\n这是一间很大的客房，墙上放着，屋内有十几张小木床。",
    "south1": "赌场----南大街----当铺\n南大街 -",
    "south2": "春来茶馆----南大街----丽春院\n南大街 -",
    "tea": "春来茶馆 -\n你一走进来，就闻到一股茶香。",
    "station": "中原马车行 -\n这里是扬州当地的一家马车行。",
    "northgate": "城墙脚下-----北门-----城北军营\n北门 -",
    "bank": "扬州钱庄---北大街\n扬州钱庄 -\n钱庄老板「铁公鸡」钱眼开(Qian yankai)",
}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        self.t += 0.05
        return self.t

    def sleep(self, s):
        self.t += s


class FakeBot:
    def __init__(self):
        self.loc = "square"
        self.food = 300
        self.water = 300
        self.jitui = 2
        self.bones = 0
        self.weight_text = ""
        self.containers = {"jiudai": "water", "pot": "water"}
        self.money = 2000
        self.bank_money = 0
        self.overweight_at = None
        self.dodge = 28.0
        self.literate = 9.0
        self.age = "十五"
        self.potential = 140000
        self.cmds = []
        self.disconnected = False
        self.asleep = False
        self.no_shop = False
        self.no_water = False
        self.climb_reply = None
        self.read_reply = None
        self.gain = 0.1

    def pull(self):
        return ""

    def reconnect(self):
        self.disconnected = False
        return True

    def send(self, c, wait=4, **kw):
        self.cmds.append(c)
        if c == "look":
            return ROOMS[self.loc]
        if c in ("n", "s", "e", "w", "up", "down", "enter", "out"):
            for d, dest in ct.EDGES[self.loc]:
                if d == c:
                    self.loc = dest
                    if dest == "inn2" and c == "up":
                        self.money -= 200
                    return ROOMS[dest]
            return "这里没有这个方向。"
        if c == "hp":
            return ("│【食物】 %d / 320 [正常] │【潜能】 %d │\n"
                    "│【饮水】 %d / 320 [正常] │【经验】 109608 │\n"
                    "│【气血】 143 / 143 [100%%] │\n│【状态】 健康 │"
                    % (self.food, self.potential, self.water))
        if c == "hpbrief":
            return "#109.6K,%d,70,70,100,1405\n#143,143,%d,145,145,%d" % (
                self.potential, getattr(self, "qi", 143), getattr(self, "jing", 145))
        if c == "skills":
            return ("│ 读书写字(literate) │新学乍用 │ %.2f/- │\n"
                    "│ 基本轻功(dodge) │不堪一击 │ %.2f/98 │" % (self.literate, self.dodge))
        if c == "score 存款":
            gold, rem = divmod(self.bank_money, 10000)
            silver, coin = divmod(rem, 100)
            return "\n".join(["┌───存款详情───┐", "│金条：无 │", "│黄金：%d锭 │" % gold,
                             "│白银：%d两 │" % silver, "│铜板：%d枚 │" % coin, "└───┘"])
        if c.startswith("qu ") and c.endswith(" coin"):
            amt = int(c.split()[1])
            if self.loc != "bank" or self.bank_money < amt:
                return "你没有存那么多的钱。"
            self.bank_money -= amt
            self.money += amt
            return "你从银号里取出了一些铜板。"
        if c == "score":
            return "神行千里 顾清和(Changfengqz)\n│门派：全真派 护道 │师承：尹志平 │\n│年龄：%s岁 │" % self.age
        if c == "i":
            items = []
            if self.jitui:
                items.append("烤鸡腿(Jitui)×%d" % self.jitui)
            if self.bones:
                items.append("烤鸡腿(Bone)×%d" % self.bones)
            for k, name in (("jiudai", "牛皮酒袋(Jiudai)"), ("pot", "水壶(Pot)")):
                if self.containers.get(k):
                    items.append(name)
            items.append("说文解字(Shu)")
            w = ("，负重约四十斤，" + self.weight_text) if self.weight_text else ""
            return "你共携带十件器物%s。\n│白银×%d 铜板×%d │\n│%s │" % (
                w, self.money // 100, self.money % 100, " ".join(items))
        if c == "drop bone":
            if self.bones <= 0:
                return "你身上没有这样东西。"
            self.bones -= 1
            return "你丢下一根啃得精光的鸡腿骨头。"
        if c.startswith("qu ") and c.endswith(" silver"):
            if self.loc != "bank":
                return "这里没有钱庄。"
            amt = int(c.split()[1]) * 100
            if self.bank_money < amt:
                return "钱眼开说道：你在敝商号没有这么多存款。"
            self.bank_money -= amt
            self.money += amt
            return "你从钱庄取出了一些白银。"
        if c == "buy jitui":
            if self.loc != "restaurant" or self.no_shop:
                return "卖完了。"
            if self.overweight_at is not None and self.jitui >= self.overweight_at:
                return "你已经拿不动这么多东西了。"
            self.jitui += 1
            self.money -= 30
            return "你从店小二那里买下了一根烤鸡腿。"
        if c == "buy jiudai":
            self.containers["jiudai"] = "empty"
            self.money -= 20
            return "你从店小二那里买下了一个牛皮酒袋。"
        if c == "eat jitui":
            if not self.jitui:
                return "你身上没有jitui这种食物。"
            self.food = min(320, self.food + 40)
            return "你拿起烤鸡腿咬了几口。"
        if c.startswith("look "):
            k = c.split()[1]
            state = self.containers.get(k)
            if state == "water":
                return "里面装满了清水。"
            if state == "alcohol":
                return "里面装满了米酒。"
            return "里面是空的。"
        if c.startswith("drink "):
            k = c.split()[1]
            if self.containers.get(k) == "water":
                self.water = min(320, self.water + 60)
                return "你拿起水壶咕噜噜地喝了几口清水。"
            return "你喝了酒。"
        if c == "drink":
            self.water = 320
            return "你端起桌上的茶具喝了几口茶。"
        if c == "fillall":
            if self.no_water:
                return "这里没有地方可以装水。"
            for k, v in self.containers.items():
                if v:
                    self.containers[k] = "water"
            return "你将身上所有能装水的容器装满了清水。"
        if c == "climb tree":
            if self.climb_reply is not None:
                return self.climb_reply
            self.dodge += self.gain
            return "你小心翼翼的往上爬了一点。\n你领悟出一些基本轻功方面的窍门。"
        if c.startswith("du shu"):
            if self.read_reply:
                r = self.read_reply.pop(0)
                return r
            self.literate += 0.2
            return "你研读了八次有关读书写字的技巧，似乎有点心得。"
        if c == "sleep":
            return "你往床上一躺，开始睡觉。\n一觉醒来，精神抖擞。"
        if c == "save":
            return "存盘成功。"
        raise AssertionError("unexpected command " + c)


class ContinuousTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.bot = FakeBot()
        self.clock = Clock()

    def tearDown(self):
        self.tmp.cleanup()

    def trainer(self, **kw):
        args = dict(max_minutes=1, character="changfengqz",
                    sleep=self.clock.sleep, clock=self.clock)
        args.update(kw)
        t = ct.ContinuousTrainer(self.bot, self.dir, **args)
        t.location = self.bot.loc
        return t

    def halt(self, reason, fn):
        with self.assertRaises(ct.Halt) as e:
            fn()
        self.assertEqual(e.exception.reason, reason)

    def test_exhausted_food_is_bought_in_yangzhou(self):
        self.bot.food = 30
        self.bot.jitui = 0
        hp = self.trainer().maintain()
        self.assertGreaterEqual(hp["食物"], 288)
        self.assertIn("buy jitui", self.bot.cmds)
        self.assertEqual(self.bot.loc, "square")

    def test_empty_or_alcoholic_containers_refilled(self):
        self.bot.water = 40
        self.bot.containers = {"jiudai": "alcohol", "pot": "empty"}
        hp = self.trainer().maintain()
        self.assertGreaterEqual(hp["饮水"], 288)
        self.assertIn("fillall", self.bot.cmds)
        self.assertEqual(self.bot.loc, "square")

    def test_missing_containers_buys_one(self):
        self.bot.water = 40
        self.bot.containers = {}
        hp = self.trainer().maintain()
        self.assertIn("buy jiudai", self.bot.cmds)
        self.assertGreaterEqual(hp["饮水"], 288)

    def test_supply_failure_stops_safely(self):
        self.bot.food = 20
        self.bot.jitui = 0
        self.bot.no_shop = True
        r = self.trainer().run()
        self.assertEqual(r["reason"], "purchase_failed")
        self.assertNotIn("climb tree", self.bot.cmds)

    def test_no_money_stops(self):
        self.bot.food = 20
        self.bot.jitui = 0
        self.bot.money = 0
        r = self.trainer().run()
        self.assertEqual(r["reason"], "no_money")
        self.assertNotIn("climb tree", self.bot.cmds)

    def test_water_failure_stops(self):
        self.bot.water = 20
        self.bot.containers = {"jiudai": "empty", "pot": "empty"}
        self.bot.no_water = True
        original = self.bot.send

        def send(c, **kw):
            if c == "drink":
                self.bot.cmds.append(c)
                return "这里没有茶。"
            return original(c, **kw)
        self.bot.send = send
        r = self.trainer().run()
        self.assertEqual(r["reason"], "water_refill_failed")
        self.assertNotIn("climb tree", self.bot.cmds)

    def test_target_switches_to_reading(self):
        self.bot.dodge = 49.9
        t = self.trainer(max_minutes=2)
        r = t.run()
        self.assertEqual(r["reason"], "max_minutes")
        self.assertEqual(t.mode, "read")
        self.assertEqual(self.bot.cmds.count("climb tree"), 1)
        self.assertIn("du shu for 8", self.bot.cmds)

    def test_game_limit_switches_to_reading(self):
        self.bot.climb_reply = "你的「基本轻功」已经达到上限。"
        t = self.trainer()
        t.run()
        self.assertEqual(t.mode, "read")
        self.assertIn("du shu for 8", self.bot.cmds)

    def test_reading_sleeps_when_tired(self):
        self.bot.dodge = 50
        self.bot.read_reply = ["你现在过于疲倦，无法专心下来研读新知。"]
        t = self.trainer()
        t.run()
        self.assertIn("sleep", self.bot.cmds)
        self.assertGreater(self.bot.literate, 9)

    def test_age_stops_before_training(self):
        self.bot.age = "十六"
        r = self.trainer().run()
        self.assertEqual(r["reason"], "age_reached")
        self.assertNotIn("climb tree", self.bot.cmds)
        with open(os.path.join(self.dir, ct.LOG), encoding="utf8") as f:
            self.assertIn("age_reached", f.read())

    def test_stops_when_no_progress(self):
        self.bot.gain = 0
        r = self.trainer(max_minutes=30, max_stall=3).run()
        self.assertEqual(r["reason"], "no_progress")
        self.assertLess(self.bot.cmds.count("climb tree"), 20)

    def test_unknown_reply_stops(self):
        self.bot.climb_reply = ""
        r = self.trainer(max_minutes=30).run()
        self.assertEqual(r["reason"], "repeated_failure")

    def test_stop_file_and_signal(self):
        open(os.path.join(self.dir, ct.STOP), "w").close()
        self.assertEqual(self.trainer().run()["reason"], "stop_file")
        os.unlink(os.path.join(self.dir, ct.STOP))
        t = self.trainer()
        t.request_stop()
        self.assertEqual(t.run()["reason"], "signal")

    def test_forbidden_commands(self):
        t = self.trainer()
        for c in ("say hello", "chat hi", "kill man", "learn literacy", "study shu",
                  "climb tree; kill man", "fullme"):
            self.halt("forbidden_command", lambda c=c: t.send(c))
        self.assertEqual(self.bot.cmds, [])

    def test_wrong_character_and_potential(self):
        self.assertEqual(self.trainer(character="someone").run()["reason"], "wrong_character")
        t = self.trainer()
        t.get_hp()
        self.bot.potential -= 1
        self.halt("potential_decreased", t.get_hp)

    def test_navigation_mismatch_stops(self):
        t = self.trainer()
        self.halt("navigation_failed", lambda: t.move("n", "tea"))

    def test_room_identification_and_chat(self):
        for k, v in ROOMS.items():
            self.assertEqual(ct.identify(v), k)
        self.assertIsNone(ct.identify("中原马车行 -\n这里是曲阜当地的一家马车行。"))
        self.assertEqual(ct.clean("【北侠QQ群】某人：你已经达到上限\n>"), "")

    def test_verification_stops(self):
        self.bot.climb_reply = "http://fullme.pkuxkx.net/robot.php?filename=x"
        self.assertEqual(self.trainer().run()["reason"], "verification_required")

    def test_limited_reconnect(self):
        self.bot.disconnected = True
        t = self.trainer()
        original = self.bot.reconnect
        calls = []

        def reconnect():
            calls.append(1)
            self.bot.disconnected = True
            return False
        self.bot.reconnect = reconnect
        self.assertEqual(t.run()["reason"], "disconnected")
        self.assertEqual(len(calls), 1)


    def test_empty_bones_ignored_dropped_and_triggers_buy(self):
        self.bot.food = 169
        self.bot.jitui = 0
        self.bot.bones = 13
        hp = self.trainer().maintain()
        self.assertGreaterEqual(hp["食物"], 288)
        self.assertEqual(self.bot.bones, 0)
        self.assertIn("drop bone", self.bot.cmds)
        self.assertIn("buy jitui", self.bot.cmds)
        self.assertNotIn("eat bone", self.bot.cmds)
        self.assertEqual(self.bot.loc, "square")

    def test_food_count_excludes_empty_bones(self):
        inv = ct.inventory(
            "│你共携带二十九件器物，负重约四十斤，接近二成。│\n"
            "│白银×17 铜板×24 │\n"
            "│烤鸡腿(Bone)×13 牛皮酒袋(Jiudai) 水壶(Pot) │\n"
        "└────────北大侠客行────┘"
        )
        self.assertEqual(inv["bone"], 13)
        self.assertEqual(inv["jitui"], 0)
        self.assertEqual(ct.food_count(inv), 0)
        self.assertEqual(inv["weight_pct"], 20)

    def test_withdraw_from_bank_when_cash_low(self):
        self.bot.food = 100
        self.bot.jitui = 0
        self.bot.money = 10
        self.bot.bank_money = 3000
        hp = self.trainer().maintain()
        self.assertGreaterEqual(hp["食物"], 288)
        self.assertTrue(any(c.startswith("qu ") and c.endswith(" silver") for c in self.bot.cmds))
        self.assertIn("buy jitui", self.bot.cmds)
        self.assertEqual(self.bot.loc, "square")

    def test_buy_food_respects_weight_and_overweight_reply(self):
        self.bot.food = 100
        self.bot.jitui = 0
        self.bot.weight_text = "已达七成"
        self.bot.overweight_at = 3
        hp = self.trainer(buy_count=15).maintain()
        self.assertGreaterEqual(hp["食物"], 288)
        self.assertEqual(self.bot.cmds.count("buy jitui"), 4)
        self.assertEqual(self.bot.loc, "square")

    def test_short_preserves_bone_message(self):
        msg = ct.ContinuousTrainer.short("啃得精光的鸡腿骨头已经没什么好吃的了。")
        self.assertIn("啃得精光的鸡腿骨头", msg)

    def test_sleep_withdraws_from_bank_when_cash_low(self):
        self.bot.money = 50
        self.bot.bank_money = 2000
        t = self.trainer()
        t.location = "square"
        t.sleep_at_inn()
        self.assertTrue(any(c.startswith("qu ") for c in self.bot.cmds))
        self.assertEqual(self.bot.loc, "bed")


if __name__ == "__main__":
    unittest.main()
