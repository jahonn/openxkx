
import os
import tempfile
import unittest

from common import continuous_train as ct
from test_continuous_train import Clock, FakeBot


class SupplyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.bot = FakeBot()
        self.clock = Clock()
        self.t = ct.ContinuousTrainer(
            self.bot, self.dir, max_minutes=30, character="changfengqz",
            buy_count=3, sleep=self.clock.sleep, clock=self.clock)
        self.t.location = "square"

    def tearDown(self):
        self.tmp.cleanup()

    def inject(self, rules):
        original = self.bot.send
        remaining = {k: list(v) for k, v in rules.items()}

        def send(c, **kw):
            if remaining.get(c):
                value = remaining[c].pop(0)
                if value == "lost":
                    original(c, **kw)
                    return ""
                self.bot.cmds.append(c)
                return value
            return original(c, **kw)
        self.bot.send = send

    def log(self):
        with open(os.path.join(self.dir, ct.LOG), encoding="utf8") as f:
            return f.read()

    def test_food_drops_below_threshold_while_drinking(self):
        self.bot.food = 179
        self.bot.water = 172
        self.bot.jitui = 12
        original = self.bot.send
        drinks = []

        def send(c, **kw):
            out = original(c, **kw)
            if c.startswith("drink "):
                self.bot.food -= 2
                drinks.append(c)
                self.bot.water = min(320, 172 + 28 * len(drinks))
            return out
        self.bot.send = send
        hp = self.t.maintain()
        self.assertIn("eat jitui", self.bot.cmds)
        self.assertGreaterEqual(hp["食物"], 288)
        self.assertGreaterEqual(hp["饮水"], 288)

    def test_water_drops_below_threshold_during_food_trip(self):
        self.bot.food = 100
        self.bot.water = 179
        self.bot.jitui = 0
        original = self.bot.send

        def send(c, **kw):
            out = original(c, **kw)
            if c == "buy jitui":
                self.bot.water = 160
            return out
        self.bot.send = send
        hp = self.t.maintain()
        self.assertGreaterEqual(hp["食物"], 288)
        self.assertGreaterEqual(hp["饮水"], 288)
        self.assertEqual(self.bot.loc, "square")

    def test_throttled_hp_retries_and_logs_each_reply(self):
        msg = "你用HP太频繁了，请尽量使用hpbrief命令，节约系统资源，谢谢。"
        self.bot.food = 100
        self.inject({"hp": [msg, msg, msg]})
        hp = self.t.maintain()
        self.assertGreaterEqual(hp["食物"], 288)
        self.assertEqual(self.log().count(msg), 3)

    def test_persistent_hp_failure_contains_reply(self):
        msg = "你用HP太频繁了，请尽量使用hpbrief命令，节约系统资源，谢谢。"
        self.inject({"hp": [msg] * 10})
        with self.assertRaises(ct.Halt) as e:
            self.t.maintain()
        self.assertEqual(e.exception.reason, "hp_unavailable")
        self.assertIn(msg, e.exception.detail)

    def test_partial_inventory_is_not_treated_as_empty(self):
        partial = "│你共携带二十八件器物，负重约四十二斤，接近二成。│\n│白银×12 │"
        with self.assertRaises(ct.Halt):
            ct.inventory(partial)
        self.bot.food = 100
        self.inject({"i": [partial]})
        self.t.maintain()
        self.assertNotIn("buy jitui", self.bot.cmds)
        self.assertIn(partial.replace("\n", " "), self.log())

    def test_busy_eating_and_drinking_recover(self):
        self.bot.food = 100
        self.bot.water = 100
        self.inject({"eat jitui": ["你正忙着呢。", ""],
                     "drink jiudai": ["系统喘气中。。。"]})
        hp = self.t.maintain()
        self.assertGreaterEqual(hp["食物"], 288)
        self.assertGreaterEqual(hp["饮水"], 288)
        self.assertIn("你正忙着呢。", self.log())
        self.assertIn("<空回复>", self.log())
        self.assertIn("系统喘气中。。。", self.log())

    def test_fatigue_blocking_supply_sleeps_then_retries(self):
        self.bot.food = 100
        self.inject({"eat jitui": ["你过于疲倦，无法进食。"]})
        hp = self.t.maintain()
        self.assertIn("sleep", self.bot.cmds)
        self.assertGreaterEqual(hp["食物"], 288)

    def test_last_food_and_bones_trigger_purchase(self):
        self.bot.food = 100
        self.bot.jitui = 0
        self.bot.bones = 2
        self.inject({"drop bone": ["你正忙着呢。"]})
        hp = self.t.maintain()
        self.assertEqual(self.bot.bones, 0)
        self.assertEqual(self.bot.cmds.count("buy jitui"), 3)
        self.assertIn("eat jitui", self.bot.cmds)
        self.assertGreaterEqual(hp["食物"], 288)
        self.assertEqual(self.bot.loc, "square")

    def test_busy_purchase_and_bank_withdraw_retry(self):
        self.bot.food = 100
        self.bot.jitui = 0
        self.bot.money = 0
        self.bot.bank_money = 3000
        self.inject({"qu 10 silver": ["你正忙着呢。"],
                     "buy jitui": ["你现在正忙着呢。"]})
        self.t.maintain()
        self.assertEqual(self.t.purchases, 3)
        self.assertEqual(self.bot.bank_money, 2000)
        self.assertIn("你正忙着呢。", self.log())
        self.assertEqual(self.bot.loc, "square")

    def test_lost_purchase_and_withdrawal_replies_do_not_duplicate(self):
        self.bot.food = 100
        self.bot.jitui = 0
        self.bot.money = 0
        self.bot.bank_money = 3000
        self.inject({"qu 10 silver": ["lost"], "buy jitui": ["lost"]})
        self.t.maintain()
        self.assertEqual(self.bot.cmds.count("buy jitui"), 3)
        self.assertEqual(self.bot.cmds.count("qu 10 silver"), 1)
        self.assertEqual(self.t.purchases, 3)

    def test_bank_lower_amount_fallback(self):
        self.bot.money = 0
        self.bot.bank_money = 500
        inv = self.t.ensure_money(450)
        self.assertEqual(inv["money"], 500)
        self.assertEqual([c for c in self.bot.cmds if c.startswith("qu ")],
                         ["qu 10 silver", "qu 5 silver"])

    def test_missing_containers_retry_purchase(self):
        self.bot.water = 50
        self.bot.containers = {}
        self.inject({"buy jiudai": ["你正忙着呢。"],
                     "fillall": ["系统喘气中。。。"]})
        hp = self.t.maintain()
        self.assertGreaterEqual(hp["饮水"], 288)
        self.assertEqual(self.bot.cmds.count("buy jiudai"), 2)
        self.assertEqual(self.bot.loc, "square")

    def test_full_empty_container_description_and_busy_lookup(self):
        self.bot.containers = {"jiudai": "empty"}
        self.bot.water = 50
        empty = ("牛皮酒袋(Jiudai) ◇容器、水类◇\n"
                 "一个用来装米酒的大酒袋，大概装得八、九升的酒。可以在茶馆统一装水(fillall)。\n"
                 "大致看来，牛皮酒袋似乎是一个尺寸为微（三寸至一尺五）的不规则形态皮革，内有中空。")
        self.inject({"look jiudai": ["你正忙着呢。", empty]})
        hp = self.t.maintain()
        self.assertIn("fillall", self.bot.cmds)
        self.assertGreaterEqual(hp["饮水"], 288)

    def test_return_navigation_retries_busy_move(self):
        self.bot.food = 100
        self.bot.jitui = 0
        self.inject({"w": ["你正忙着呢。"]})
        self.t.maintain()
        self.assertEqual(self.bot.loc, "square")
        self.assertIn("你正忙着呢。", self.log())

    def test_delayed_move_does_not_repeat_direction(self):
        self.inject({"n": ["lost"]})
        self.t.go("north1")
        self.assertEqual(self.bot.loc, "north1")
        self.assertEqual(self.bot.cmds.count("n"), 1)

    def test_unknown_location_never_moves(self):
        self.inject({"look": [""] * 7})
        with self.assertRaises(ct.Halt) as e:
            self.t.go("restaurant")
        self.assertEqual(e.exception.reason, "unknown_location")
        self.assertFalse(any(c in ("n", "s", "e", "w") for c in self.bot.cmds))

    def test_switch_to_reading_restocks_before_entering_inn(self):
        self.bot.dodge = 49.9
        self.bot.jitui = 0
        self.t.max_minutes = 5
        result = self.t.run()
        self.assertEqual(result["reason"], "max_minutes")
        cmds = self.bot.cmds
        self.assertIn("buy jitui", cmds)
        self.assertLess(cmds.index("buy jitui"), cmds.index("enter"))
        self.assertLess(cmds.index("buy jitui"), cmds.index("du shu for 8"))
        self.assertEqual(self.bot.loc, "bed")

    def test_switch_to_reading_replenishes_low_food(self):
        self.bot.dodge = 49.9
        self.bot.jitui = 0
        original = self.bot.send

        def send(c, **kw):
            out = original(c, **kw)
            if c == "climb tree":
                self.bot.food = 120
                self.bot.water = 120
            return out
        self.bot.send = send
        self.t.max_minutes = 5
        self.t.run()
        cmds = self.bot.cmds
        self.assertLess(cmds.index("eat jitui"), cmds.index("du shu for 8"))
        self.assertGreaterEqual(self.bot.food, 288)
        self.assertGreaterEqual(self.bot.water, 288)

    def test_reading_supply_returns_to_inner_room(self):
        self.t.mode = "read"
        self.t.location = self.bot.loc = "bed"
        self.bot.food = 100
        self.bot.jitui = 0
        self.t.maintain()
        self.assertEqual(self.bot.loc, "bed")
        self.assertIn("eat jitui", self.bot.cmds)

    def test_failure_log_filters_chat_and_links(self):
        self.t.log_failure("i", "【江湖】某人：秘密聊天\n你正忙着呢。 https://example.com/token")
        text = self.log()
        self.assertNotIn("秘密聊天", text)
        self.assertNotIn("example.com", text)
        self.assertIn("你正忙着呢。", text)


if __name__ == "__main__":
    unittest.main()
