"""Offline tests for 诵经 chanting places: routes out and back, and book names.

Never touches the game connection: Q is built without __init__ and driven by
a simulated Wudang temple graph.
"""
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import menpai.wudang.wdq as wdq  # noqa: E402

OPP = {"n": "s", "s": "n", "e": "w", "w": "e", "up": "down", "down": "up",
       "nu": "sd", "sd": "nu"}
LONG = {"n": "north", "s": "south", "e": "east", "w": "west", "up": "up", "down": "down",
        "nu": "northup", "sd": "southdown", "wu": "westup", "ed": "eastdown",
        "nw": "northwest", "se": "southeast", "sed": "southeastdown", "nwu": "northwestup",
        "swu": "southwestup", "swd": "southwestdown", "ned": "northeastdown",
        "su": "southup", "nd": "northdown", "neu": "northeastup"}

# Temple graph verified in game on 2026-12-23 (room -> {direction: room}).
GRAPH = {
    "十方堂": {"n": "紫霄殿", "sd": "龙虎殿"},
    "龙虎殿": {"nu": "十方堂", "up": "太极真意阁"},
    "太极真意阁": {"down": "龙虎殿"},
    "紫霄殿": {"s": "十方堂", "n": "后堂", "w": "左配殿", "e": "右配殿"},
    "左配殿": {"e": "紫霄殿", "w": "食物客房"},
    "右配殿": {"w": "紫霄殿", "e": "睡觉客房"},
    "食物客房": {"e": "左配殿"},
    "睡觉客房": {"w": "右配殿"},
    "后堂": {"s": "紫霄殿", "n": "前院", "w": "小道", "e": "膳房"},
    "膳房": {"w": "后堂", "e": "香积厨"},
    "香积厨": {"w": "膳房"},
    "小道": {"e": "后堂", "w": "静修阁"},
    "静修阁": {"e": "小道", "up": "静修阁二楼"},
    "静修阁二楼": {"down": "静修阁"},
    "前院": {"s": "后堂", "n": "后院", "w": "西侧门", "e": "龟泉"},
    "龟泉": {"w": "前院"},
    "西侧门": {"e": "前院", "w": "林前"},
    "林前": {"e": "西侧门", "n": "松林"},
    "松林": {"s": "林前"},
    "后院": {"s": "前院", "n": "后门", "w": "西廊", "e": "东厢走廊"},
    "后门": {"s": "后院"},
    "西廊": {"e": "后院", "w": "北侧门"},
    "北侧门": {"e": "西廊"},
    "东厢走廊": {"w": "后院", "n": "武器室", "s": "茶室", "e": "俞岱岩住处"},
    "武器室": {"s": "东厢走廊"},
    "茶室": {"n": "东厢走廊"},
    "俞岱岩住处": {"w": "东厢走廊", "s": "丹房"},
    "丹房": {"n": "俞岱岩住处"},
    # Route outside 后门 to 展旗峰 / 一天门 / 天柱峰下, walked 2026-12-23.
    "后门": {"s": "后院", "nw": "南天门"},
    "南天门": {"se": "后门", "sed": "山路(西北)"},
    "山路(西北)": {"nwu": "南天门", "se": "山路(展旗峰)"},
    "山路(展旗峰)": {"nw": "山路(西北)", "wu": "展旗峰", "swu": "乌鸦岭", "ned": "石阶"},
    "展旗峰": {"ed": "山路(展旗峰)"},
    "乌鸦岭": {"ned": "山路(展旗峰)", "swd": "七星树"},
    "七星树": {"neu": "乌鸦岭", "s": "山路(七星树)"},
    "山路(七星树)": {"n": "七星树", "su": "朝天宫"},
    "朝天宫": {"nd": "山路(七星树)", "w": "一天门"},
    "一天门": {"e": "朝天宫", "s": "会仙桥"},
    "会仙桥": {"n": "一天门", "su": "天柱峰下"},
    "天柱峰下": {"nd": "会仙桥"},
    "石阶": {"swu": "山路(展旗峰)", "wu": "龙虎殿"},
    "龙虎殿": {"nu": "十方堂", "up": "太极真意阁"},
}
DISPLAY = {"食物客房": "客房", "睡觉客房": "客房",
           "山路(西北)": "山路", "山路(展旗峰)": "山路", "山路(七星树)": "山路"}


class World:
    def __init__(self, start):
        self.pos = start
        self.sent = []

    def send(self, cmd, wait=3.0, **kw):
        self.sent.append(cmd)
        nxt = GRAPH[self.pos].get(cmd)
        if nxt:
            self.pos = nxt
        return self.look_text()

    def look_text(self):
        name = DISPLAY.get(self.pos, self.pos)
        desc = {"食物客房": "桌上摆着一桌素宴", "睡觉客房": "一张大通铺"}.get(self.pos, "描述")
        exits = "、".join(LONG[d] for d in GRAPH[self.pos])
        return f"{name} - \n    {desc}。\n    这里明显的出口有 {exits}。\n> "

    def pull(self):
        return ""

    def ensure_online(self):
        return True


