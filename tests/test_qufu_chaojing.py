"""Unit tests for quests.qufu_chaojing using 顾清和 曲阜抄经 logs (2026-12-29/30)."""
import os
import tempfile
import unittest

from quests import qufu_chaojing as q

JOB_OUT = """你向云游僧人打听有关『job』的消息。
云游僧人说道：很好，你直接去泰山经石峪抄经（write jing）吧，工作完成后问我要奖励（ask sengren about done）。
云游僧人说道：记住你的工号：
你的客户端不支持MXP,请直接打开链接查看图片。
http://fullme.pkuxkx.net/robot.php?filename=1798597437683339
云游僧人说道：找我做工的人太多，我记不得那么多。你最好三分钟内做完回来跟我要奖励。
"""
PAID_OUT = """>>> [2026-12-30 10:28:57] report 北风
你大声回答道：北风!
云游僧人说道：「很好！我已经吩咐人存了100两银子到您的帐号，欢迎下次再来抄经。」
"""
WRONG_OUT = """>>> [2026-12-30 10:26:15] report 不定
你大声回答道：不定!
云游僧人说道：「口令不对，本次工作不能领取工钱。」
天凉王破大声回答道：夫人!
云游僧人说道：「很好！我已经吩咐人存了100两银子到您的帐号，欢迎下次再来抄经。」
"""
DEPOSIT_130 = """┌───存款详情───────────────────────────────┐
│金条：无                                                                    │
│黄金：1锭                                                                   │
│白银：30两                                                                  │
│铜板：0枚                                                                   │
└─────────────────────────────北大侠客行────┘
"""
DEPOSIT_30 = DEPOSIT_130.replace("黄金：1锭", "黄金：0锭")


class ParseTests(unittest.TestCase):
    def test_job_url(self):
        self.assertEqual(q.extract_job_url(JOB_OUT),
                         "http://fullme.pkuxkx.net/robot.php?filename=1798597437683339")
        self.assertIsNone(q.extract_job_url("没有链接"))

    def test_job_picture_is_not_fullme(self):
        self.assertFalse(q.is_fullme_challenge(JOB_OUT))
        self.assertTrue(q.is_fullme_challenge(
            "你的客户端不支持MXP\nhttp://fullme.pkuxkx.net/robot.php?filename=1"))

    def test_report_paid(self):
        self.assertEqual(q.classify_report(PAID_OUT), "paid")

    def test_report_wrong_ignores_other_players(self):
        # 别人领到钱的那句不能算作自己成功
        self.assertEqual(q.classify_report(WRONG_OUT), "wrong")

    def test_need_report(self):
        self.assertEqual(q.classify_report("云游僧人说道：「报上你的口令！report 口令！」"), "need_report")

    def test_write_finished(self):
        self.assertTrue(q.write_finished("你默写良久，终于抄完了，看样子可以回去领工钱了。"))
        self.assertTrue(q.write_finished("你已经抄了一本，先回去交差吧。"))
        self.assertFalse(q.write_finished("你不正忙着呢么？"))

    def test_deposit(self):
        self.assertEqual(q.parse_deposit(DEPOSIT_130), 130.0)
        self.assertEqual(q.parse_deposit(DEPOSIT_30), 30.0)
        self.assertIsNone(q.parse_deposit("系统喘气中。。。"))
        self.assertEqual(q.parse_deposit("存款详情\n黄金：二锭\n白银：五两"), 205.0)

    def test_room_name(self):
        self.assertEqual(q.room_name("石门寺 - ★\n    云游僧人(Yunyou sengren)"), "石门寺")
        self.assertEqual(q.room_name("北门 - [晴朗]"), "北门")
        self.assertEqual(q.room_name("京兆府侧厅 - \n    这里唯一的出口有 east。"), "京兆府侧厅")
        self.assertIsNone(q.room_name("    这里明显的方向有 east、north、west 和 south。"))

    def test_hp_food(self):
        hp = "│【食物】 259     / 320      [缺食]    │【潜能】 139545│\n│【饮水】 250     / 320"
        self.assertEqual(q.parse_hp_food(hp), {"食物": 259, "饮水": 250})

    def test_clean_password(self):
        self.assertEqual(q.clean_password("口令：北风。"), "北风")
        self.assertEqual(q.clean_password("abc"), "")


