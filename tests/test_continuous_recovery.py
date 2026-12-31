
import json
import os
import tempfile
import unittest

from common import continuous_train as ct
from tests.test_continuous_train import Clock, FakeBot, ROOMS

WEAK = "你身子发虚，一头栽了下来，哎呀！"
FAINT = WEAK + "\n你的眼前一黑，接著什么也不知道了...."
MOVES = {"n", "s", "e", "w", "up", "down", "enter", "out"}


class RecoveryBot(FakeBot):
    def __init__(self, clock):
        super().__init__()
        self.clock = clock
        self.qi = 143
        self.jing = 145
        self.cost = 0
        self.regen = True
        self.unconscious_until = 0
        self.bad_looks = 0
        self.bad_look_reply = ""
        self.trigger_reply = None
        self.trigger_after = None
        self.climb_qi = []
        self.missing_vitals = False

    def sleep(self, seconds):
        self.clock.sleep(seconds)
        if self.regen and self.clock.t >= self.unconscious_until:
            self.last_regen = getattr(self, "last_regen", 0) + seconds
            if self.last_regen >= 15:
                self.last_regen = 0
                self.qi = min(143, self.qi + 25)
                self.jing = min(145, self.jing + 30)

    def send(self, c, wait=4, **kw):
        if self.clock.t < self.unconscious_until:
            self.cmds.append(c)
            return ""
        if c == "look" and self.bad_looks:
            self.cmds.append(c)
            self.bad_looks -= 1
            return self.bad_look_reply
        if c == "hpbrief" and self.missing_vitals:
            self.cmds.append(c)
            return ""
        if c == "hp":
            out = super().send(c, wait=wait, **kw)
            return out.replace("【气血】 143 / 143", "【气血】 %d / 143" % self.qi)
        if c == "climb tree":
            self.climb_qi.append(self.qi)
            if self.trigger_reply is not None:
                self.cmds.append(c)
                reply = self.trigger_reply
                self.trigger_reply = None
                self.qi = 0 if "眼前一黑" in reply else 110
                if "眼前一黑" in reply:
                    self.unconscious_until = self.clock.t + 40
                if self.trigger_after:
                    self.trigger_after()
                return reply
            # Regeneration is periodic; undo it during active climbing.
            out = super().send(c, wait=wait, **kw)
            self.qi -= self.cost
            return out
        return super().send(c, wait=wait, **kw)


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.clock = Clock()
        self.bot = RecoveryBot(self.clock)

    def tearDown(self):
        self.tmp.cleanup()

    def trainer(self, **kw):
        args = dict(max_minutes=8, character="changfengqz",
                    sleep=self.bot.sleep, clock=self.clock)
        args.update(kw)
        return ct.ContinuousTrainer(self.bot, self.dir, **args)

    def log(self):
        with open(os.path.join(self.dir, ct.LOG), encoding="utf8") as f:
            return f.read()

    def test_prevents_fainting_by_resting_before_low_qi(self):
        self.bot.cost = 22
        t = self.trainer(max_minutes=12)
        r = t.run()
        self.assertEqual(r["reason"], "max_minutes", self.log())
        self.assertGreater(t.rest_count, 0)
        self.assertGreater(len(self.bot.climb_qi), 5)
        self.assertTrue(all(q > 143 * ct.REST_BELOW for q in self.bot.climb_qi))
        self.assertNotIn("sleep", self.bot.cmds)
        self.assertNotIn("未识别或不成功", self.log())

    def test_low_spirit_also_rests(self):
        self.bot.jing = 50
        t = self.trainer(max_minutes=2)
        self.assertEqual(t.run()["reason"], "max_minutes")
        self.assertEqual(t.rest_count, 1)

    def test_weak_reply_rests_without_counted_failure(self):
        self.bot.trigger_reply = WEAK
        t = self.trainer(max_minutes=3)
        self.assertEqual(t.run()["reason"], "max_minutes", self.log())
        self.assertIn("开始休息恢复：身子发虚", self.log())
        self.assertIn("休息恢复完成", self.log())
        self.assertNotIn("未识别或不成功", self.log())
        self.assertGreater(self.bot.dodge, 28)

    def test_faint_waits_and_returns_from_known_safe_room(self):
        self.bot.trigger_reply = FAINT
        self.bot.trigger_after = lambda: setattr(self.bot, "loc", "north1")
        t = self.trainer(max_minutes=4)
        r = t.run()
        self.assertEqual(r["reason"], "max_minutes", self.log())
        self.assertEqual(t.faint_count, 1)
        self.assertIn("s", self.bot.cmds)
        self.assertEqual(self.bot.loc, "square")
        self.assertGreater(len(self.bot.climb_qi), 1)

    def test_faint_in_unknown_room_never_moves(self):
        self.bot.trigger_reply = FAINT
        def move():
            self.bot.bad_looks = 1000
            self.bot.bad_look_reply = "皇城内城墙 -"
        self.bot.trigger_after = move
        t = self.trainer(max_minutes=4)
        r = t.run()
        self.assertEqual(r["reason"], "unknown_location", self.log())
        self.assertEqual(len(self.bot.climb_qi), 1)
        self.assertFalse(MOVES.intersection(self.bot.cmds))

    def test_transient_unrecognized_room_is_retried(self):
        self.bot.bad_looks = 3
        self.bot.bad_look_reply = "北大街 -"
        t = self.trainer(max_minutes=1)
        r = t.run()
        self.assertEqual(r["reason"], "max_minutes", self.log())
        self.assertIn("climb tree", self.bot.cmds)

    def test_persistent_unknown_room_stops_without_training(self):
        for reply in ("", "皇城内城墙 -"):
            with self.subTest(reply=reply):
                self.bot.cmds.clear()
                self.bot.bad_looks = 1000
                self.bot.bad_look_reply = reply
                t = self.trainer()
                self.assertEqual(t.run()["reason"], "unknown_location")
                self.assertNotIn("climb tree", self.bot.cmds)
                self.assertFalse(MOVES.intersection(self.bot.cmds))

    def test_chat_does_not_trigger_recovery(self):
        t = self.trainer()
        t.observe("【江湖】某人：" + WEAK + "\n【江湖】某人：你的眼前一黑，接著什么也不知道了....")
        self.assertIsNone(t.rest_needed)
        self.assertFalse(t.fainted)

    def test_missing_vitals_stops_before_training(self):
        self.bot.missing_vitals = True
        r = self.trainer().run()
        self.assertEqual(r["reason"], "hp_unavailable")
        self.assertNotIn("climb tree", self.bot.cmds)

    def test_recovery_timeout_stops(self):
        self.bot.regen = False
        self.bot.qi = 60
        r = self.trainer(max_minutes=20).run()
        self.assertEqual(r["reason"], "recovery_timeout", self.log())
        self.assertNotIn("climb tree", self.bot.cmds)

    def test_stop_during_rest_preserves_handoff(self):
        self.bot.qi = 60
        original = self.bot.sleep
        def sleep(seconds):
            original(seconds)
            if self.clock.t > 1010:
                open(os.path.join(self.dir, ct.STOP), "w").close()
        r = self.trainer(sleep=sleep).run()
        self.assertEqual(r["reason"], "stop_file")
        self.assertNotIn("climb tree", self.bot.cmds)

    def test_age_during_rest_stops(self):
        self.bot.qi = 60
        self.bot.regen = False
        original = self.bot.sleep
        def sleep(seconds):
            original(seconds)
            if self.clock.t > 1010:
                self.bot.age = "十六"
        r = self.trainer(sleep=sleep).run()
        self.assertEqual(r["reason"], "age_reached", self.log())
        self.assertNotIn("climb tree", self.bot.cmds)

    def test_passive_verification_stops_and_records_reason(self):
        path = os.path.join(self.dir, "session.log")
        with open(path, "w", encoding="utf8") as f:
            f.write("你的眼前一黑，接著什么也不知道了....\n")
        original = self.bot.send
        def send(c, **kw):
            out = original(c, **kw)
            if c == "climb tree":
                with open(path, "a", encoding="utf8") as f:
                    f.write("http://fullme.pkuxkx.net/robot.php?filename=x\n")
            return out
        self.bot.send = send
        t = self.trainer()
        r = t.run()
        self.assertEqual(r["reason"], "verification_required", self.log())
        self.assertEqual(self.bot.cmds.count("climb tree"), 1)
        self.assertNotIn("save", self.bot.cmds)
        with open(os.path.join(self.dir, ct.STATE), encoding="utf8") as f:
            state = json.load(f)
        self.assertEqual(state["status"], "stopped")
        self.assertEqual(state["reason"], "verification_required")


if __name__ == "__main__":
    unittest.main()