def make_q(start):
    q = wdq.Q.__new__(wdq.Q)
    q.bot = World(start)
    q.room = None
    q.fullme_block = False
    q.stats = {}
    return q


def key_of(q):
    """Current simulated room, mapping 客房 back to its variant via where()."""
    w = q.where()
    return w


NEW_ROOMS = ["客房", "香积厨", "静修阁", "静修阁二楼", "林前", "北侧门"]
OUTSIDE_ROOMS = ["展旗峰", "一天门", "天柱峰下"]


class ChantPlaceTests(unittest.TestCase):
    def test_new_rooms_are_safe(self):
        for room in NEW_ROOMS:
            self.assertIn(room, wdq.Q.SAFE_CHANT_PLACES)

    def test_outside_rooms_are_safe(self):
        for room in OUTSIDE_ROOMS:
            self.assertIn(room, wdq.Q.SAFE_CHANT_PLACES)
            self.assertNotIn(room, wdq.Q.UNREACHABLE_CHANT_PLACES)

    def test_unreachable_places_documented_and_not_safe(self):
        for room in ("后殿", "竹林小院", "三天门", "金殿", "隐仙岩", "大阳坡"):
            self.assertIn(room, wdq.Q.UNREACHABLE_CHANT_PLACES)
            self.assertNotIn(room, wdq.Q.SAFE_CHANT_PLACES)

    def test_route_steps_match_graph(self):
        for place, steps in wdq.Q.SAFE_CHANT_PLACES.items():
            if place == "龙虎殿" or place == "小校场":
                continue
            pos = "十方堂"
            for d, exp in steps:
                self.assertIn(d, GRAPH[pos], f"{place}: no exit {d} from {pos}")
                pos = GRAPH[pos][d]
                self.assertIn(exp, DISPLAY.get(pos, pos), f"{place}: {d} -> {pos}, expected {exp}")
            self.assertEqual(DISPLAY.get(pos, pos), place)

    def test_to_shifang_from_every_safe_place(self):
        for place in wdq.Q.SAFE_CHANT_PLACES:
            if place in ("龙虎殿", "小校场"):
                continue
            start = "食物客房" if place == "客房" else place
            q = make_q(start)
            self.assertTrue(q.to_shifang(), f"cannot return from {place}")
            self.assertEqual(q.bot.pos, "十方堂", place)
        q = make_q("睡觉客房")
        self.assertTrue(q.to_shifang())
        self.assertEqual(q.bot.pos, "十方堂")

    def test_to_shifang_from_rescue_room(self):
        q = make_q("太极真意阁")
        self.assertTrue(q.to_shifang())
        self.assertEqual(q.bot.pos, "十方堂")

    def test_go_chant_place_round_trip(self):
        for place in NEW_ROOMS:
            q = make_q("十方堂")
            self.assertTrue(q.go_chant_place(place), place)
            self.assertTrue(q.to_shifang(), place)
            self.assertEqual(q.bot.pos, "十方堂")

    def test_outside_round_trip_and_map(self):
        import sys as _s
        from common import gps
        wm = gps.WorldMap()
        wm.load_json(os.path.join(ROOT, "common", "maps", "wudang.json"))
        ids = {"展旗峰": "wd.zhanqifeng", "一天门": "wd.yitianmen", "天柱峰下": "wd.tianzhufengxia"}
        for place in OUTSIDE_ROOMS:
            q = make_q("十方堂")
            self.assertTrue(q.go_chant_place(place), place)
            self.assertEqual(DISPLAY.get(q.bot.pos, q.bot.pos), place)
            self.assertTrue(q.to_shifang(), place)
            self.assertEqual(q.bot.pos, "十方堂")
            # map: library and 十方堂 can reach the place and it links back
            for start in ("wd.shifangtang", "wd.fuzhenguan2"):
                self.assertIsNotNone(wm.find_path(start, ids[place]), (start, place))
            self.assertIsNotNone(wm.find_path(ids[place], "wd.shifangtang"), place)


INV = ("┌──┐\n│你共携带七件器物│\n├─[其  它]─┤\n"
       "│\x1b[2;37;0m庄子·内篇「上卷」(Zhuang zi)      路引(Lu yin)│\n"
       "└────北大侠客行────┘\n")


class HeldBookAnsiTests(unittest.TestCase):
    def test_coloured_book_name_matches_requested_book(self):
        q = make_q("复真观二层")
        q.inventory = lambda: INV
        held = q.held_books()
        self.assertEqual(held, [("庄子·内篇「上卷」", "zhuang zi")])
        self.assertTrue(any(name == "庄子·内篇「上卷」" for name, _ in held))


if __name__ == "__main__":
    unittest.main()
