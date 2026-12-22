"""Tests for common.gps (offline; never touches the game connection)."""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from common import gps
from common.gps import WorldMap, Navigator, Room, Edge, parse_look

MAP = os.path.join(ROOT, "common", "maps", "wudang.json")


def look_text(world, rid):
    r = world.rooms[rid]
    exits = "、".join(r.exits)
    desc = "。".join(r.desc_keywords) + "。"
    return "\n".join(["    " + r.name, "%s - " % r.name, "    " + desc,
                      "    这里明显的出口有 %s。" % exits, "> "])


class MockBot:
    """Tiny simulated world driven by a WorldMap.

    script: optional list of events injected before moves are processed:
      "busy"  -> reply 你现在正忙着呢。 and stay
      ("drift", room_id) -> teleport to room_id instead of moving
      ("block",) -> reply 这个方向没有出路。 and stay
    """

    def __init__(self, world, start, script=None):
        self.world = world
        self.pos = start
        self.script = list(script or [])
        self.sent = []

    def send(self, cmd, wait=3.0, **kw):
        self.sent.append(cmd)
        if cmd == "look":
            return look_text(self.world, self.pos)
        if self.script:
            ev = self.script.pop(0)
            if ev == "busy":
                return "你现在正忙着呢。\n"
            if isinstance(ev, tuple) and ev[0] == "drift":
                self.pos = ev[1]
                return look_text(self.world, self.pos)
            if isinstance(ev, tuple) and ev[0] == "block":
                return "这个方向没有出路。\n"
        for e in self.world.rooms[self.pos].links:
            if e.cmd == cmd:
                self.pos = e.to
                return look_text(self.world, self.pos)
        return "这个方向没有出路。\n"


class MapLoadingTests(unittest.TestCase):
    def setUp(self):
        self.wm = WorldMap.load(MAP)

    def test_load_and_integrity(self):
        self.assertGreaterEqual(len(self.wm.rooms), 60)
        self.assertGreaterEqual(self.wm.edge_count(), 120)
        self.assertEqual(self.wm.check(), [])

    def test_default_load_reads_maps_dir(self):
        wm = WorldMap.load()
        self.assertIn("wd.shifangtang", wm.rooms)

    def test_dataclasses(self):
        r = self.wm.rooms["wd.danfang"]
        self.assertIsInstance(r, Room)
        self.assertEqual(r.name, "丹房")
        self.assertEqual(r.area, "武当")
        self.assertTrue(all(isinstance(e, Edge) for e in r.links))
        self.assertEqual(r.links[0].to, "wd.yudaiyan")

    def test_broken_edge_detected(self):
        self.wm.add_edge("wd.danfang", Edge(to="wd.nowhere", cmd="s"))
        self.assertTrue(any("wd.nowhere" in p for p in self.wm.check()))

    def test_save_and_reload(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "copy.json")
            self.wm.save_json(p)
            again = WorldMap.load(p)
        self.assertEqual(set(again.rooms), set(self.wm.rooms))
        self.assertEqual(again.edge_count(), self.wm.edge_count())

    def test_merge_external_graph(self):
        wm = WorldMap()
        added = wm.merge({"rooms": {"x.a": {"name": "甲", "exits": ["north"]},
                                    "x.b": {"name": "乙", "exits": ["south"]}},
                          "edges": [{"from": "x.a", "to": "x.b", "cmd": "n"},
                                    {"from": "x.b", "to": "x.a", "cmd": "s"}]})
        self.assertEqual(added, (2, 2))
        self.assertEqual(wm.find_path("x.a", "乙"), [("n", "x.b", "乙")])
        # merging the Wudang map with a prefix keeps ids separate
        wm.merge(self.wm, id_prefix="")
        self.assertIn("wd.shifangtang", wm.rooms)
        self.assertEqual(wm.check(), [])


