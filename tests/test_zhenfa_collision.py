import pathlib
import sys
import time
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "menpai" / "wudang"))
import wdq  # noqa: E402
import wudang_quests as wq  # noqa: E402

# session.log 2026-12-24 15:01:09
START = """阵法教习从远处跑过说到：今天练『正五行阵』，请大家注意走位(zouwei)！
『正五行阵』按照五行相生进行排阵，金生水，水生木，木生火，火生土，土生金。
大家一会儿按照我公布的方位走(zouwei)到自己负责的位置中，然后注意按照『正五行阵』开始走位(zouwei)。
沈青岚一会儿站在火位。
清悟一会儿站在木位。
> """
# session.log 2026-12-24 15:01:40
COLLISION = """>>> [2026-12-24 15:01:40] look
你和清悟撞到了一起，两个人都受伤了，出去疗疗伤再回来演习阵法吧。
你站错了方位，整个五行阵全都乱套了，大家只好都停下来！
小校场 - 
    这里明显的方向有 south、north 和 east。
> """
DONE = "阵法教习挥了挥旗喊道：五行阵演练到此结束，大家走位都非常精确，看来以后有希望演练武当秘传的真武七截阵。\n> "
XCW = "小校场 - \n    这里明显的方向有 south、north 和 east。\n> "
XC_NE = "小校场 - \n    这里明显的方向有 east、northeast 和 north。\n> "
XC_NW = "小校场 - \n    这里明显的方向有 west、northwest 和 north。\n> "
SHIFANG = "十方堂 - ★\n    这里明显的方向有 northwest、northeast、north、southdown、southwest、west、east 和 southeast。\n> "
BLOCK = "你正在演习阵法，请演习完阵法以后再离开！\n> "


class DrillBot:
    def __init__(self, pulls, send_reply=None):
        self.pulls = list(pulls)
        self.sent = []
        self.raw = []
        self.send_reply = send_reply or {}

    def send(self, cmd, wait=3.0, quiet=0.8, until=None):
        self.sent.append(cmd)
        if cmd == "w":
            return XCW
        if cmd == "zhenfa":
            return START
        return self.send_reply.get(cmd, "> ")

    def pull(self):
        if self.pulls:
            return self.pulls.pop(0)
        time.sleep(0.01)
        return ""

    def _raw_send(self, line):
        self.raw.append(line)


class ZhenfaCollisionTests(unittest.TestCase):
    def test_collision_message_ends_drill_as_failure_and_marks_injury(self):
        bot = DrillBot(["", COLLISION])
        with patch.object(wq.time, "sleep", lambda s: None):
            ok = wq.do_zhenfa(bot, turn_in=False)
        self.assertFalse(ok)
        self.assertEqual(bot.zhenfa_status, "FAIL")
        self.assertTrue(bot.zhenfa_injured)
        self.assertEqual(bot.raw[0], "zouwei 火")
        # leaves by the known exit, no wandering
        self.assertEqual([c for c in bot.sent if c in ("e", "n", "s")], ["e"])

    def test_old_failure_words_still_detected_and_done_still_done(self):
        self.assertTrue(wq.ZHENFA_FAIL_RE.search("你站错了方位，整个五行阵全都乱套了，大家只好都停下来！"))
        self.assertTrue(wq.ZHENFA_FAIL_RE.search("你和清悟撞到了一起，两个人都受伤了，出去疗疗伤再回来演习阵法吧。"))
        bot = DrillBot([DONE])
        self.assertTrue(wq.do_zhenfa(bot, turn_in=False))
        self.assertEqual(bot.zhenfa_status, "DONE")
        self.assertFalse(bot.zhenfa_injured)

    def test_does_not_walk_away_while_still_drilling(self):
        # Leaving is refused while the drill runs; the drill then ends normally.
        bot = DrillBot([], send_reply={"e": BLOCK})
        pulls_after = [DONE]
        orig_send = bot.send

        def send(cmd, **kw):
            out = orig_send(cmd, **kw)
            if cmd == "e" and pulls_after:
                bot.pulls.extend(pulls_after)
                pulls_after.clear()
                bot.send_reply["e"] = SHIFANG
            return out
        bot.send = send
        # force the main loop to give up by silence: shrink waits
        with patch.object(wq.time, "sleep", lambda s: None), \
                patch.object(wq, "_wait_zhenfa_end", wraps=wq._wait_zhenfa_end):
            bot.pulls = []
            t = [0.0]

            def fake_time():
                t[0] += 5.0
                return t[0]
            with patch.object(wq.time, "time", fake_time):
                ok = wq.do_zhenfa(bot, turn_in=False)
        self.assertTrue(ok)
        self.assertEqual(bot.sent.count("e"), 2)


