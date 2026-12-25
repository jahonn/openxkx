"""Offline tests for automated 武当侠客 (fighter) quest in wdq.py."""
import inspect
import os
import sys
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import menpai.wudang.wdq as wdq  # noqa: E402


class FakeBot:
    def __init__(self, hpbrief_seq=None, wait_seq=None):
        self.hpbrief_seq = list(hpbrief_seq or [])
        self.wait_seq = list(wait_seq or [])
        self.sent = []

    def send(self, cmd, wait=3.0, quiet=0.5, until=None):
        self.sent.append(cmd)
        return ""

    def hpbrief(self):
        if len(self.hpbrief_seq) > 1:
            return self.hpbrief_seq.pop(0)
        return self.hpbrief_seq[0] if self.hpbrief_seq else {
            "exp": 68660, "pot": 3707, "max_neili": 605, "neili": 605,
            "max_jingli": 200, "jingli": 200,
            "max_qi": 364, "eff_qi": 364, "qi": 364,
            "max_jing": 210, "eff_jing": 210, "jing": 210,
        }

    def wait_output(self, maxwait=2.0, quiet=0.4):
        if self.wait_seq:
            return self.wait_seq.pop(0)
        return ""

    def ensure_online(self):
        return True


def make_q(bot=None):
    q = wdq.Q.__new__(wdq.Q)
    q.bot = bot or FakeBot()
    q.room = "十方堂"
    q.tail = ""
    q.stats = {"zhenfa": 0, "caiqi": 0, "liandan": 0, "songjing": 0, "xiake": 0, "cancel": 0}
    q.fullme_block = False
    q._identity = None
    return q


class XiakeDispatchTests(unittest.TestCase):
    def test_classify(self):
        reply = "冲虚道长说道：「山下双井子村的崔老汉似乎有点麻烦，你现在下山一趟帮他解决麻烦。」"
        self.assertEqual(wdq.classify_quest_reply(reply), "xiake")

    def test_loop_dispatches_to_do_xiake(self):
        src = inspect.getsource(wdq.Q.loop)
        start = src.index('qtype == "xiake"')
        branch = src[start:src.index("else:", start)]
        self.assertIn("self.do_xiake()", branch)
        self.assertNotIn("xiake skipped", branch)


