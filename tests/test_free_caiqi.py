
import os
import tempfile
import unittest

from menpai.wudang import free_caiqi as f

def desc(node):
    name = f.NAMES[node]
    ex = "north"
    if node == f.HOME:
        ex = "west"
    elif name == "山路":
        ex = {
            "o7": "northwestup、southeast",
            "o8": "northeastdown、northwest、southwestup、westup",
            "o11": "east、north、southup",
        }[node]
    return "%s - ★\n    这里明显的出口有 %s。\n>" % (name, ex)


class FakeBot:
    def __init__(self, period="正午", start=f.HOME):
        self.node = start
        self.period = period
        self.cmds = []
        self.pending = []
        self.pot = 477
        self.food = 280
        self.done = False

    def send(self, cmd, **kw):
        self.cmds.append(cmd)
        if cmd == "look":
            return desc(self.node)
        if cmd == "time":
            return "│☆侠纪年☆一八四六年十一月十五日%s时分                    │" % self.period
        if cmd == "hp":
            return ("│【精神】 243 / 243 [100%%] │【精力】 2322 / 1161 (+ 0) │\n"
                    "│【气血】 621 / 621 [100%%] │【内力】 2300 / 1150 (+ 25) │\n"
                    "│【食物】 %d / 300 [正常] │【潜能】 %d │\n"
                    "│【饮水】 300 / 300 [正常] │【经验】 74676 │\n"
                    "│【状态】 健康 │") % (self.food, self.pot)
        if cmd == "skills":
            return "│  道家养生术(taoism) │初窥门径 │ %s/- │\n共使用了14.5个技能槽位" % ("84.20" if self.done else "83.76")
        if cmd == "caiqi":
            assert f.NAMES[self.node] == f.PEAK
            self.pending.append("道兄大脑一片空明，发现自己对道家炼气要诀又有了进一步的理解！")
            return "道兄面向东南，开始进行午时采气！"
        for c, nxt in f.GRAPH[self.node]:
            if c == cmd:
                self.node = nxt
                return desc(nxt)
        return "什么？"

    def wait_output(self, *args, **kw):
        if self.pending:
            self.done = True
            return self.pending.pop(0)
        return ""


class FreeCaiqiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = 0

    def tearDown(self):
        self.tmp.cleanup()

    def sleep(self, n):
        self.t += max(n, 0.1)

    def job(self, bot, **kw):
        j = f.FreeCaiqi(bot, self.tmp.name, clock=lambda: self.t, sleep=self.sleep, **kw)
        j.log = lambda msg: None
        return j

    def test_actual_hp_and_skill_parsing(self):
        b = FakeBot()
        j = self.job(b)
        st = j.state()
        self.assertEqual(st["exp"], 74676)
        self.assertEqual(st["pot"], 477)
        self.assertEqual(st["food"], 280)
        self.assertEqual(st["taoism"], 83.76)

    def test_full_round_trip(self):
        b = FakeBot()
        r = self.job(b).run()
        self.assertTrue(r["ok"])
        self.assertTrue(r["home"])
        self.assertEqual(b.node, f.HOME)
        self.assertEqual(r["after"]["pot"], 477)
        self.assertEqual(r["after"]["taoism"], 84.20)
        self.assertFalse(any(c.startswith(("ask", "xue", "kill", "say")) for c in b.cmds))

    def test_shangwu_is_not_open_period(self):
        # 2026-12-31 16:45 实测：晌午早于正午，天柱峰下采气返回「仅子午两个时辰能够进行采气！」
        self.assertFalse(f.is_open("晌午"))
        self.assertTrue(f.is_open("正午"))
        self.assertTrue(f.is_open("午夜"))
        b = FakeBot(period="晌午")
        r = self.job(b).run()
        self.assertEqual(r["reason"], "outside_time")
        self.assertEqual(b.node, f.HOME)
        self.assertNotIn("caiqi", b.cmds)

    def test_outside_time_does_not_leave(self):
        b = FakeBot(period="下午")
        r = self.job(b).run()
        self.assertEqual(r["reason"], "outside_time")
        self.assertEqual(b.node, f.HOME)
        self.assertNotIn("caiqi", b.cmds)

    def test_wait_at_peak(self):
        b = FakeBot(period="下午")
        j = self.job(b)
        original = j.sleep

        def sleep(n):
            original(n)
            if f.NAMES[b.node] == f.PEAK and self.t > 25:
                b.period = "午夜"
        j.sleep = sleep
        r = j.run(wait_minutes=2, wait_at_peak=True)
        self.assertTrue(r["ok"])
        self.assertEqual(b.node, f.HOME)

    def test_wait_timeout_returns_home(self):
        b = FakeBot(period="下午")
        r = self.job(b).run(wait_minutes=.5, wait_at_peak=True)
        self.assertFalse(r["ok"])
        self.assertTrue(r["home"])
        self.assertNotIn("caiqi", b.cmds)

    def test_low_food_prevents_departure(self):
        b = FakeBot()
        b.food = 10
        with self.assertRaises(f.Stop):
            self.job(b).run()
        self.assertEqual(b.node, f.HOME)

    def test_stop_request_returns_home(self):
        b = FakeBot(start=f.NAMES_PEAK)
        j = self.job(b)
        original = b.send

        def send(cmd, **kw):
            out = original(cmd, **kw)
            if cmd == "caiqi":
                j.stopping = True
            return out
        b.send = send
        r = j.run()
        self.assertTrue(r["home"])
        self.assertEqual(b.node, f.HOME)

    def test_distinct_mountain_roads_and_unknown_room(self):
        for n in ("o7", "o8", "o11"):
            self.assertEqual(f.locate(*f.room(desc(n))), n)
        with self.assertRaises(f.Stop):
            f.locate("小树林", set())
        with self.assertRaises(f.Stop):
            f.locate("客房", {"e"})

    def test_chat_does_not_trigger_danger(self):
        j = self.job(FakeBot())
        j.inspect("【北侠QQ群】某人(abc): 你死了 fullme.pkuxkx.net/robot.php")
        with self.assertRaises(f.Stop):
            j.inspect("土匪看起来想杀死你。")

    def test_command_allowlist(self):
        j = self.job(FakeBot())
        for c in ("ask chongxu about quest", "xue guxu for cuff 10", "kill man"):
            with self.assertRaises(f.Stop):
                j.send(c)

    def test_hp_throttle_retries_and_succeeds(self):
        b = FakeBot()
        orig = b.send
        throttles = [0]

        def send(cmd, **kw):
            if cmd == "hp" and throttles[0] < 2:
                throttles[0] += 1
                b.cmds.append(cmd)
                return "你用HP太频繁了，请尽量使用hpbrief命令，节约系统资源，谢谢。"
            return orig(cmd, **kw)

        b.send = send
        r = self.job(b).run()
        self.assertTrue(r["ok"])
        self.assertTrue(r["home"])
        self.assertEqual(throttles[0], 2)

    def test_run_does_not_call_extra_hp_for_tired_check(self):
        b = FakeBot(period="下午")
        r = self.job(b).run()
        self.assertEqual(r["reason"], "outside_time")
        self.assertEqual(b.cmds.count("hp"), 1)

    def test_potential_drop_stops(self):
        b = FakeBot()
        j = self.job(b)
        j.state()
        b.pot = 470
        with self.assertRaises(f.Stop):
            j.state()



    def test_other_player_done_line_waits_for_own_gain(self):
        # 2026-12-31 17:38 实测：同房间其他武当玩家先完成采气也会输出第三人称完成提示。
        b = FakeBot()
        orig_send = b.send

        def send(cmd, **kw):
            out = orig_send(cmd, **kw)
            if cmd == "caiqi":
                # 先收到同房间他人完成提示，再收到自己的完成提示
                b.pending = [
                    "道长大脑一片空明，感觉一股热气在任督二脉盘旋，发现自己对道家炼气要诀又有了进一步的理解！",
                    "道长大脑一片空明，感觉一股热气在任督二脉盘旋，发现自己对道家炼气要诀又有了进一步的理解！",
                ]
                b.done = False
            return out

        def wait_output(*args, **kw):
            self.t += 5
            if not b.pending:
                return ""
            msg = b.pending.pop(0)
            if not b.pending:
                b.done = True
            return msg

        b.send = send
        b.wait_output = wait_output
        r = self.job(b).run()
        self.assertTrue(r["ok"])
        self.assertTrue(r["home"])
        self.assertEqual(r["after"]["taoism"], 84.20)
        self.assertEqual(b.node, f.HOME)

    def test_returning_retries_busy_more_than_four_times(self):
        b = FakeBot()
        orig_send = b.send
        busy_left = [6]

        def send(cmd, **kw):
            if cmd == "nd" and b.node == f.NAMES_PEAK and busy_left[0] > 0:
                busy_left[0] -= 1
                b.cmds.append(cmd)
                return "你的动作还没有完成，不能移动。"
            return orig_send(cmd, **kw)

        b.send = send
        r = self.job(b).run()
        self.assertTrue(r["ok"])
        self.assertTrue(r["home"])
        self.assertEqual(busy_left[0], 0)
        self.assertEqual(b.node, f.HOME)


if __name__ == "__main__":
    unittest.main()
