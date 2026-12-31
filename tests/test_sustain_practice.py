"""Unit tests for menpai.wudang.sustain_practice."""
import unittest

from menpai.wudang import sustain_practice as sp

HP = """┌───个人状态────────────┬──────────────────┐
│【精神】 241     / 243      [100%]    │【精力】 712     / 254     (+   0)  │
│【气血】 618     / 618      [100%]    │【内力】 575     / 1150    (+  25)  │
│【食物】 267     / 300      [缺食]    │【潜能】 722                        │
│【饮水】 283     / 300      [正常]    │【经验】 74676                      │
└─────────────────────────────北大侠客行────┘"""

SK = """│  基本拳法(cuff)                              │不足挂齿    │   67.64/85   │
│□太极剑法(taiji-jian)                        │不足挂齿    │   66.00/85   │
│□太极拳(taiji-quan)                          │不足挂齿    │   65.07/85   │"""

SLEEP_ROOM = """                  右配殿-----客房
客房 -
    这里是武当派招待远来客人暂时休息的地方。屋子里很暗，只能依稀看见一张大通铺
，铺上东倒西歪的睡着几个人。

    这里唯一的出口有 west。
"""

FOOD_ROOM = """客房 -
    这里摆着素宴。

    这里唯一的出口有 east。
"""


class ParseTest(unittest.TestCase):
    def test_hp(self):
        st = sp.parse_hp(HP)
        self.assertEqual((st["food"], st["water"], st["pot"], st["jing"]), (267, 283, 722, 241))

    def test_skills(self):
        self.assertEqual(sp.parse_skill(SK, "cuff"), 67.64)
        self.assertEqual(sp.parse_skill(SK, "taiji-quan"), 65.07)
        self.assertEqual(sp.parse_skill(SK, "taiji-jian"), 66.00)
        self.assertIsNone(sp.parse_skill(SK, "sword"))

    def test_rooms(self):
        self.assertEqual(sp.room_of(SLEEP_ROOM), "kefang_sleep")
        self.assertEqual(sp.room_of(FOOD_ROOM), "kefang_food")
        self.assertEqual(sp.room_of("膳房 - \n    这儿是武当弟子用餐的地方"), "shanfang")
        self.assertEqual(sp.room_of("龟泉 - \n"), "guiquan")
        self.assertIsNone(sp.room_of("扬州广场 - \n"))

    def test_routes(self):
        self.assertEqual([c for c, _ in sp.find_route("kefang_sleep", "shanfang")], ["w", "w", "n", "e"])
        self.assertEqual([c for c, _ in sp.find_route("kefang_sleep", "guiquan")], ["w", "w", "n", "n", "e"])
        self.assertEqual([c for c, _ in sp.find_route("guiquan", "kefang_sleep")], ["w", "s", "s", "e", "e"])
        self.assertEqual([c for c, _ in sp.find_route("kefang_sleep", "zixiaodian")], ["w", "w"])
        self.assertEqual(sp.find_route("shanfang", "shanfang"), [])