class XiakeTargetAndPrepTests(unittest.TestCase):
    def test_char_identity_parses_score(self):
        q = make_q()
        score_out = (
            "┌───人物详情──────────────────────┬────────┐\n"
            "│ 武当派道童 测试道童(Testuser) √                          │\n"
        )
        q.send = lambda cmd, **kw: score_out
        self.assertEqual(q._char_identity(), ("测试道童", "testuser"))

    def test_char_identity_ignores_ambient_rumor_and_qq_lines(self):
        q = make_q()
        score_out = (
            "【谣言】某人: 听说路人甲(otheruser)在百晓生任务中获得一颗宝物!\n"
            "【北侠QQ群】屠鸡勇士 某门派-路人乙(Othertwo)(123456): hi\n"
            "┌───人物详情──────────────────────┬────────┐\n"
            "│ 武当派道童 测试道童(Testuser) √                            │\n"
        )
        q.send = lambda cmd, **kw: score_out
        self.assertEqual(q._char_identity(), ("测试道童", "testuser"))

    def test_parse_my_tufeitou_ignores_other_players(self):
        tail = (
            "    三位路人甲的土匪头(Otheruser's tufeitou)\n"
            "    测试道童的土匪头(Testuser's tufeitou)\n"
        )
        self.assertEqual(
            wdq.Q._parse_my_tufeitou(tail, "测试道童", "testuser"),
            "testuser's tufeitou",
        )
        other_only = "    三位路人甲的土匪头(Otheruser's tufeitou)\n"
        self.assertIsNone(wdq.Q._parse_my_tufeitou(other_only, "测试道童", "testuser"))

    def test_prep_rejects_weak_character_but_allows_605_364(self):
        weak_bot = FakeBot(hpbrief_seq=[{"max_neili": 80, "neili": 80, "max_qi": 150, "eff_qi": 150, "qi": 150}])
        q = make_q(weak_bot)
        self.assertFalse(q._prep_xiake_combat())
        self.assertEqual(weak_bot.sent, [])

        ok_bot = FakeBot(hpbrief_seq=[{"max_neili": 605, "neili": 605, "max_qi": 364, "eff_qi": 364, "qi": 364}])
        q2 = make_q(ok_bot)
        sent = []
        q2.send = lambda cmd, **kw: (sent.append(cmd), "")[1]
        q2.inventory = lambda: "│            青锋剑  (+60) [主兵]            [护腿] -- │"
        self.assertTrue(q2._prep_xiake_combat())
        self.assertIn("wimpy 65", sent)

    def test_prep_sets_wimpy_and_jiali(self):
        bot = FakeBot()
        q = make_q(bot)
        sent = []
        q.send = lambda cmd, **kw: (sent.append(cmd), "")[1]
        q.inventory = lambda: "│            青锋剑  (+60) [主兵]            [护腿] -- │"
        self.assertTrue(q._prep_xiake_combat())
        self.assertIn("wimpy 65", sent)
        self.assertTrue(any(c.startswith("jiali ") for c in sent), sent)
        self.assertNotIn("wield sword", sent)

    def test_prep_wields_sword_or_fetches_backup_from_wuqishi(self):
        bot = FakeBot()
        q = make_q(bot)
        sent = []
        q.send = lambda cmd, **kw: (sent.append(cmd), "")[1]
        q.inventory = lambda: "│                       -- [主兵]            [护腿] -- │"
        q.where = lambda: "十方堂"
        q._walk_checked = lambda steps: True
        q.to_shifang = lambda: True
        self.assertTrue(q._prep_xiake_combat())
        self.assertIn("wield sword", sent)
        self.assertIn("get zhujian", sent)
        self.assertIn("wield zhujian", sent)


