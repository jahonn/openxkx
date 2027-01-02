import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

from menpai.wudang import sustain_practice as sp

ROOM = "客房 - \n    这里有大通铺。\n    这里唯一的出口有 west。\n> \n"
STATE = {"food": 250, "water": 250, "pot": 1306}


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.account = os.path.join(self.tmp.name, "account.json")
        with open(self.account, "w") as f:
            json.dump({"id": "testuser", "password": "dummy-secret"}, f)
        self.calls = []
        self.connected = False

        def control(req, timeout=30):
            self.calls.append(dict(req))
            if req["op"] == "status":
                return {"ok": True, "connected": self.connected}
            if req["op"] == "reconnect":
                self.connected = True
            return {"ok": True}

        self.bot = Mock()
        self.bot.daemon_alive.return_value = True
        self.bot.connected.side_effect = lambda: self.connected
        self.r = sp.Reconnect(self.bot, control=control, account_path=self.account, sleep=lambda _: None)

    def test_reconnect_uses_existing_daemon_and_hides_password(self):
        self.bot.wait_output.side_effect = [
            "您的英文名字：", "此ID档案已存在，请输入密码：",
            "重新连线完毕。\n<SUPPORT>", ">", ROOM]
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(self.r.attempt(), "ok")
        ops = [c["op"] for c in self.calls]
        self.assertNotIn("stop", ops)
        self.assertEqual(ops.count("reconnect"), 1)
        secret = [c for c in self.calls if c.get("secret")]
        self.assertEqual(secret[0]["lines"], ["dummy-secret"])
        self.assertNotIn("dummy-secret", out.getvalue())
        self.assertFalse(self.r.pending)

    def test_no_credentials_without_login_prompts(self):
        self.bot.wait_output.return_value = ""
        with redirect_stdout(io.StringIO()):
            self.assertEqual([self.r.attempt() for _ in range(3)], ["retry", "retry", "fatal"])
        self.assertFalse(any(c["op"] == "send" for c in self.calls))
        self.assertTrue(self.r.pending)

    def test_wrong_password_is_fatal(self):
        self.bot.wait_output.side_effect = ["您的英文名字：", "请输入密码：", "密码错误！"]
        with redirect_stdout(io.StringIO()):
            self.assertEqual(self.r.attempt(), "fatal")

    def test_connected_link_is_left_alone(self):
        self.connected = True
        self.assertEqual(self.r.attempt(), "ok")
        self.assertEqual([c["op"] for c in self.calls], ["status"])


