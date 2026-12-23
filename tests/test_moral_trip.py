"""Offline tests for menpai/wudang/moral_trip.py (never touches the game connection)."""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from menpai.wudang import moral_trip as mt
from common.gps import norm_dir

LONG = {"n": "north", "s": "south", "e": "east", "w": "west", "ne": "northeast", "nw": "northwest",
        "se": "southeast", "sw": "southwest", "nu": "northup", "nd": "northdown", "su": "southup",
        "sd": "southdown", "wu": "westup", "ed": "eastdown", "nwu": "northwestup", "nwd": "northwestdown",
        "swu": "southwestup", "sed": "southeastdown", "ned": "northeastdown", "seu": "southeastup",
        "up": "up", "enter": "enter"}


class FakeBot:
    """Graph world built from the trip routes (rooms keyed by id, since names repeat)."""

    def __init__(self, linan_arrival="客店", moral_gain=100, break_at=None, busy_once_at=None):
        self.nodes = {}
        self.moral = 0
        self.sent = []
        self.moral_gain = moral_gain
        self.break_at = break_at
        self.busy_once_at = busy_once_at
        self._busy_fired = False
        self.leg_moves = 0
        self._n = 0
        self._build(linan_arrival)

    def node(self, name, exits=None):
        self._n += 1
        nid = "r%d" % self._n
        self.nodes[nid] = {"name": name, "exits": set(exits or ()), "links": {}}
        return nid

    def link(self, a, cmd, b):
        d = norm_dir(cmd)
        self.nodes[a]["links"][d] = b
        self.nodes[a]["exits"].add(d)
        opp = mt.OPPOSITE.get(d)
        if opp:
            self.nodes[b]["links"].setdefault(opp, a)
            self.nodes[b]["exits"].add(opp)

    def _build(self, arrival):
        self.pos = self.node("紫霄殿", {"e", "n", "w", "s"})
        self.zixiao = self.pos
        cur = self.node(arrival)
        self.linan = cur
        for cmd, name, ex in mt.LINAN_TO_TOMB:
            nxt = self.node(name, ex)
            self.link(cur, cmd, nxt)
            cur = nxt
        self.nodes[cur]["exits"] |= {"nw", "s"}
        cur = self.node("客店", {"up", "w"})
        self.xiangyang = cur
        for cmd, name, ex in mt.XIANGYANG_TO_ZIXIAO:
            if name == "紫霄殿":
                nxt = self.zixiao
            else:
                nxt = self.node(name, ex)
            self.link(cur, cmd, nxt)
            cur = nxt

    def ensure_online(self):
        return True

    def hp(self):
        return {}

    def hpbrief(self):
        return {"jing": 120}

    def skills(self):
        return {}

    def wait_output(self, *a, **k):
        return ""

    def room_text(self):
        r = self.nodes[self.pos]
        ex = "、".join(LONG.get(e, e) for e in sorted(r["exits"]))
        return "    %s - \n    描述。\n    这里明显的出口有 %s。\n> " % (r["name"], ex)

    @property
    def name(self):
        return self.nodes[self.pos]["name"]

    def send(self, cmd, **kw):
        self.sent.append(cmd)
        if cmd == "look":
            return self.room_text()
        if cmd == "score":
            return "│门忠：29      │\n│道德：%d      │声望：0 │\n" % self.moral
        if cmd == "i":
            return "│路引(Lu yin)│\n"
        if cmd.startswith("travel"):
            dest = cmd.split()[1]
            if dest == "临安府":
                self.pos = self.linan
            elif dest == "襄阳":
                self.pos = self.xiangyang
            return "你拿出路引，登上了一架马车。\n车声一晃，应该已经到了目的地。\n" + self.room_text()
        if cmd == "pingdiao":
            if self.name != "岳飞墓":
                return "什么？\n"
            self.moral += self.moral_gain
            return "你站在墓前低下头凭吊.....\n你凭吊完毕,站起身来\n你感觉你的正气有所增加!\n"
        if cmd.split()[0] in ("sk", "xue", "ask", "yun", "flee"):
            return "ok\n"
        d = norm_dir(cmd)
        nxt = self.nodes[self.pos]["links"].get(d)
        if not nxt:
            return "这个方向没有出路。\n"
        if self.break_at is not None and self.pos != self.xiangyang and self._on_linan_leg():
            self.leg_moves += 1
            if self.leg_moves == self.break_at:
                wrong = self.node("怪地方", {"e", "w"})
                opp = mt.OPPOSITE[d]
                wrong_from = self.pos
                self.pos = wrong
                self.nodes[wrong]["links"][opp] = wrong_from
                return self.room_text()
        if self.busy_once_at and self.name == self.busy_once_at and not self._busy_fired:
            self._busy_fired = True
            return "武当十八盘石阶陡峭如天梯，夹道乱石纵横，每迈一步都得稳住身形，压根快不起来。\n"
        self.pos = nxt
        return self.room_text()

    def _on_linan_leg(self):
        names = {self.nodes[self.linan]["name"]} | {n for _, n, _ in mt.LINAN_TO_TOMB}
        return self.name in names