class LocateTests(unittest.TestCase):
    def setUp(self):
        self.wm = WorldMap.load(MAP)

    def test_parse_look(self):
        name, exits, desc = parse_look(look_text(self.wm, "wd.shifangtang"))
        self.assertEqual(name, "十方堂")
        self.assertIn("sd", exits)
        self.assertIn("紫霄宫的朝拜殿", desc)

    def test_unique_room(self):
        self.assertEqual(self.wm.locate("十方堂"), ["wd.shifangtang"])
        self.assertEqual(self.wm.locate("丹房", "north"), ["wd.danfang"])

    def test_duplicate_shijie_by_exits(self):
        self.assertEqual(self.wm.locate("石阶", "north southwestup westup"), ["wd.shijie_shangshiba"])
        self.assertEqual(self.wm.locate("石阶", "southeast west"), ["wd.shijie_mozhen"])
        self.assertEqual(self.wm.locate("石阶", ["east", "southup"]), ["wd.shijie_zhenan"])
        both = self.wm.locate("石阶", "northeast southup")
        self.assertEqual(set(both), {"wd.shijie_shizi", "wd.shijie_yuanhe"})

    def test_duplicate_shijie_by_description(self):
        self.assertEqual(self.wm.locate("石阶", "northeast southup",
                                        desc="元和观西南的石阶较之前更陡，两侧松杉夹道。")[0],
                         "wd.shijie_yuanhe")
        self.assertEqual(self.wm.locate("石阶", "northeast southup",
                                        desc="狮子峰西南一条石阶沿山脊而下。")[0],
                         "wd.shijie_shizi")

    def test_duplicate_shijie_by_previous_room(self):
        self.assertEqual(self.wm.locate("石阶", "northeast southup",
                                        prev_room_id="wd.yuanheguan")[0], "wd.shijie_yuanhe")
        self.assertEqual(self.wm.locate("石阶", "northeast southup",
                                        prev_room_id="wd.shizifeng")[0], "wd.shijie_shizi")
        self.assertEqual(self.wm.locate("石阶", "northeast southup", prev_room_id="wd.jiuquhuangheqiang",
                                        last_cmd="nd")[0], "wd.shijie_shizi")

    def test_duplicate_kefang_and_xiaochang(self):
        self.assertEqual(self.wm.locate("客房", "west"), ["wd.kefang_sleep"])
        self.assertEqual(self.wm.locate("客房", "east"), ["wd.kefang_food"])
        self.assertEqual(self.wm.locate("睡觉客房"), ["wd.kefang_sleep"])
        self.assertEqual(self.wm.locate("小校场", "north south west"), ["wd.xiaochang_e"])
        self.assertEqual(self.wm.locate("小校场", "east north south"), ["wd.xiaochang_w"])
        self.assertEqual(len(self.wm.locate("小校场")), 4)

    def test_unknown_room(self):
        self.assertEqual(self.wm.locate("不存在的房间"), [])


class PathTests(unittest.TestCase):
    def setUp(self):
        self.wm = WorldMap.load(MAP)

    def cmds(self, a, b, **kw):
        path = self.wm.find_path(a, b, **kw)
        self.assertIsNotNone(path, "%s -> %s" % (a, b))
        return [s[0] for s in path]

    def test_key_routes(self):
        self.assertEqual(self.cmds("wd.kefang_sleep", "十方堂"), ["w", "w", "s"])
        self.assertEqual(self.cmds("wd.shifangtang", "丹房"), ["n", "n", "n", "n", "e", "e", "s"])
        lib = self.cmds("wd.danfang", "wd.fuzhenguan2")
        self.assertEqual(lib[-1], "up")
        self.assertEqual(self.wm.find_path("wd.danfang", "wd.fuzhenguan2")[-1][2], "复真观二层")
        back = self.cmds("wd.fuzhenguan2", "龟泉")
        self.assertEqual(back[-1], "e")
        self.assertEqual(self.cmds("wd.guiquan", "小校场")[-1] in ("e", "w"), True)

    def test_path_is_consistent(self):
        path = self.wm.find_path("wd.kefang_food", "wd.tianzhufengxia")
        cur = "wd.kefang_food"
        for cmd, rid, name in path:
            nxt = [e.to for e in self.wm.rooms[cur].links if e.cmd == cmd]
            self.assertEqual(nxt, [rid])
            self.assertEqual(self.wm.rooms[rid].name, name)
            cur = rid
        self.assertEqual(cur, "wd.tianzhufengxia")

    def test_same_room_and_unreachable(self):
        self.assertEqual(self.wm.find_path("wd.danfang", "丹房"), [])
        self.assertIsNone(self.wm.find_path("wd.shifangtang", "wd.yuzhengong"))

    def test_avoid_special(self):
        p = self.wm.find_path("wd.shangshiba_enter", "wd.yandong")
        self.assertEqual(p, [("enter", "wd.yandong", "岩洞")])
        self.assertIsNone(self.wm.find_path("wd.shangshiba_enter", "wd.yandong", avoid_special=True))

    def test_cost_is_respected(self):
        wm = WorldMap()
        wm.merge({"rooms": [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}, {"id": "c", "name": "C"}],
                  "edges": [{"from": "a", "to": "c", "cmd": "n", "cost": 5},
                            {"from": "a", "to": "b", "cmd": "e"},
                            {"from": "b", "to": "c", "cmd": "n"}]})
        self.assertEqual([s[0] for s in wm.find_path("a", "c")], ["e", "n"])