class GuardedPracticeTest(unittest.TestCase):
    def make(self):
        s = sp.Sustain(Mock())
        s.guarded = True
        s.room = "kefang_sleep"
        s.cuff_blocked = s.sword_blocked = True
        s.cuff_capped = s.sword_capped = True
        s.wield = Mock()
        s.look = Mock(return_value="kefang_sleep")
        s.supply = Mock(return_value=dict(STATE))
        s.hp = Mock(return_value=dict(STATE))
        return s

    def test_capped_skills_continue_free_study(self):
        s = self.make()
        s.study_sword_book = Mock(return_value="progress")
        with redirect_stdout(io.StringIO()):
            s.cycle()
        s.study_sword_book.assert_called_once()
        s.wield.assert_called()
        s.bot.send.assert_not_called()

    def test_capped_book_falls_back_to_dodge_then_tuna_then_idle(self):
        s = self.make()
        s.study_sword_book = Mock(return_value="capped")
        s.practice_dodge = Mock(return_value="progress")
        s.tuna_jingli = Mock(return_value="progress")
        with redirect_stdout(io.StringIO()):
            s.cycle()
        s.practice_dodge.assert_called_once()
        s.tuna_jingli.assert_not_called()
        self.assertEqual(s.idle_until, 0.0)
        self.assertTrue(s.sword_book_capped)

        s.practice_dodge = Mock(return_value="blocked")
        with redirect_stdout(io.StringIO()):
            s.cycle()
        s.tuna_jingli.assert_called_once()
        self.assertEqual(s.idle_until, 0.0)
        self.assertTrue(s.dodge_blocked)

        s.tuna_jingli = Mock(return_value="capped")
        with redirect_stdout(io.StringIO()):
            s.cycle()
        self.assertGreater(s.idle_until, 0)
        self.assertTrue(s.cap_recheck)
        self.assertTrue(s.tuna_capped)
        s.wield.assert_called()

    def test_practice_dodge_stops_on_block(self):
        s = self.make()
        s.skills = Mock(return_value={"tiyunzong": 67.0})
        s.send = Mock(side_effect=[
            "你现在气力充沛。\n> ",
            "你的基本轻功火候不够，不能练习梯云纵。\n> ",
        ])
        with redirect_stdout(io.StringIO()):
            outcome = s.practice_dodge()
        self.assertEqual(outcome, "blocked")
        self.assertEqual(s.send.call_count, 2)

    def test_tuna_jingli_detects_progress(self):
        s = self.make()
        s.hp = Mock(side_effect=[
            {"food": 250, "water": 250, "pot": 477, "max_jingli": 255},
            {"food": 248, "water": 246, "pot": 477, "max_jingli": 256},
        ])
        s.send = Mock(side_effect=[
            "你现在气力充沛。\n> ",
            "你现在精力充沛。\n> ",
            "你吐纳完毕，睁开双眼，站了起来。\n你的精力上限增加了！！\n> ",
        ] * 6)
        with redirect_stdout(io.StringIO()):
            outcome = s.tuna_jingli()
        self.assertEqual(outcome, "progress")

    def test_tuna_jingli_stops_on_bottleneck(self):
        for message in ("你的精力修为已经达到了瓶颈。", "你的精力修为似乎已经达到了瓶颈。"):
            for delayed in (False, True):
                with self.subTest(message=message, delayed=delayed):
                    s = self.make()
                    s.hp = Mock(return_value={"food": 250, "water": 250, "pot": 477, "max_jingli": 1715})
                    replies = [
                        "你现在气力充沛。\n> ",
                        "你现在精力充沛。\n> ",
                    ]
                    if delayed:
                        replies.append("你盘膝坐下，开始吐纳炼精。\n> ")
                        s.bot.pull = Mock(return_value=message + "\n")
                    else:
                        # The bottleneck notice alone must terminate the wait.
                        replies.append("你盘膝坐下，开始吐纳炼精。\n" + message + "\n> ")
                    s.send = Mock(side_effect=replies)
                    s.sleep = Mock()
                    with patch.object(sp.os.path, "exists", return_value=False), redirect_stdout(io.StringIO()):
                        outcome = s.tuna_jingli()
                    self.assertEqual(outcome, "capped")
                    commands = [c.args[0] for c in s.send.call_args_list]
                    self.assertEqual(commands, ["yun recover", "yun regenerate", "tuna 100"])
                    if delayed:
                        s.bot.pull.assert_called_once()
                    else:
                        s.sleep.assert_not_called()

    def test_study_sword_book_recognizes_exp_cap(self):
        s = self.make()
        s.skills = Mock(return_value={"sword": 86.0})
        s.send = Mock(side_effect=[
            "你现在精力充沛。\n> ",
            "你从身上拿出一本华山剑谱准备好好研读。\n受制于经验，你的基本剑法无法再行提升。\n> ",
        ])
        with redirect_stdout(io.StringIO()):
            outcome = s.study_sword_book()
        self.assertEqual(outcome, "capped")
        self.assertEqual(s.send.call_count, 2)

    def test_two_batches_without_progress_stop(self):
        s = self.make()
        s.study_sword_book = Mock(return_value="none")
        with redirect_stdout(io.StringIO()):
            s.cycle()
            with self.assertRaises(sp.SafeStop):
                s.cycle()

    def test_failed_resupply_stops_before_training(self):
        s = self.make()
        s.supply.return_value = {"food": 250, "water": 10, "pot": 1306}
        s.study_sword_book = Mock()
        with self.assertRaises(sp.SafeStop):
            s.cycle()
        s.study_sword_book.assert_not_called()

    def test_conflicting_trainer_prevents_command(self):
        bot = Mock()
        s = sp.Sustain(bot)
        s.guarded = True
        with patch.object(sp, "conflicting_bots", return_value=[("train", 123)]):
            with self.assertRaises(sp.SafeStop):
                s.send("lian sword 15")
        bot.send.assert_not_called()

    def test_other_account_directory_is_not_conflict(self):
        with tempfile.TemporaryDirectory() as d:
            for pid, directory in ((101, d + "/other"), (102, sp.BASE_DIR)):
                os.mkdir(os.path.join(d, str(pid)))
                with open(os.path.join(d, str(pid), "environ"), "wb") as f:
                    f.write(("OPENXKX_DIR=" + directory).encode() + b"\0")
            with patch("common.chain_watch.running_bots", return_value={"sustain": [101, 102]}):
                self.assertEqual(sp.conflicting_bots(d), [("sustain", 102)])


    def test_fallback_resupplies_after_batch_instead_of_stopping(self):
        s = self.make()
        s.sword_book_capped = True
        s.dodge_blocked = True
        s.tuna_jingli = Mock(return_value="progress")
        # Before batch: ok; after batch: supply() is called and returns refilled state.
        s.supply = Mock(side_effect=[
            {"food": 210, "water": 122, "pot": 477, "max_jingli": 259},
            {"food": 280, "water": 420, "pot": 477, "max_jingli": 260},
        ])
        s.hp = Mock(return_value={"food": 208, "water": 116, "pot": 477, "max_jingli": 260})
        with redirect_stdout(io.StringIO()):
            s.cycle()
        self.assertEqual(s.supply.call_count, 2)

    def test_practice_dodge_sleeps_on_exhausted_neili(self):
        s = self.make()
        s.skills = Mock(side_effect=[{"tiyunzong": 66.87}, {"tiyunzong": 66.95}])
        s.do_sleep = Mock(return_value=True)
        s.send = Mock(side_effect=[
            "( 你的内力已经枯竭，不能施用内功。)\n> ",
            "你现在气力充沛。\n> ",
            "你练习了十五次梯云纵，获得了不少进步。\n> ",
        ] + ["你现在气力充沛。\n> ", "你练习了十五次梯云纵，获得了不少进步。\n> "] * 9)
        with redirect_stdout(io.StringIO()):
            outcome = s.practice_dodge()
        self.assertEqual(outcome, "progress")
        s.do_sleep.assert_called_once()

    def test_tuna_jingli_waits_for_completion_chunk(self):
        s = self.make()
        s.hp = Mock(side_effect=[
            {"food": 250, "water": 250, "pot": 477, "max_jingli": 260},
            {"food": 248, "water": 246, "pot": 477, "max_jingli": 261},
        ])
        s.sleep = Mock()
        s.clock = Mock(side_effect=list(range(0, 200)))
        s.bot.pull = Mock(side_effect=[
            "你吐纳完毕，睁开双眼，站了起来。\n你的精力上限增加了！！\n> ",
        ] * 6)
        s.send = Mock(side_effect=[
            "你现在气力充沛。\n> ",
            "你现在精力充沛。\n> ",
            "你盘膝坐下，开始吐纳炼精。\n> ",
        ] * 6)
        with redirect_stdout(io.StringIO()):
            outcome = s.tuna_jingli()
        self.assertEqual(outcome, "progress")
        self.assertEqual(s.bot.pull.call_count, 6)

    def test_tuna_jingli_scales_batches_for_high_max_jingli(self):
        s = self.make()
        s.hp = Mock(side_effect=[
            {"food": 250, "water": 250, "pot": 477, "max_jingli": 642},
            {"food": 240, "water": 240, "pot": 477, "max_jingli": 643},
        ])
        s.send = Mock(side_effect=(
            ["你现在气力充沛。\n> ", "你现在精力充沛。\n> ", "你吐纳完毕，睁开双眼，站了起来。\n> "] * 6
            + ["你现在气力充沛。\n> ", "你现在精力充沛。\n> ", "你吐纳完毕，睁开双眼，站了起来。\n你的精力上限增加了！！\n> "]
        ))
        with redirect_stdout(io.StringIO()):
            outcome = s.tuna_jingli()
        self.assertEqual(outcome, "progress")
        self.assertEqual(s.send.call_count, 21)

    def test_skills_reads_tiyunzong(self):
        s = sp.Sustain(Mock())
        s.send = Mock(return_value="□梯云纵(tiyunzong) │不足挂齿 │ 66.87/85 │\n")
        lv = s.skills()
        self.assertAlmostEqual(lv["tiyunzong"], 66.87)


    def test_supply_recovers_via_fullme_when_shanfang_empty(self):
        bot = Mock()
        slept = []
        fullme = Mock(return_value=True)
        s = sp.Sustain(bot, sleep=slept.append, fullme_fn=fullme)
        s.room = "kefang_sleep"
        s.goto = Mock(side_effect=lambda r: setattr(s, "room", r))
        s.eat_carried = Mock(return_value=False)
        s.shanfang_food = Mock(return_value={"food": 112, "water": 135})
        s.hp = Mock(side_effect=[
            {"food": 118, "water": 140},
            {"food": 118, "water": 140},
            {"food": 300, "water": 300},
            {"food": 300, "water": 300},
        ])
        with redirect_stdout(io.StringIO()):
            st = s.supply()
        self.assertEqual(st["food"], 300)
        fullme.assert_called_once()
        self.assertEqual(slept, [])

    def test_supply_waits_and_retries_when_shanfang_temporarily_empty(self):
        bot = Mock()
        slept = []
        fullme = Mock(return_value=False)
        s = sp.Sustain(bot, sleep=slept.append, fullme_fn=fullme)
        s.room = "kefang_sleep"
        s.goto = Mock(side_effect=lambda r: setattr(s, "room", r))
        s.eat_carried = Mock(return_value=False)
        s.shanfang_food = Mock(side_effect=[
            {"food": 112, "water": 135},
            {"food": 295, "water": 134},
        ])
        s.hp = Mock(side_effect=[
            {"food": 118, "water": 140},
            {"food": 118, "water": 140},
            {"food": 295, "water": 134},
        ])
        with redirect_stdout(io.StringIO()):
            st = s.supply()
        self.assertEqual(st["food"], 295)
        self.assertEqual(slept, [sp.SUPPLY_RETRY_WAIT])
        self.assertEqual(s.shanfang_food.call_count, 2)


    def test_supply_skips_hulu_restock_when_carried_drink_suffices(self):
        bot = Mock()
        s = sp.Sustain(bot, sleep=lambda _: None)
        s.room = "kefang_sleep"
        s.goto = Mock(side_effect=lambda r: setattr(s, "room", r))
        s.drink_carried = Mock(return_value=True)
        s.guiquan_drink = Mock()
        s.shanfang_hulu = Mock()
        s.hp = Mock(side_effect=[
            {"food": 200, "water": 113},
            {"food": 198, "water": 320},
            {"food": 196, "water": 318},
        ])
        with redirect_stdout(io.StringIO()):
            st = s.supply()
        self.assertEqual(st["water"], 318)
        s.drink_carried.assert_called_once()
        s.guiquan_drink.assert_not_called()
        s.shanfang_hulu.assert_not_called()

    def test_supply_tops_up_food_if_it_ticks_below_low_during_water_trip(self):
        bot = Mock()
        s = sp.Sustain(bot, sleep=lambda _: None)
        s.room = "kefang_sleep"
        s.goto = Mock(side_effect=lambda r: setattr(s, "room", r))
        s.drink_carried = Mock(return_value=False)
        s.guiquan_drink = Mock(return_value={"food": 122, "water": 320})
        s.shanfang_hulu = Mock(return_value=1)
        s.eat_carried = Mock(return_value=False)
        s.shanfang_food = Mock(return_value={"food": 295, "water": 315})
        s.hp = Mock(side_effect=[
            {"food": 126, "water": 113},
            {"food": 124, "water": 113},
            {"food": 118, "water": 319},
            {"food": 118, "water": 319},
            {"food": 293, "water": 314},
        ])
        with redirect_stdout(io.StringIO()):
            st = s.supply()
        self.assertEqual(st["food"], 293)
        self.assertEqual(s.room, "kefang_sleep")
        s.shanfang_hulu.assert_called_once()
        s.shanfang_food.assert_called_once()

if __name__ == "__main__":
    unittest.main()