class XiakeCombatTests(unittest.TestCase):
    def test_hit_and_run_retreat_then_kill_and_loot(self):
        # Round 1: qi drops below 50% -> tactical retreat -> recover -> Round 2: kill & loot
        hp_seq = [
            {"max_qi": 450, "eff_qi": 450, "qi": 450, "max_neili": 600, "neili": 550},  # pre-round 1 prepare
            {"max_qi": 450, "eff_qi": 450, "qi": 180, "max_neili": 600, "neili": 500},  # round 1 mid-fight low qi -> retreat
            {"max_qi": 450, "eff_qi": 450, "qi": 450, "max_neili": 600, "neili": 550},  # pre-round 2 prepare
            {"max_qi": 450, "eff_qi": 450, "qi": 400, "max_neili": 600, "neili": 550},  # round 2 victory
        ]
        wait_seq = [
            "你一招「三环套月」刺向测试道童的土匪头！\n路人甲的土匪头死了。\n",  # other player's kill: must NOT trigger win
            "你消灭了武当山周围无恶不作的土匪，附近地村民都非常感激！\n测试道童的土匪头死了。\n",
        ]
        bot = FakeBot(hpbrief_seq=hp_seq, wait_seq=wait_seq)
        q = make_q(bot)
        q.room = "山路"
        sent = []

        def fake_send(cmd, **kw):
            sent.append(cmd)
            if cmd == "get zhuozi from corpse 2":
                return "你从滕人子的尸体身上搜出一双银镯子。"
            return ""

        q.send = fake_send
        q.where = lambda: q.room
        q._recover_for_combat = lambda **kw: True
        q._walk_hostile_safe = lambda steps: (setattr(q, "room", "竹楼"), True)[1]
        q._retreat_from_zhulou = lambda: (setattr(q, "room", "山路"), True)[1]
        q.look = lambda: ("竹楼", "north", "    测试道童的土匪头(Testuser's tufeitou)\n")

        self.assertTrue(q._fight_tufeitou("测试道童", "testuser", max_rounds=4))
        self.assertEqual(sent.count("kill testuser's tufeitou"), 2)
        self.assertIn("get zhuozi from corpse 2", sent)

    def test_abort_on_sect_rescue(self):
        bot = FakeBot(wait_seq=["一阵白光闪过，你被送到了太极真意阁。\n"])
        q = make_q(bot)
        q.room = "山路"
        q.send = lambda cmd, **kw: ""
        q.where = lambda: q.room
        q._recover_for_combat = lambda **kw: True
        q._walk_hostile_safe = lambda steps: (setattr(q, "room", "竹楼"), True)[1]
        q._retreat_from_zhulou = lambda: (setattr(q, "room", "山路"), True)[1]
        q.look = lambda: ("竹楼", "north", "    测试道童的土匪头(Testuser's tufeitou)\n")

        self.assertFalse(q._fight_tufeitou("测试道童", "testuser", max_rounds=3))

    def test_mv_hostile_safe_retries_flee_failure(self):
        q = make_q()
        replies = iter([
            "你逃跑失败。\n",
            "",  # halt
            "山路 -\n    这里明显的方向有 east 和 northeast。\n",
        ])
        sent = []
        q.send = lambda cmd, **kw: (sent.append(cmd), next(replies, ""))[1]
        q.look = lambda: ("华阳岩", "northdown southwest", "")
        with patch("time.sleep"):
            self.assertTrue(q._mv_hostile_safe("sw", "山路"))
        self.assertEqual(sent, ["sw", "halt", "sw"])


    def test_mv_hostile_safe_kills_blocking_road_bandit(self):
        q = make_q()
        replies = iter([
            "土匪把路一挡，狞笑道：怎么，想溜，没那么容易！\n",
            "你对着土匪喝道：今日不是你死就是我活！\n",  # kill tufei
            "山路 -\n    这里明显的方向有 east 和 northeast。\n",
        ])
        sent = []
        q.send = lambda cmd, **kw: (sent.append(cmd), next(replies, ""))[1]
        looks = iter([
            ("华阳岩", "northdown southwest", "    土匪(Tufei)\n"),
            ("华阳岩", "northdown southwest", "    土匪的尸体(Corpse)\n"),
        ])
        q.look = lambda: next(looks, ("华阳岩", "northdown southwest", ""))
        q.bot.wait_seq = ["土匪死了。\n"]
        with patch("time.sleep"):
            self.assertTrue(q._mv_hostile_safe("sw", "山路"))
        self.assertEqual(sent, ["sw", "kill tufei", "sw"])


    def test_heavy_hit_half_qi_retreats_and_reengages(self):
        # First hit drops qi to 49%/95% (like 12:58 冰河开冻 174 dmg) -> retreat immediately -> Round 2 kills
        wait_seq = [
            "( 你似乎十分疲惫，看来需要好好休息了。)『测试道童(damage:+174 气血:49%/95%)』\n",
            "你消灭了武当山周围无恶不作的土匪，附近地村民都非常感激！\n测试道童的土匪头死了。\n",
        ]
        bot = FakeBot(wait_seq=wait_seq)
        q = make_q(bot)
        q.room = "山路"
        sent = []
        retreats = []

        def fake_send(cmd, **kw):
            sent.append(cmd)
            if cmd == "get zhuozi from corpse":
                return "你从土匪头的尸体身上搜出一双银镯子。"
            return ""

        q.send = fake_send
        q.where = lambda: q.room
        q._recover_for_combat = lambda **kw: True
        q._walk_hostile_safe = lambda steps: (setattr(q, "room", "竹楼"), True)[1]
        q._retreat_from_zhulou = lambda: (retreats.append(True), setattr(q, "room", "山路"), True)[1]
        q.look = lambda: ("竹楼", "north", "    测试道童的土匪头(Testuser's tufeitou)\n")

        self.assertTrue(q._fight_tufeitou("测试道童", "testuser", max_rounds=4))
        self.assertEqual(sent.count("kill testuser's tufeitou"), 2)
        self.assertGreaterEqual(len(retreats), 2)

    def test_has_hostile_npc_ignores_corpse(self):
        corpse_look = (
            "华阳岩 -\n    这里明显的方向有 northdown 和 southwest。\n"
            "    土匪的尸体(Corpse)\n"
        )
        alive_look = (
            "华阳岩 -\n    这里明显的方向有 northdown 和 southwest。\n"
            "    土匪(Tufei)\n"
        )
        self.assertFalse(wdq.has_hostile_npc(corpse_look))
        self.assertTrue(wdq.has_hostile_npc(alive_look))


