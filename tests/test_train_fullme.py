"""Offline tests: the Wudang trainer solves fullme itself at safe points."""
import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import menpai.wudang.train_wudang as tw
from common import fullme


class FakeBot:
    asleep = False


def reset(tmpdir):
    tw.SESSION_LOG = os.path.join(tmpdir, "session.log")
    tw.FULLME_STATE = os.path.join(tmpdir, "fullme_train.state")
    tw._fm.update(offset=None, last_success=None, next_try=0.0, last_check=0.0, need=None, failures=0)


def write_log(text, mode="a"):
    with open(tw.SESSION_LOG, mode, encoding="utf-8") as f:
        f.write(text)


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        reset(self.d)

    def test_success_sets_time_and_clears_need(self):
        t = time.mktime(time.strptime("2026-12-23 08:56:33", "%Y-%m-%d %H:%M:%S"))
        tw.fullme_scan_text(">>> [2026-12-23 08:54:21] fullme\nhttp://fullme.pkuxkx.net/robot.php?filename=1\n"
                           ">>> [2026-12-23 08:56:33] fullme 婚姻\n你突然感到精神一振，浑身似乎又充满了力量！\n")
        self.assertEqual(tw._fm["last_success"], t)
        self.assertIsNone(tw._fm["need"])

    def test_link_after_success_is_pending(self):
        tw.fullme_scan_text("你突然感到精神一振\n>>> [2026-12-23 09:10:00] fullme\n"
                           "http://fullme.pkuxkx.net/robot.php?filename=2\n")
        self.assertEqual(tw._fm["need"], "captcha link seen")

    def test_low_activity_and_unfinished(self):
        tw.fullme_scan_text("请注意，你的活跃度已经偏低。exp 5M以前，你可以使用fullme每15分钟补满全部状态\n")
        self.assertEqual(tw._fm["need"], "low activity notice")
        reset(self.d)
        tw.fullme_scan_text("你之前请求的fullme还没有完成。如果图片已过期，可以打三次“fullme 1”放弃本次fullme。\n")
        self.assertEqual(tw._fm["need"], "unfinished fullme")

    def test_chat_ignored(self):
        tw.fullme_scan_text("【闲聊】某人(X): 你突然感到精神一振 robot.php 活跃度已经偏低\n")
        self.assertIsNone(tw._fm["need"])
        self.assertIsNone(tw._fm["last_success"])


class DueTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        reset(self.d)

    def test_unknown_history_starts_clock(self):
        now = time.time()
        self.assertIsNone(tw.fullme_due(now))
        self.assertIsNone(tw.fullme_due(now + 600))
        self.assertTrue(tw.fullme_due(now + tw.FULLME_PERIOD + 1).startswith("periodic"))

    def test_periodic_after_period(self):
        now = time.time()
        tw._fm["last_success"] = now - 10 * 60
        self.assertIsNone(tw.fullme_due(now))
        tw._fm["last_success"] = now - tw.FULLME_PERIOD - 5
        self.assertTrue(tw.fullme_due(now).startswith("periodic"))

    def test_backoff_blocks(self):
        now = time.time()
        tw._fm["need"] = "captcha link seen"
        tw._fm["next_try"] = now + 60
        self.assertIsNone(tw.fullme_due(now))
        self.assertEqual(tw.fullme_due(now + 61), "captcha link seen")


class HookTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        reset(self.d)
        write_log("", "w")
        self.calls = []

    def solver(self, ok, status):
        def s(bot):
            self.calls.append(1)
            fullme.solve_fullme.last_status = status
            return ok
        return s

    def test_pending_link_in_log_triggers_solver(self):
        write_log(">>> [%s] fullme\nhttp://fullme.pkuxkx.net/robot.php?filename=3\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
        self.assertTrue(tw.maybe_fullme(FakeBot(), solver=self.solver(True, "success")))
        self.assertEqual(len(self.calls), 1)
        self.assertIsNone(tw._fm["need"])
        self.assertTrue(os.path.exists(tw.FULLME_STATE))

    def test_failure_backs_off_and_does_not_loop(self):
        tw._fm["last_success"] = time.time() - 3600
        self.assertFalse(tw.maybe_fullme(FakeBot(), solver=self.solver(False, "failed")))
        for _ in range(5):
            tw._fm["last_check"] = 0
            tw.maybe_fullme(FakeBot(), solver=self.solver(False, "failed"))
        self.assertEqual(len(self.calls), 1)
        self.assertGreater(tw._fm["next_try"], time.time() + 200)

    def test_solver_exception_is_swallowed(self):
        tw._fm["last_success"] = time.time() - 3600
        def boom(bot):
            raise RuntimeError("x")
        self.assertFalse(tw.maybe_fullme(FakeBot(), solver=boom))

    def test_asleep_skips(self):
        tw._fm["last_success"] = time.time() - 3600
        b = FakeBot()
        b.asleep = True
        self.assertFalse(tw.maybe_fullme(b, solver=self.solver(True, "success")))
        self.assertEqual(self.calls, [])

    def test_recent_success_no_call(self):
        write_log(">>> [%s] fullme 婚姻\n你突然感到精神一振，浑身似乎又充满了力量！\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
        self.assertFalse(tw.maybe_fullme(FakeBot(), solver=self.solver(True, "success")))
        self.assertEqual(self.calls, [])

    def test_restart_reads_persisted_state(self):
        with open(tw.FULLME_STATE, "w") as f:
            f.write(str(time.time() - 3600))
        tw.maybe_fullme(FakeBot(), solver=self.solver(True, "success"))
        self.assertEqual(len(self.calls), 1)


class PromptTests(unittest.TestCase):
    def test_directional_bracket_rule_in_prompt(self):
        body = fullme.build_request_body([b"\xff\xd8\xff"], mud_hint="请输入你看到的图片上的内容。",
                                         page_hint="如果是方向性文字，每对中括号内文字为一组")
        text = body["contents"][0]["parts"][0]["text"]
        self.assertIn("每对中括号内文字为一组", text)
        self.assertIn("括号外的汉字是干扰字", text)
        self.assertIn("请输入你看到的图片上的内容。", text)
        self.assertEqual(len(body["contents"][0]["parts"]), 2)


if __name__ == "__main__":
    unittest.main()
