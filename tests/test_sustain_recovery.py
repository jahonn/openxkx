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


if __name__ == "__main__":
    unittest.main()
