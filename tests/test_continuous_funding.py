import contextlib
import fcntl
import io
import os
import tempfile
import unittest
from unittest import mock

from common import continuous_train as ct
from common import funding
from quests import qufu_chaojing as q
from test_continuous_train import Clock, FakeBot, ROOMS

JOB = """云游僧人说道：记住你的工号：
你的客户端不支持MXP,请直接打开链接查看图片。
http://fullme.pkuxkx.net/robot.php?filename=12345
"""


class QuestBot(FakeBot):
    def __init__(self):
        super().__init__()
        self.trail = None
        self.session = None
        self.challenge = False
        self.fail_copy = False
        self.stop_on_copy = None

    def send(self, c, wait=4, **kw):
        out = None
        places = {
            "node walk yz_cj": "石门寺",
            "node walk sms_sjy": "经石峪",
            "node walk sjy_sms": "石门寺",
            "node walk cj_yz": "square",
        }
        if c in places:
            self.loc = places[c]
            out = (ROOMS["square"] if self.loc == "square" else self.loc + " - ") + "\n你顺利到达了终点。"
        elif c == "look" and self.loc in ("石门寺", "经石峪"):
            out = self.loc + " - "
        elif c == "ask sengren about job":
            out = JOB
        elif c == "write jing":
            if self.challenge:
                out = "我看你是机器人吧\nhttp://fullme.pkuxkx.net/robot.php?filename=99999"
            elif self.fail_copy:
                out = "你写不下去。"
            else:
                out = "你默写良久，终于抄完了。"
            if self.stop_on_copy:
                self.stop_on_copy.request_stop()
        elif c == "ask sengren about done":
            out = "云游僧人说道：「报上你的口令！」"
        elif c.startswith("report "):
            self.bank_money += 10000
            out = "云游僧人说道：「很好！我已经吩咐人存了100两银子到您的帐号。」"
        if out is None:
            return super().send(c, wait=wait, **kw)
        self.cmds.append(c)
        if self.session:
            with open(self.session, "a", encoding="utf8") as f:
                f.write(out + "\n")
        return out


class FundingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.bot = QuestBot()
        self.clock = Clock()
        self.t = ct.ContinuousTrainer(
            self.bot, self.dir, max_minutes=120, character="changfengqz",
            initial_mode="read", auto_earn=True,
            sleep=self.clock.sleep, clock=self.clock)
        self.t.location = "square"
        self.t.funding_password_reader = lambda imgs, prev: "北风"
        self.t.funding_image_fetcher = lambda url: [b"image"]
        # 模拟时钟需要随等待推进，避免抄经失败测试永不超时。
        self.t.raw_sleep = self.advance

    def advance(self, seconds):
        self.clock.t += seconds

    def tearDown(self):
        self.tmp.cleanup()

    def withdrawals(self):
        return [c for c in self.bot.cmds if c.startswith("qu ")]

    def test_parse_balances(self):
        text = """钱眼开翻了翻帐簿，告诉你：“您在敝商号共存有一锭黄金四两白银五枚铜板，以阁下的信用，在敝商号的存款上限是：二百七十四锭黄金二两白银。”"""
        self.assertEqual(funding.parse_bank(text), 10405)
        self.assertEqual(funding.parse_bank(self.bot.send("score 存款")), 0)
        self.bot.bank_money = 12345
        self.assertEqual(funding.parse_bank(self.bot.send("score 存款")), 12345)
        self.assertIsNone(funding.parse_bank("┌───存款详情───┐\n│黄金：0锭 │"))
        self.assertIsNone(funding.parse_bank("系统喘气中。。。"))

    def test_withdraw_remaining_four_silver(self):
        self.bot.money = 194
        self.bot.bank_money = 0
        with self.assertRaises(ct.Halt):
            self.t.auto_earn = False
            self.t.ensure_money(600)
        self.assertEqual(self.withdrawals(), [])

        self.t.auto_earn = True
        self.bot.money = 0
        self.bot.bank_money = 400
        inv = self.t.ensure_money(350)
        self.assertEqual(self.withdrawals(), ["qu 4 silver"])
        self.assertEqual(inv["money"], 400)
        self.assertNotIn("node walk yz_cj", self.bot.cmds)

    def test_partial_balance_used_without_earning(self):
        self.bot.money = 50
        self.bot.bank_money = 425
        with self.assertRaises(ct.Halt) as e:
            self.t.ensure_money(600, minimum=200)
        self.assertEqual(e.exception.reason, "no_money")
        self.assertEqual(self.withdrawals(), ["qu 4 silver", "qu 25 coin"])
        self.assertEqual(self.bot.money, 475)
        self.assertNotIn("node walk yz_cj", self.bot.cmds)

    def test_insufficient_funds_earn_return_and_resume_reading(self):
        self.bot.money = 0
        self.bot.bank_money = 100
        self.bot.jitui = 0
        self.bot.food = 100
        self.bot.dodge = 50
        self.t.mode = "read"
        self.bot.session = os.path.join(self.dir, "session.log")
        open(self.bot.session, "w").close()
        original = self.bot.send

        def send(c, **kw):
            out = original(c, **kw)
            if c == "du shu for 8":
                self.t.request_stop()
            return out

        self.bot.send = send
        result = self.t.run()
        self.assertEqual(result["reason"], "signal", result)
        self.assertEqual(self.bot.cmds.count("report 北风"), 3)
        self.assertIn("node walk cj_yz", self.bot.cmds)
        self.assertIn("buy jitui", self.bot.cmds)
        self.assertIn("du shu for 8", self.bot.cmds)
        self.assertLess(self.bot.cmds.index("node walk cj_yz"),
                        self.bot.cmds.index("buy jitui"))
        self.assertEqual(self.bot.loc, "bed")

    def test_quest_failure_is_bounded_and_logged(self):
        self.bot.money = 0
        self.bot.bank_money = 0
        self.t.funding_password_reader = lambda imgs, prev: ''
        with self.assertRaises(ct.Halt) as e:
            self.t.ensure_money(200)
        self.assertEqual(e.exception.reason, "no_money")
        self.assertIn("password_unrecognized", e.exception.detail)
        self.assertEqual(self.bot.cmds.count("ask sengren about job"), 2)
        self.assertEqual(self.bot.loc, "square")
        with self.assertRaises(ct.Halt):
            self.t.ensure_money(200)
        self.assertEqual(self.bot.cmds.count("node walk yz_cj"), 1)

    def test_real_verification_stops_without_solving(self):
        self.bot.money = 0
        self.bot.challenge = True
        with mock.patch("common.fullme.solve_fullme") as solver:
            with self.assertRaises(ct.Halt) as e:
                self.t.ensure_money(200)
        self.assertEqual(e.exception.reason, "verification_required")
        solver.assert_not_called()
        self.assertEqual(self.bot.cmds[-1], "write jing")

    def test_standalone_quest_and_training_share_lock(self):
        with mock.patch.dict(os.environ, {"OPENXKX_DIR": self.dir}):
            with open(os.path.join(self.dir, ct.LOCK), "a+") as lock:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                with mock.patch("base.bot.Bot") as bot, contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(q.main(["run", "--rounds", "1"]), 3)
                    bot.assert_not_called()
            def during(*args, **kwargs):
                self.assertTrue(ct.is_locked(self.dir))
                with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(ct.main(["run"]), 3)
                return 0
            with mock.patch.object(q, "_main", side_effect=during):
                self.assertEqual(q.main(["run"]), 0)
            self.assertFalse(ct.is_locked(self.dir))

    def test_brief_successful_movement_is_not_failure(self):
        original = self.bot.send
        def send(c, **kw):
            out = original(c, **kw)
            if c in ("n", "s", "e", "w", "up", "down", "enter", "out"):
                return ct.ROOM_NAMES[self.bot.loc] + " - "
            return out
        self.bot.send = send
        self.t.go("bed")
        self.assertEqual(self.bot.loc, "bed")
        with open(os.path.join(self.dir, ct.LOG), encoding="utf8") as f:
            log = f.read()
        self.assertNotIn("失败 移动", log)
        self.assertIn("成功", log)

    def test_compact_hp_avoids_repeated_full_hp(self):
        self.t.compact_hp = True
        original = self.bot.send
        def send(c, **kw):
            if c == "set hpbrief long":
                self.bot.cmds.append(c)
                return '设定环境变量：hpbrief = "long"'
            if c == "hpbrief":
                self.bot.cmds.append(c)
                return "#109.6K,%d,70,70,100,231\n#143,143,143,145,145,145\n#0,85,%d,%d,0,0" % (
                    self.bot.potential, self.bot.food, self.bot.water)
            return original(c, **kw)
        self.bot.send = send
        self.t.get_hp()
        self.bot.food = 123
        self.bot.water = 111
        hp = self.t.get_hp()
        self.assertEqual((hp["食物"], hp["饮水"], hp["食物上限"]), (123, 111, 320))
        self.assertEqual(self.bot.cmds.count("hp"), 1)


if __name__ == "__main__":
    unittest.main()