class XiakeEndToEndTests(unittest.TestCase):
    def test_do_xiake_happy_path(self):
        q = make_q()
        sent = []

        def fake_send(cmd, **kw):
            sent.append(cmd)
            if cmd == "ask cui about 麻烦":
                return "崔老汉说到：前几天村子里面来了几个土匪，把银镯子给抢走了！"
            if cmd == "give yin zhuozi to cui":
                return "崔老汉紧紧地抓住你的手，抽泣地说道：『太感谢了！』"
            return ""

        q.send = fake_send
        q._prep_xiake_combat = lambda: True
        q._recover_for_combat = lambda **kw: True
        q._char_identity = lambda: ("测试道童", "testuser")
        q.go_yuzhengong = lambda: True
        q._walk_checked = lambda steps: True
        q._walk_hostile_safe = lambda steps: True
        q._fight_tufeitou = lambda name, uid: True
        q.go_shifang_from_yuzhengong = lambda: True
        q.turnin = lambda: "冲虚道长说道：「你非常出色地完成了侠客任务。」特奖励：三百点经验。"
        q.heal_if_injured = lambda: False
        cancelled = []
        q.cancel = lambda why="": cancelled.append(why)

        self.assertTrue(q.do_xiake())
        self.assertEqual(q.stats["xiake"], 1)
        self.assertEqual(cancelled, [])
        self.assertIn("drop ma sheng", sent)

    def test_do_xiake_aborts_and_cancels_when_combat_impossible(self):
        q = make_q()
        q._prep_xiake_combat = lambda: True
        q._recover_for_combat = lambda **kw: True
        q._char_identity = lambda: ("测试道童", "testuser")
        q.go_yuzhengong = lambda: True
        q._walk_checked = lambda steps: True
        q._walk_hostile_safe = lambda steps: True
        q.send = lambda cmd, **kw: "崔老汉说到：银镯子给抢走了！"
        q._fight_tufeitou = lambda name, uid: False
        returned = []
        q._return_from_xiake_area = lambda: (returned.append(True), True)[1]
        q.to_shifang = lambda: True
        q.heal_if_injured = lambda: True
        cancelled = []
        q.cancel = lambda why="": cancelled.append(why)

        self.assertFalse(q.do_xiake())
        self.assertEqual(q.stats["xiake"], 0)
        self.assertTrue(returned)
        self.assertEqual(len(cancelled), 1)
        self.assertIn("unable to defeat 土匪头 safely", cancelled[0])

    def test_route_tables_consistent(self):
        self.assertEqual(len(wdq.Q.YUZHENGONG_TO_SHANLU), len(wdq.Q.SHANLU_TO_YUZHENGONG))
        self.assertEqual(len(wdq.Q.SHANLU_TO_CAOWU), len(wdq.Q.CAOWU_TO_SHANLU))
        self.assertEqual(wdq.Q.TAIZIPO_TO_YUZHENGONG[-1][1], "遇真宫")
        self.assertEqual(wdq.Q.SHANLU_TO_CAOWU[-1][1], "草屋")


    def test_to_shifang_delegates_from_xiake_area(self):
        q = make_q()
        q.where = lambda: "华阳岩"
        called = []
        q._return_from_xiake_area = lambda: (called.append(True), True)[1]
        self.assertTrue(q.to_shifang())
        self.assertTrue(called)


    def test_retreat_from_zhulou_recovers_from_xiaoshulin_double_flee(self):
        q = make_q()
        rooms = iter(["小树林", "山寨", "山路", "山路"])
        q.where = lambda: next(rooms, "山路")
        moves = []
        q._mv_hostile_safe = lambda d, expect, **kw: (moves.append((d, expect)), True)[1]
        self.assertTrue(q._retreat_from_zhulou())
        self.assertEqual(moves, [("enter", "山寨"), ("w", "山路")])


    def test_count_my_tufeitou_counts_chinese_multipliers_and_ignores_others(self):
        tail = (
            "    三位测试道童的土匪头(Testuser's tufeitou)\n"
            "    二位路人甲的土匪头(Otheruser's tufeitou)\n"
            "    测试道童的土匪头的尸体(Corpse)\n"
        )
        self.assertEqual(wdq.Q._count_my_tufeitou(tail, "测试道童", "testuser"), 3)
        two_lines = (
            "    测试道童的土匪头(Testuser's tufeitou)\n"
            "    测试道童的土匪头(Testuser's tufeitou)\n"
        )
        self.assertEqual(wdq.Q._count_my_tufeitou(two_lines, "测试道童", "testuser"), 2)

    def test_fight_retreats_immediately_when_surrounded_by_stacked_bosses(self):
        q = make_q()
        q.room = "山路"
        sent = []
        q.send = lambda cmd, **kw: (sent.append(cmd), "")[1]
        q.where = lambda: q.room
        q._recover_for_combat = lambda **kw: True

        def fake_enter(steps):
            q.room = "竹楼"
            q.tail = (
                "    三位测试道童的土匪头(Testuser's tufeitou)\n"
                "测试道童的土匪头喝道：「你，看招！」\n"
                "看起来测试道童的土匪头想杀死你！\n"
            )
            return True

        retreats = []
        q._walk_hostile_safe = fake_enter
        q._retreat_from_zhulou = lambda: (retreats.append(True), setattr(q, "room", "山路"), True)[1]

        # Stacked + aggro on entry no longer aborts before fighting: engage one boss.
        q._fight_tufeitou("测试道童", "testuser", max_rounds=3)
        self.assertNotEqual([c for c in sent if c.startswith("kill ")], [])

    def test_fight_retreats_on_failed_escape_line(self):
        wait_seq = [
            "看来该找机会逃跑了...\n你逃跑失败。\n",
            "你消灭了武当山周围无恶不作的土匪，附近地村民都非常感激！\n测试道童的土匪头死了。\n",
        ]
        bot = FakeBot(wait_seq=wait_seq)
        q = make_q(bot)
        q.room = "山路"
        sent = []
        retreats = []
        q.send = lambda cmd, **kw: (sent.append(cmd), "你从土匪头的尸体身上搜出一双银镯子。" if cmd == "get zhuozi from corpse" else "")[1]
        q.where = lambda: q.room
        q._recover_for_combat = lambda **kw: True
        q._walk_hostile_safe = lambda steps: (setattr(q, "room", "竹楼"), setattr(q, "tail", "    测试道童的土匪头(Testuser's tufeitou)\n"), True)[2]
        q._retreat_from_zhulou = lambda: (retreats.append(True), setattr(q, "room", "山路"), True)[1]

        self.assertTrue(q._fight_tufeitou("测试道童", "testuser", max_rounds=3))
        self.assertGreaterEqual(len(retreats), 2)


    def test_escape_jail_bribes_yuzu_and_exits_to_shanzhai(self):
        q = make_q()
        looks = iter([
            ("监狱", "south", ""),
            ("监狱", "north", "    狱卒(Yu zu)\n"),
            ("山寨", "west、eastup、south 和 out", ""),
        ])
        q.look = lambda: next(looks, ("山寨", "west", ""))
        moves = []
        sent = []
        q.mv = lambda d, **kw: (moves.append(d), True)[1]
        q.send = lambda cmd, **kw: (
            sent.append(cmd),
            "狱卒左右张望了一下，偷偷替你打开通往南边的小门。\n你拿出十两白银(Silver)给狱卒。",
        )[1]
        self.assertTrue(q._escape_jail())
        self.assertEqual(sent, ["give 10 silver to yu zu"])
        self.assertEqual(moves, ["s", "s"])

    def test_escape_jail_fails_cleanly_when_insufficient_silver(self):
        q = make_q()
        q.look = lambda: ("监狱", "north", "    狱卒(Yu zu)\n")
        sent = []
        q.send = lambda cmd, **kw: (sent.append(cmd), "你身上没有那么多白银。")[1]
        self.assertFalse(q._escape_jail())
        # Bribe is tried once; without 10 silver the fallback is the 狱卒 knockout
        # rescue (sect rescue -> 太极真意阁).  Here the fake never leaves 监狱, so it
        # fails, but it must not re-bribe in a loop.
        self.assertEqual(sent[0], "give 10 silver to yu zu")
        self.assertEqual(sent.count("give 10 silver to yu zu"), 1)
        self.assertIn("kill yu zu", sent)
        self.assertIn("wear all", sent)

    def test_mv_hostile_safe_rejects_wrong_shanlu_by_expect_exit(self):
        q = make_q()
        # Simulate wimpy fleeing from 华阳岩 into 山路(山寨口) which has northwestdown/southup/east
        # instead of 山路(村口) which has northeast/east.
        wrong_shanlu = (
            "山路 - \n"
            "    华阳岩北麓山路渐缓。\n"
            "    这里明显的方向有 east、southup 和 northwestdown。\n"
        )
        replies = iter([
            wrong_shanlu,
            "这个方向没有出路。\n",
        ])
        q.send = lambda cmd, **kw: next(replies, "这个方向没有出路。\n")
        q.look = lambda: ("山路", "east、southup 和 northwestdown", "")
        self.assertFalse(q._mv_hostile_safe("sw", "山路", max_attempts=3, expect_exit="northeast"))

    def test_to_shifang_delegates_from_jail(self):
        q = make_q()
        q.where = lambda: "监狱"
        called = []
        q._return_from_xiake_area = lambda: (called.append(True), True)[1]
        self.assertTrue(q.to_shifang())
        self.assertTrue(called)


    def test_to_shifang_delegates_from_xiake_shanlu_without_matching_north_substring(self):
        for exits in ("northwestdown、east 和 southup", "northeast 和 east"):
            q = make_q()
            q.where = lambda: "山路"
            q.look = lambda ex=exits: ("山路", ex, "")
            called = []
            q._return_from_xiake_area = lambda: (called.append(True), True)[1]
            moved = []
            q.mv = lambda d, **kw: (moved.append(d), True)[1]
            self.assertTrue(q.to_shifang())
            self.assertTrue(called)
            self.assertEqual(moved, [])


    def test_fight_engages_1v1_when_stacked_bosses_are_non_aggro(self):
        wait_seq = [
            "你消灭了武当山周围无恶不作的土匪，附近地村民都非常感激！\n测试道童的土匪头死了。\n",
        ]
        bot = FakeBot(wait_seq=wait_seq)
        q = make_q(bot)
        q.room = "山路"
        sent = []
        q.send = lambda cmd, **kw: (
            sent.append(cmd),
            "你从土匪头的尸体身上搜出一双银镯子。" if cmd == "get zhuozi from corpse" else "",
        )[1]
        q.where = lambda: q.room
        q._recover_for_combat = lambda **kw: True
        q._walk_hostile_safe = lambda steps: (
            setattr(q, "room", "竹楼"),
            setattr(q, "tail", "    四位测试道童的土匪头(Testuser's tufeitou)\n"),
            True,
        )[2]
        q._retreat_from_zhulou = lambda: (setattr(q, "room", "山路"), True)[1]

        self.assertTrue(q._fight_tufeitou("测试道童", "testuser", max_rounds=2))
        self.assertIn("kill testuser's tufeitou", sent)
        self.assertIn("yun powerup", sent)