class ParseTests(unittest.TestCase):
    def test_room_with_spaces(self):
        txt = "岳  飞  墓 - \n    这里就是...\n    这里明显的出口有 northwest 和 south。\n"
        self.assertEqual(mt.parse_room(txt), ("岳飞墓", {"nw", "s"}))

    def test_score(self):
        self.assertEqual(mt.parse_score("│门忠：29     │\n│道德：1200    │声望：0│"), {"门忠": 29, "道德": 1200, "声望": 0})

    def test_reverse_route(self):
        frm = [mt.LINAN_ARRIVAL] + [n for _, n, _ in mt.LINAN_TO_TOMB[:-1]]
        rev = mt.reverse_steps([(c, f, e) for (c, _, e), f in zip(mt.LINAN_TO_TOMB, frm)])
        self.assertEqual(rev[0][1], "墓前广场")
        self.assertEqual(rev[-1][1], "客店")
        self.assertEqual(len(rev), len(mt.LINAN_TO_TOMB))

    def test_never_east_of_muqian_xiaodao(self):
        names = [n for _, n, _ in mt.LINAN_TO_TOMB]
        for bad in ("亭前小道", "碎石路", "风波亭", "墓后空地"):
            self.assertNotIn(bad, names)


class LiveWestRouteTests(unittest.TestCase):
    """The live route verified on 2026-12-24 04:08-04:10 goes west via 钱塘门 / 西湖."""

    def test_route_uses_west_gate_and_not_east_gate(self):
        names = [n for _, n, _ in mt.LINAN_TO_TOMB]
        cmds = [c for c, _, _ in mt.LINAN_TO_TOMB]
        self.assertEqual(names, ["明庆寺", "御街", "大理寺", "西大街", "钱塘门", "段家桥",
                                 "孤山路", "孤山路", "小道", "小道", "墓前小道", "墓前小道",
                                 "墓前广场", "岳飞墓"])
        self.assertEqual(cmds, ["n", "w", "s", "w", "w", "w", "sw", "sw", "nu", "n", "e", "ne", "n", "n"])
        for bad in ("东青门", "青石官道", "山路", "八字桥"):
            self.assertNotIn(bad, names)

    def test_reverse_matches_live_walk_back(self):
        frm = [mt.LINAN_ARRIVAL] + [n for _, n, _ in mt.LINAN_TO_TOMB[:-1]]
        rev = [c for c, _, _ in mt.reverse_steps([(c, f, e) for (c, _, e), f in zip(mt.LINAN_TO_TOMB, frm)])]
        self.assertEqual(rev, "s s sw w s sd ne ne e e e n e s".split())

    def test_live_east_dead_end_would_abort(self):
        # 2026-12-24 04:00: live 山路 east of 东青门 only had west/southwest.
        bot = FakeBot()
        bot.pos = bot.linan
        trip = mt.Trip(bot, target=100, max_minutes=5)
        trip.look()
        old_east = [("n", "明庆寺", None), ("w", "御街", None), ("s", "大理寺", None),
                    ("se", "八字桥", None)]
        self.assertFalse(trip.walk(old_east, record=True))


class TripTests(unittest.TestCase):
    def setUp(self):
        self._log = mt.log
        mt.log = lambda msg: None
        self._tw = mt.tw
        mt.tw = None
        self._sleep = mt.time.sleep
        mt.time.sleep = lambda s: None

    def tearDown(self):
        mt.log = self._log
        mt.tw = self._tw
        mt.time.sleep = self._sleep

    def test_happy_path(self):
        bot = FakeBot()
        rc = mt.Trip(bot, target=500, max_minutes=10).run()
        self.assertEqual(bot.name, "紫霄殿")
        self.assertEqual(rc, mt.EXIT_OK)
        self.assertGreaterEqual(bot.moral, 500)
        self.assertIn("xue guxu for taiji-shengong 1", bot.sent)
        self.assertIn("sk -learn guxu", bot.sent)

    def test_unexpected_arrival_returns(self):
        bot = FakeBot(linan_arrival="陌生客栈")
        rc = mt.Trip(bot, target=500, max_minutes=10).run()
        self.assertEqual(bot.name, "紫霄殿")
        self.assertEqual(rc, mt.EXIT_OK)
        self.assertNotIn("pingdiao", bot.sent)

    def test_route_mismatch_walks_back(self):
        bot = FakeBot(break_at=6)
        rc = mt.Trip(bot, target=500, max_minutes=10).run()
        self.assertEqual(bot.name, "紫霄殿")
        self.assertEqual(rc, mt.EXIT_OK)
        self.assertNotIn("pingdiao", bot.sent)

    def test_shibapan_busy_retries(self):
        bot = FakeBot(busy_once_at="上十八盘")
        rc = mt.Trip(bot, target=200, max_minutes=10).run()
        self.assertEqual(rc, mt.EXIT_OK)
        self.assertEqual(bot.name, "紫霄殿")
        self.assertTrue(bot._busy_fired)

    def test_no_gain_stops(self):
        bot = FakeBot(moral_gain=0)
        rc = mt.Trip(bot, target=500, max_minutes=10).run()
        self.assertEqual(rc, mt.EXIT_OK)
        self.assertEqual(bot.name, "紫霄殿")
        self.assertLessEqual(bot.sent.count("pingdiao"), 12)


if __name__ == "__main__":
    unittest.main()