class DecisionTest(unittest.TestCase):
    def test_order(self):
        self.assertEqual(sp.choose_practice(False, False), "cuff")
        self.assertEqual(sp.choose_practice(False, True), "cuff")
        self.assertEqual(sp.choose_practice(True, False), "sword")
        self.assertIsNone(sp.choose_practice(True, True))

    def test_block_texts(self):
        self.assertTrue(sp.practice_blocked("你需要提高基本功，不然练得再多也没有用"))
        self.assertTrue(sp.practice_blocked("你的太极拳修为不够，不能提升太极剑法。"))
        self.assertFalse(sp.practice_blocked("你的精血不足，无法练习「太极拳」。"))
        self.assertTrue(sp.practice_blocked("受限于天资，你的「太极拳」不能再提升了。"))
        self.assertTrue(sp.practice_capped("受限于天资，你的「太极拳」不能再提升了。"))
        self.assertFalse(sp.practice_capped("你需要提高基本功，不然练得再多也没有用。"))
        self.assertTrue(sp.practice_tired("你的精血不足，无法练习「太极拳」。"))

    def test_offline(self):
        self.assertTrue(sp.is_offline("connection closed by server"))
        self.assertFalse(sp.is_offline(HP))

    def test_no_quest_commands(self):
        src = open(sp.__file__, encoding="utf-8").read()
        for bad in ("ask chongxu", "wdq", "quest"):
            self.assertNotIn('"' + bad, src)



    def test_cuff_capped_sword_blocked_does_not_spend_potential(self):
        clock = FakeClock()
        clock.t = 1000.0
        bot = FakeBot(clock)
        s = sp.Sustain(bot=bot, clock=clock)
        s.cuff_blocked = True
        s.cuff_capped = True
        s.sword_blocked = True
        s.sword_capped = False
        s.after_both_blocked({"pot": 1200, "food": 200, "water": 200})
        self.assertFalse(any("xue guxu for sword" in c for c in bot.cmds))
        self.assertTrue(s.cap_recheck)
        self.assertGreater(s.idle_until, 1000.0)


    def test_cuff_capped_sword_blocked_studies_sword_book_without_spending_pot(self):
        clock = FakeClock()
        clock.t = 1000.0
        bot = FakeBot(clock)
        bot.sword = 77.90
        orig_send = bot.send

        def send_with_book(cmd, **kw):
            if cmd.startswith("du sword book"):
                bot.cmds.append(cmd)
                clock.t += 1.0
                bot.sword += 0.02
                return "你研读了十二次有关基本剑法的技巧，似乎有点心得。\n> \n"
            if cmd == "yun regenerate":
                bot.cmds.append(cmd)
                clock.t += 0.5
                return "你略一凝神，精神看起来好多了。\n> \n"
            if cmd in ("cha", "skills"):
                bot.cmds.append(cmd)
                clock.t += 0.5
                return ("│  基本拳法(cuff)                              │不足挂齿    │   85.08/85   │\n"
                        "│  基本剑法(sword)                             │不足挂齿    │   %.2f/85   │\n"
                        "│□太极剑法(taiji-jian)                        │不足挂齿    │   77.00/85   │\n"
                        "│□太极拳(taiji-quan)                          │不足挂齿    │   85.00/85   │\n> \n" % bot.sword)
            return orig_send(cmd, **kw)

        bot.send = send_with_book
        s = sp.Sustain(bot=bot, clock=clock)
        s.room = "kefang_sleep"
        s.cuff_blocked = True
        s.cuff_capped = True
        s.sword_blocked = True
        s.sword_capped = False
        s.after_both_blocked({"pot": 1306, "food": 250, "water": 250})
        self.assertFalse(any("xue guxu for sword" in c for c in bot.cmds))
        self.assertTrue(any(c.startswith("du sword book") for c in bot.cmds))
        self.assertFalse(s.sword_blocked)
        self.assertEqual(s.idle_until, 0.0)


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------- fakes
THROTTLE = "你不是刚查看过吗？\n> \n"


def skill_table(cuff, tq=67.00, tj=68.00):
    return ("┌───技能列表(共十二项)───────────┬──────┬───────┐\n"
            "│  基本拳法(cuff)                              │不足挂齿    │   %.2f/85   │\n"
            "│□太极剑法(taiji-jian)                        │不足挂齿    │   %.2f/85   │\n"
            "│□太极拳(taiji-quan)                          │不足挂齿    │   %.2f/85   │\n"
            "└─────────────────────────────北大侠客行────┘\n> \n" % (cuff, tj, tq))


def hp_text(pot, food=250, water=250):
    return HP.replace("722", str(pot)).replace("267", str(food)).replace("283", str(water))


ZIXIAO = "紫霄殿 - ★\n    殿内。\n\n    这里明显的出口有 west、north、south 和 east。\n\n    武当派道长 谷虚道长(Guxu daozhang)\n> \n"
YOUPEI = "右配殿 - \n    殿房。\n\n    这里明显的出口有 west 和 east。\n> \n"


class FakeClock:
    def __init__(self):
        self.t = 1000.0
        self.slept = []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