class XiakeCooldownAndHostileBacktrackTests(unittest.TestCase):
    def test_do_xiake_does_not_cancel_during_previous_cooldown_window(self):
        """The removed post-failure cooldown must not cancel a fresh 侠客."""
        q = make_q()
        q._xiake_cooldown_until = wdq.time.monotonic() + 600.0
        cancelled = []
        q.cancel = lambda reason="": cancelled.append(reason)
        prepped = []
        q._prep_xiake_combat = lambda: (prepped.append(True), False)[1]

        self.assertFalse(q.do_xiake())
        self.assertEqual(prepped, [True])
        self.assertFalse(any("cooldown" in c for c in cancelled))

    def test_do_xiake_retries_same_quest_without_cancel_or_reask_after_failed_fight(self):
        q = make_q()
        q._prep_xiake_combat = lambda: True
        q._recover_for_combat = lambda **kw: True
        q._char_identity = lambda: ("沈青岚", "qinglanxu")
        q.go_yuzhengong = lambda: True
        q._walk_checked = lambda steps: True
        q._walk_hostile_safe = lambda steps: True
        sent = []
        q.send = lambda cmd, **kw: (sent.append(cmd), "崔老汉说到：帮我拿回来！")[1]
        fights = []

        def fight(name, uid):
            fights.append(1)
            return len(fights) >= 2

        q._fight_tufeitou = fight
        q._return_from_xiake_area = lambda: True
        q.to_shifang = lambda: True
        q.heal_if_injured = lambda: True
        q.go_shifang_from_yuzhengong = lambda: True
        q.turnin = lambda: "冲虚道长说道：「你完成了侠客任务。」奖励"
        q.inventory = lambda: ""
        aborted = []
        q._xiake_abort = lambda reason: (aborted.append(reason), False)[1]
        cancelled = []
        q.cancel = lambda reason="": cancelled.append(reason)

        self.assertTrue(q.do_xiake())
        self.assertEqual(len(fights), 2)
        self.assertEqual(sent.count("ask cui about 麻烦"), 1)
        self.assertEqual(aborted, [])
        self.assertEqual(cancelled, [])
        self.assertFalse(hasattr(q, "_xiake_cooldown_until"))

    def test_walk_hostile_safe_recovers_when_pushed_back_to_prev_origin(self):
        q = make_q()
        q.room = "山路"
        calls = []
        recovered = []

        def fake_mv(d, expect, expect_exit=None):
            calls.append(d)
            if d == "su":
                q.room = "华阳岩"
                return True
            if d == "sw" and calls.count("sw") == 1:
                # Simulate wimpy fleeing back from 华阳岩 to 山路
                q.room = "山路"
                return False
            if d == "sw":
                q.room = "山路"
                return True
            return False

        q._mv_hostile_safe = fake_mv
        q.look = lambda: (q.room, "southup、east 和 northwestdown", "")
        q._recover_for_combat = lambda **kw: (recovered.append(kw), True)[1]

        steps = [("su", "华阳岩"), ("sw", "山路", "northeast")]
        self.assertTrue(q._walk_hostile_safe(steps))
        self.assertEqual(calls, ["su", "sw", "su", "sw"])
        self.assertEqual(len(recovered), 1)


if __name__ == "__main__":
    unittest.main()