class RoomBot:
    """Rooms keyed by name; moves follow the verified 小校场 corner graph."""
    GRAPH = {
        ("W", "e"): "SHIFANG",
        ("W", "s"): "S",
        ("S", "n"): "W",
        ("S", "e"): "NW",
        ("S", "ne"): "SHIFANG",
        ("NW", "w"): "S",
    }
    LOOKS = {"W": XCW, "S": XC_NE, "NW": XC_NW, "SHIFANG": SHIFANG}

    def __init__(self, start="S", drilling_moves=0, drill_end=COLLISION):
        self.pos = start
        self.sent = []
        self.drilling_moves = drilling_moves
        self.drill_end = drill_end
        self.pulls = []

    def send(self, cmd, wait=3.0, quiet=0.5, until=None):
        self.sent.append(cmd)
        if cmd == "look":
            return self.LOOKS[self.pos]
        if cmd == "hp":
            return "│【气血】 102     / 102      [102%]    │\n│【状态】 受伤、极度疲倦│\n> "
        if cmd == "yun heal":
            return "你全身放松，坐下来开始运功疗伤。\n你感觉体内的伤势已经完全恢复了。\n> "
        if self.drilling_moves > 0:
            self.drilling_moves -= 1
            if self.drilling_moves == 0:
                self.pulls.append(self.drill_end)
            return BLOCK
        nxt = self.GRAPH.get((self.pos, cmd))
        if nxt is None:
            return "这个方向没有出路。\n> "
        self.pos = nxt
        return self.LOOKS[nxt]

    def pull(self):
        return self.pulls.pop(0) if self.pulls else ""

    def hp(self):
        return {"气血": 102, "气血上限": 102}

    def ensure_online(self):
        return True


def make_q(bot):
    q = wdq.Q.__new__(wdq.Q)
    q.bot = bot
    q.room = None
    q.tail = ""
    q.stats = {"zhenfa": 0, "caiqi": 0, "liandan": 0, "songjing": 0, "cancel": 0}
    return q


class XiaochangReturnTests(unittest.TestCase):
    def test_from_south_corner_goes_ne_directly(self):
        bot = RoomBot("S")
        q = make_q(bot)
        self.assertTrue(q.to_shifang())
        self.assertEqual([c for c in bot.sent if c != "look"], ["ne"])

    def test_from_northwest_corner_goes_w_then_ne(self):
        bot = RoomBot("NW")
        q = make_q(bot)
        self.assertTrue(q.to_shifang())
        self.assertEqual([c for c in bot.sent if c != "look"], ["w", "ne"])

    def test_from_west_side_goes_e(self):
        bot = RoomBot("W")
        q = make_q(bot)
        self.assertTrue(q.to_shifang())
        self.assertEqual([c for c in bot.sent if c != "look"], ["e"])

    def test_waits_without_wandering_while_drill_runs(self):
        bot = RoomBot("W", drilling_moves=1)
        q = make_q(bot)
        with patch.object(wdq.time, "sleep", lambda s: None):
            self.assertTrue(q.to_shifang())
        moves = [c for c in bot.sent if c != "look"]
        self.assertEqual(moves, ["e", "e"])
        self.assertTrue(bot.zhenfa_injured)

    def test_heal_if_injured_uses_yun_heal(self):
        bot = RoomBot("SHIFANG")
        bot.zhenfa_injured = True
        q = make_q(bot)
        self.assertTrue(q.heal_if_injured())
        self.assertIn("yun heal", bot.sent)


if __name__ == "__main__":
    unittest.main()