class FakeBot:
    """Minimal game: cha throttle, learning raises 基本拳法, practice blocks below a threshold."""

    def __init__(self, clock, cuff=67.64, pot=722, unlock_at=68.00, throttle_cha=True):
        self.clock = clock
        self.cuff = cuff
        self.pot = pot
        self.unlock_at = unlock_at
        self.throttle_cha = throttle_cha
        self.last_cha = None
        self.room = "kefang"
        self.cmds = []
        self.disconnected = False
        self.learn_fails = False
        self.cha_always_bad = False

    def daemon_alive(self):
        return True

    def connected(self):
        return True

    def pull(self):
        return ""

    def send(self, cmd, wait=3.0, quiet=0.5):
        self.cmds.append(cmd)
        self.clock.t += 1
        if cmd == "cha":
            if self.cha_always_bad:
                return THROTTLE
            if (self.throttle_cha and self.last_cha is not None
                    and self.clock.t - self.last_cha < 11):
                return THROTTLE
            self.last_cha = self.clock.t
            return skill_table(self.cuff)
        if cmd == "hp":
            return hp_text(self.pot)
        if cmd == "look":
            return {"kefang": SLEEP_ROOM, "you": YOUPEI, "zixiao": ZIXIAO}[self.room]
        if cmd == "w":
            self.room = {"kefang": "you", "you": "zixiao"}[self.room]
            return "> \n"
        if cmd == "e":
            self.room = {"zixiao": "you", "you": "kefang"}[self.room]
            return "> \n"
        if cmd.startswith("xue guxu for cuff"):
            if self.learn_fails or self.pot < 10:
                return "你的潜能已经发挥到极限了。\n> \n"
            self.pot -= 10
            self.cuff = round(self.cuff + 0.02, 2)
            return "你向谷虚道长请教十次有关「基本拳法」的疑问。\n似乎有些心得。\n> \n"
        if cmd.startswith("lian cuff"):
            if self.cuff <= self.unlock_at - 0.001 and self.cuff < self.unlock_at:
                return "你需要提高基本功，不然练得再多也没有用。\n> \n"
            return "你的太极拳进步了。\n> \n"
        if cmd == "sleep":
            return "你一觉醒来。\n> \n"
        return "> \n"


def make(clock=None, **kw):
    clock = clock or FakeClock()
    bot = FakeBot(clock, **kw)
    s = sp.Sustain(bot, clock=clock, sleep=clock.sleep)
    s.room = "kefang_sleep"
    return s, bot, clock


class LearnOutcomeTest(unittest.TestCase):
    def test_throttled_before_uses_last_known(self):
        # 04:10:38 incident: before=None (throttled), after=67.76, pot 722->670
        self.assertEqual(sp.learn_outcome(None, 67.76, 722, 670, last_cuff=67.64), "progress")

    def test_throttled_both_uses_potential(self):
        self.assertEqual(sp.learn_outcome(None, None, 722, 670), "progress")
        self.assertEqual(sp.learn_outcome(None, None, 722, 722), "none")

    def test_unreadable_everything_unknown(self):
        self.assertEqual(sp.learn_outcome(None, None, None, None), "unknown")
        self.assertEqual(sp.learn_outcome(None, 67.76, None, None), "unknown")

    def test_confirmed_none(self):
        self.assertEqual(sp.learn_outcome(67.64, 67.64, 722, 722), "none")

    def test_normal_progress(self):
        self.assertEqual(sp.learn_outcome(67.88, 68.01, 613, 554), "progress")


class SkillsThrottleTest(unittest.TestCase):
    def test_retries_after_throttle(self):
        s, bot, clock = make()
        self.assertEqual(s.skills()["cuff"], 67.64)
        # second read right away would be throttled; skills() must wait and retry
        self.assertEqual(s.skills()["cuff"], 67.64)
        self.assertNotIn(THROTTLE, [])

    def test_gives_up_with_none_not_stale(self):
        s, bot, clock = make()
        s.skills()
        bot.cha_always_bad = True
        lv = s.skills()
        self.assertIsNone(lv["cuff"])
        self.assertEqual(s.last_skills["cuff"], 67.64)