class FakeGame:
    """Minimal scripted game: maps commands to outputs, tracks room."""

    def __init__(self, password="北风"):
        self.room = "石门寺"
        self.password = password
        self.sent = []
        self.copied = False
        self.writes = 0
        self.deposit = 30
        self.paid = 0

    def send(self, cmd, wait=4.0):
        self.sent.append(cmd)
        if cmd == "look":
            return self.room + " - \n"
        if cmd == "hp":
            return "【食物】 259 / 320│【饮水】 259 / 320"
        if cmd == "score 存款":
            gold, silver = divmod(self.deposit, 100)
            return "存款详情\n黄金：%d锭\n白银：%d两\n" % (gold, silver)
        if cmd == "ask sengren about job":
            return JOB_OUT
        if cmd == "node walk sms_sjy":
            self.room = "经石峪"
            return "你顺着石门寺到石经峪的路径飞奔了过去。\n经石峪 - ★\n你顺利到达了终点。"
        if cmd == "node walk sjy_sms":
            self.room = "石门寺"
            return "石门寺 - \n你顺利到达了终点。"
        if cmd == "write jing":
            self.writes += 1
            if self.writes == 1:
                return "你一边诵经，一边把经文抄写下来。"
            if self.writes == 2:
                return "你不正忙着呢么？"
            self.copied = True
            return "你默写良久，终于抄完了，看样子可以回去领工钱了。"
        if cmd == "ask sengren about done":
            return "云游僧人说道：「报上你的口令！report 口令！」"
        if cmd.startswith("report "):
            if cmd.split(" ", 1)[1] == self.password and self.copied:
                self.deposit += 100
                self.paid += 1
                self.copied = False
                return PAID_OUT
            return "云游僧人说道：「口令不对，本次工作不能领取工钱。」"
        return ""


class FlowTests(unittest.TestCase):
    def make(self, game, answers):
        d = tempfile.mkdtemp()
        answers = list(answers)
        return q.ChaojingBot(
            game, data_dir=d,
            password_reader=lambda imgs, prev: answers.pop(0),
            image_fetcher=lambda url: [b"\xff\xd8\xffimg"],
            sleep=lambda s: None,
        ), d

    def test_successful_round(self):
        game = FakeGame()
        bot, d = self.make(game, ["北风"])
        res = bot.run_round()
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["deposit_silver"], 130.0)
        self.assertIn("report 北风", game.sent)
        self.assertTrue(os.path.exists(os.path.join(d, "qufu_chaojing.log")))
        self.assertFalse(any(q.SPEECH_RE.match(c) for c in game.sent))

    def test_wrong_password_retries_with_new_job(self):
        game = FakeGame()
        bot, _ = self.make(game, ["不定", "北风"])
        res = bot.run_round()
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["attempts"], 2)
        self.assertEqual(game.paid, 1)

    def test_unrecognized_password_stops(self):
        game = FakeGame()
        bot, _ = self.make(game, ["", ""])
        res = bot.run_round()
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "password_unrecognized")
        self.assertNotIn("node walk sms_sjy", game.sent)

    def test_speech_blocked(self):
        bot, _ = self.make(FakeGame(), [])
        with self.assertRaises(q.ChaojingError):
            bot.send("chat hi")

    def test_data_dir_isolation(self):
        d = tempfile.mkdtemp()
        bot = q.ChaojingBot(FakeGame(), data_dir=d, sleep=lambda s: None)
        bot.log("x")
        self.assertTrue(os.path.exists(os.path.join(d, "qufu_chaojing.log")))


if __name__ == "__main__":
    unittest.main()