class NavigatorTests(unittest.TestCase):
    def setUp(self):
        self.wm = WorldMap.load(MAP)
        self._sleep = gps.time.sleep
        gps.time.sleep = lambda s: None

    def tearDown(self):
        gps.time.sleep = self._sleep

    def test_where(self):
        bot = MockBot(self.wm, "wd.danfang")
        nav = Navigator(bot, self.wm)
        self.assertEqual(nav.where(), ["wd.danfang"])
        self.assertEqual(nav.current_id, "wd.danfang")

    def test_normal_walk(self):
        bot = MockBot(self.wm, "wd.kefang_sleep")
        nav = Navigator(bot, self.wm)
        self.assertTrue(nav.go_to("丹房"))
        self.assertEqual(bot.pos, "wd.danfang")
        self.assertEqual(nav.current_id, "wd.danfang")
        moves = [c for c in bot.sent if c != "look"]
        self.assertEqual(moves, ["w", "w", "n", "n", "n", "e", "e", "s"])  # via 紫霄殿, not through 十方堂

    def test_busy_retry(self):
        bot = MockBot(self.wm, "wd.shifangtang", script=["busy", "busy"])
        nav = Navigator(bot, self.wm)
        self.assertTrue(nav.go_to("wd.guiquan"))
        self.assertEqual(bot.pos, "wd.guiquan")
        moves = [c for c in bot.sent if c != "look"]
        self.assertEqual(moves[:3], ["n", "n", "n"])  # first move retried twice

    def test_busy_gives_up_after_max_retries(self):
        bot = MockBot(self.wm, "wd.shifangtang", script=["busy"] * 10)
        nav = Navigator(bot, self.wm)
        self.assertFalse(nav.go_to("wd.guiquan", max_retries=3))

    def test_off_path_relocalisation(self):
        # After arriving in 紫霄殿, something moves us to 龙虎殿: re-plan from there.
        bot = MockBot(self.wm, "wd.shifangtang", script=[None, ("drift", "wd.longhudian")])
        nav = Navigator(bot, self.wm)
        self.assertTrue(nav.go_to("wd.houtang"))
        self.assertEqual(bot.pos, "wd.houtang")
        self.assertEqual(nav.current_id, "wd.houtang")

    def test_blocked_move(self):
        bot = MockBot(self.wm, "wd.shifangtang", script=[("block",)])
        nav = Navigator(bot, self.wm)
        self.assertTrue(nav.go_to("wd.zixiaodian"))
        self.assertEqual(bot.pos, "wd.zixiaodian")

    def test_already_there(self):
        bot = MockBot(self.wm, "wd.guiquan")
        nav = Navigator(bot, self.wm)
        self.assertTrue(nav.go_to("龟泉"))
        self.assertEqual([c for c in bot.sent if c != "look"], [])


class CliTests(unittest.TestCase):
    def test_cli_path(self):
        self.assertEqual(gps.main(["path", "wd.kefang_sleep", "十方堂"]), 0)
        self.assertEqual(gps.main(["check"]), 0)
        self.assertEqual(gps.main(["path", "wd.shifangtang", "wd.yuzhengong"]), 2)


if __name__ == "__main__":
    unittest.main()