class BothBlockedTest(unittest.TestCase):
    def incident_0410(self):
        """Reproduce 04:10: practice cha, 10 s later learn's before-cha is throttled."""
        s, bot, clock = make()
        s.skills()  # practice's cha at 04:10:28
        clock.t += 9
        s.cuff_blocked = s.sword_blocked = True
        return s, bot, clock

    def test_throttled_before_check_does_not_idle(self):
        s, bot, clock = self.incident_0410()
        s.after_both_blocked({"pot": 722})
        self.assertGreater(bot.cuff, 67.64)
        # learning progressed but 基本拳法 < 68: still blocked -> no long idle
        self.assertTrue(s.cuff_blocked and s.sword_blocked)
        self.assertLessEqual(s.idle_until, clock.t)

    def test_continues_learning_until_unlocked(self):
        s, bot, clock = self.incident_0410()
        visits = 0
        while s.cuff_blocked and s.sword_blocked and visits < 10:
            self.assertLessEqual(s.idle_until, clock.t, "long idle while potential remains")
            s.after_both_blocked({"pot": bot.pot})
            visits += 1
            # no bouncing: between learning visits 太极剑法 is never practised
        self.assertFalse(s.cuff_blocked)
        self.assertGreaterEqual(bot.cuff, 68.00)
        self.assertFalse(any(c.startswith("lian sword") for c in bot.cmds))
        self.assertLessEqual(visits, 4)

    def test_unlocked_after_learning_resumes(self):
        s, bot, clock = make(cuff=67.95, unlock_at=68.00)
        s.cuff_blocked = s.sword_blocked = True
        s.after_both_blocked({"pot": 722})
        self.assertFalse(s.cuff_blocked)
        self.assertEqual(s.idle_until, 0.0)

    def test_no_progress_backs_off_not_spin(self):
        s, bot, clock = make()
        bot.learn_fails = True
        s.cuff_blocked = s.sword_blocked = True
        s.after_both_blocked({"pot": 722})
        first = s.idle_until - clock.t
        self.assertLessEqual(first, sp.SHORT_RETRY + 1)
        s.idle_until = 0
        s.after_both_blocked({"pot": 722})
        self.assertGreater(s.idle_until - clock.t, sp.SHORT_RETRY + 1)

    def test_unreadable_checks_short_retry_then_backoff(self):
        s, bot, clock = make()
        bot.cha_always_bad = True
        bot.learn_fails = True  # no potential spent, no levels readable
        s.hp = lambda: None     # potential unreadable too -> outcome unknown
        s.cuff_blocked = s.sword_blocked = True
        waits = []
        for _ in range(sp.UNKNOWN_LIMIT):
            s.idle_until = 0
            s.after_both_blocked({"pot": 722})
            waits.append(s.idle_until - clock.t)
        self.assertLessEqual(waits[0], sp.SHORT_RETRY + 1)
        self.assertGreater(waits[-1], sp.SHORT_RETRY + 1)

    def test_insufficient_potential_long_idle(self):
        s, bot, clock = make(pot=10)
        s.cuff_blocked = s.sword_blocked = True
        s.after_both_blocked({"pot": 10})
        self.assertGreater(s.idle_until - clock.t, sp.SHORT_RETRY + 1)
        self.assertFalse(any(c.startswith("xue") for c in bot.cmds))


class LookRetryTest(unittest.TestCase):
    def test_command_marker_only_is_retried(self):
        s, bot, clock = make()
        replies = [">>> [2026-12-28 14:45:40] look\n", SLEEP_ROOM]

        def send(cmd, wait=3.0, quiet=0.5):
            bot.cmds.append(cmd)
            return replies.pop(0)

        bot.send = send
        self.assertEqual(s.look(), "kefang_sleep")
        self.assertEqual(bot.cmds, ["look", "look"])

    def test_unrecognized_reply_retries_then_reports_unknown(self):
        s, bot, clock = make()

        def send(cmd, wait=3.0, quiet=0.5):
            bot.cmds.append(cmd)
            return "某处 -\n    没有收录的地方。\n> \n"

        bot.send = send
        self.assertIsNone(s.look())
        self.assertEqual(bot.cmds.count("look"), 3)


class TreeRouteTest(unittest.TestCase):
    def test_tree_route(self):
        self.assertEqual(sp.room_of("乌鸦岭 -\n    这里明显的方向有 southwestdown 和 northeastdown。\n    樟树(Zhang shu)\n"), "wuya")
        self.assertEqual(sp.room_of("山路 -\n    这里明显的方向有 southeast 和 northwestup。\n"), "shanlu_n")
        self.assertEqual(sp.room_of("山路 -\n    这里明显的方向有 southwestup、northwest、westup 和 northeastdown。\n"), "shanlu_s")
        self.assertEqual([c for c, _ in sp.find_route("kefang_sleep", "wuya")],
                         ["w", "w", "n", "n", "n", "n", "nw", "sed", "se", "swu"])
        self.assertEqual([c for c, _ in sp.find_route("wuya", "kefang_sleep")],
                         ["ned", "nw", "nwu", "se", "s", "s", "s", "s", "e", "e"])

    def test_neili_parsed(self):
        st = sp.parse_hp("│【气血】 575     / 621      [100%]    │【内力】 817     / 1150    (+  25)  │")
        self.assertEqual(st["neili"], 817)

class AnsiAndStudyTest(unittest.TestCase):
    def test_parse_skill_strips_embedded_ansi(self):
        tainted = (
            "│  基本指法(finger)                            │不堪一击    │\x1b[2;37;0m    3.00/85   │\n"
            "│  基本剑法(sword)                             │不足挂齿    │   81.06\x1b[2;37;0m/85   │\n"
        )
        self.assertEqual(sp.parse_skill(tainted, "sword"), 81.06)
        self.assertEqual(sp.parse_skill(tainted, "finger"), 3.0)

    def test_study_sword_book_detects_level_up_even_if_cha_unreadable(self):
        s, bot, _ = make()
        bot.cha_always_bad = True
        orig_send = bot.send

        def send(cmd, wait=3.0, quiet=0.5):
            if cmd == "du sword book for 12":
                bot.cmds.append(cmd)
                return "你的「基本剑法」进步了！\n你研读了十二次有关基本剑法的技巧，似乎有点心得。\n> \n"
            return orig_send(cmd, wait=wait, quiet=quiet)

        bot.send = send
        self.assertEqual(s.study_sword_book(), "level_up")


class FreeCaiqiIdleTest(unittest.TestCase):
    def test_maybe_free_caiqi_skips_outside_window(self):
        s, bot, clock = make()
        orig_send = bot.send

        def send(cmd, wait=3.0, quiet=0.5):
            if cmd == "time":
                bot.cmds.append(cmd)
                return "现在是侠纪年十二月三十一日 下午时分。\n> \n"
            return orig_send(cmd, wait=wait, quiet=quiet)

        bot.send = send
        self.assertFalse(s.maybe_free_caiqi({"food": 250, "water": 250, "pot": 477}))
        self.assertIn("time", bot.cmds)
        self.assertEqual(s.caiqi_cooldown_until, 0.0)

    def test_maybe_free_caiqi_runs_in_open_window_and_sets_cooldown(self):
        from menpai.wudang import free_caiqi as fc
        s, bot, clock = make()
        clock.t = 2000.0
        orig_send = bot.send

        def send(cmd, wait=3.0, quiet=0.5):
            if cmd == "time":
                bot.cmds.append(cmd)
                return "现在是侠纪年十二月三十一日 正午时分。\n> \n"
            return orig_send(cmd, wait=wait, quiet=quiet)

        bot.send = send
        calls = []

        class StubCaiqi:
            def __init__(self, *args, **kwargs):
                calls.append("init")
            def run(self, wait_minutes=0):
                calls.append(("run", wait_minutes))
                return {
                    "ok": True,
                    "home": True,
                    "before": {"taoism": 83.84, "max_neili": 1153, "max_jingli": 1162, "pot": 477},
                    "after": {"taoism": 83.92, "max_neili": 1156, "max_jingli": 1163, "pot": 477},
                }

        orig_cls = fc.FreeCaiqi
        fc.FreeCaiqi = StubCaiqi
        try:
            ok = s.maybe_free_caiqi({"food": 250, "water": 250, "pot": 477})
            self.assertTrue(ok)
            self.assertEqual(calls, ["init", ("run", 0)])
            self.assertEqual(s.caiqi_cooldown_until, 2000.0 + sp.CAIQI_COOLDOWN_OK)
            self.assertIn("wield qingfeng sword", bot.cmds)
            calls.clear()
            self.assertFalse(s.maybe_free_caiqi({"food": 250, "water": 250, "pot": 477}))
            self.assertEqual(calls, [])
        finally:
            fc.FreeCaiqi = orig_cls

    def test_maybe_free_caiqi_handles_stop_and_backs_off(self):
        from menpai.wudang import free_caiqi as fc
        s, bot, clock = make()
        clock.t = 3000.0
        orig_send = bot.send

        def send(cmd, wait=3.0, quiet=0.5):
            if cmd == "time":
                bot.cmds.append(cmd)
                return "现在是侠纪年十二月三十一日 午夜时分。\n> \n"
            return orig_send(cmd, wait=wait, quiet=quiet)

        bot.send = send

        class StopCaiqi:
            def __init__(self, *args, **kwargs):
                pass
            def run(self, wait_minutes=0):
                raise fc.Stop("气血或精神不足 80%，不出发")

        orig_cls = fc.FreeCaiqi
        fc.FreeCaiqi = StopCaiqi
        try:
            self.assertFalse(s.maybe_free_caiqi({"food": 250, "water": 250, "pot": 477}))
            self.assertEqual(s.caiqi_cooldown_until, 3000.0 + sp.CAIQI_COOLDOWN_RETRY)
        finally:
            fc.FreeCaiqi = orig_cls
