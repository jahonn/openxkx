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
        "nwd": "northwestdown", "seu": "southeastup", "sw": "southwest", "ne": "northeast", "enter": "enter", "out": "out",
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
    "南天门": {"se": "后门", "sed": "山路(西北)", "nwd": "飞升岩"},
    "飞升岩": {"seu": "南天门"},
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
    "石阶": {"swu": "山路(展旗峰)", "wu": "龙虎殿", "n": "上十八盘(顶)"},
    "龙虎殿": {"nu": "十方堂", "up": "太极真意阁", "ed": "石阶"},
    # 桃园木门 route, walked live 2026-12-24 04:17-04:20, back 04:20-04:22.
    "上十八盘(顶)": {"s": "石阶", "sed": "上十八盘(c)", "enter": "岩洞"},
    "岩洞": {"out": "上十八盘(顶)"},
    "上十八盘(c)": {"nwu": "上十八盘(顶)", "n": "上十八盘(b)"},
    "上十八盘(b)": {"s": "上十八盘(c)", "sed": "上十八盘(a)"},
    "上十八盘(a)": {"e": "剑河桥", "nwu": "上十八盘(b)"},
    "剑河桥": {"w": "上十八盘(a)", "nw": "石阶(龙泉观)"},
    "石阶(龙泉观)": {"se": "剑河桥", "nd": "石阶(折南)", "w": "龙泉观"},
    "龙泉观": {"e": "石阶(龙泉观)"},
    "石阶(折南)": {"su": "石阶(龙泉观)", "e": "石阶(磨针井西)"},
    "石阶(磨针井西)": {"w": "石阶(折南)", "se": "太子坡"},
    "太子坡": {"nw": "石阶(磨针井西)", "ned": "磨针井", "su": "狮子峰"},
    "狮子峰": {"nd": "太子坡", "sw": "石阶(狮子峰西南)"},
    # 复真观 route, walked live 2026-12-24 04:46:45-04:47:11 and back 04:47:20.
    "石阶(狮子峰西南)": {"ne": "狮子峰", "su": "九曲黄河墙"},
    "九曲黄河墙": {"nd": "石阶(狮子峰西南)", "ne": "复真观"},
    "复真观": {"sw": "九曲黄河墙", "up": "复真观二层"},
    "复真观二层": {"down": "复真观"},
    "磨针井": {"swu": "太子坡", "ne": "石阶(回龙观下)"},
    "石阶(回龙观下)": {"sw": "磨针井", "ned": "回龙观"},
    "回龙观": {"swu": "石阶(回龙观下)", "seu": "山路(谷口)", "nw": "好汉坡"},
    "好汉坡": {"se": "回龙观"},
    "山路(谷口)": {"nwd": "回龙观", "seu": "谷口"},
    "谷口": {"nwd": "山路(谷口)", "ed": "石阶(谷口东)", "s": "八仙观"},
    "八仙观": {"n": "谷口"},
    "石阶(谷口东)": {"wu": "谷口", "se": "石阶(桃园2)"},
    "石阶(桃园2)": {"nw": "石阶(谷口东)", "ne": "石阶(桃园3)"},
    "石阶(桃园3)": {"sw": "石阶(桃园2)", "ed": "崎岖山路(1)"},
    "崎岖山路(1)": {"wu": "石阶(桃园3)", "sd": "崎岖山路(2)"},
    "崎岖山路(2)": {"nu": "崎岖山路(1)", "ed": "崎岖山路(3)"},
    "崎岖山路(3)": {"wu": "崎岖山路(2)", "sd": "崎岖山路(4)"},
    "崎岖山路(4)": {"nu": "崎岖山路(3)", "ed": "桃园小路(岔)"},
    "桃园小路(岔)": {"wu": "崎岖山路(4)", "se": "桃园小路(中)", "n": "桃园小路(北)", "s": "桃园小路(南)"},
    "桃园小路(北)": {"s": "桃园小路(岔)"},
    "桃园小路(南)": {"n": "桃园小路(岔)"},
    "桃园小路(中)": {"nw": "桃园小路(岔)", "e": "桃园小路(门)"},
    "桃园小路(门)": {"w": "桃园小路(中)", "s": "桃园木门", "n": "桃园篱笆", "e": "桃园小路(东)"},
    "桃园篱笆": {"s": "桃园小路(门)"},
    "桃园小路(东)": {"w": "桃园小路(门)"},
    "桃园木门": {"n": "桃园小路(门)"},
    # 琼台 / 大阳坡 route, walked live 2026-12-24 14:02:34-14:04:21 and back 14:04:32-14:05:33.
    "山路(谷口)": {"nwd": "回龙观", "seu": "谷口"},
    "谷口": {"nwd": "山路(谷口)", "ed": "石阶(谷口东)", "s": "八仙观"},
    "八仙观": {"n": "谷口", "s": "山路(八仙观)"},
    "山路(八仙观)": {"n": "八仙观", "swu": "大阳坡"},
    "大阳坡": {"ned": "山路(八仙观)", "sw": "山路(琼台)"},
    "山路(琼台)": {"ne": "大阳坡", "su": "琼台"},
    "琼台": {"nd": "山路(琼台)", "sw": "山间平台"},
    "山间平台": {"ne": "琼台"},
}
DISPLAY = {"食物客房": "客房", "睡觉客房": "客房",
           "山路(西北)": "山路", "山路(展旗峰)": "山路", "山路(七星树)": "山路", "山路(谷口)": "山路",
           "山路(八仙观)": "山路", "山路(琼台)": "山路"}
for _k in GRAPH:
    for _base in ("上十八盘", "石阶", "崎岖山路", "桃园小路"):
        if _k.startswith(_base + "("):
            DISPLAY[_k] = _base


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
        for room in ("后殿", "竹林小院", "二天门", "三天门", "太和宫", "金殿", "隐仙岩"):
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
            if place in ("龙虎殿", "小校场", "桃园木门"):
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

    def test_yinfu_jing_is_recognized_by_held_books(self):
        inv = ("┌──┐\n│你共携带十五件器物│\n├─[其  它]─┤\n"
               "│阴符经(Yinfu jing)       青色道袍(Pao)            麻鞋(Ma xie)│\n"
               "└────北大侠客行────┘\n")
        q = make_q("复真观二层")
        q.inventory = lambda: inv
        held = q.held_books()
        self.assertEqual(held, [("阴符经", "yinfu jing")])
        self.assertTrue(any(name == "阴符经" for name, _ in held))


class TaoyuanMumenTests(unittest.TestCase):
    def test_taoyuan_mumen_is_safe_and_needs_xiashan(self):
        self.assertIn("桃园木门", wdq.Q.SAFE_CHANT_PLACES)
        self.assertNotIn("桃园木门", wdq.Q.UNREACHABLE_CHANT_PLACES)
        self.assertIn("桃园木门", wdq.Q.XIASHAN_CHANT_PLACES)

    def test_route_matches_live_walk(self):
        steps = wdq.Q.SAFE_CHANT_PLACES["桃园木门"]
        self.assertEqual(" ".join(d for d, _ in steps),
                         "sd ed n sed n sed e nw nd e se ned ne ned seu seu ed se ne ed sd ed sd ed se e s")

    def test_go_and_return(self):
        q = make_q("紫霄殿")
        asked = []
        orig = q.permit_xiashan

        def permit():
            asked.append(True)
            return orig()
        q.permit_xiashan = permit
        self.assertTrue(q.go_chant_place("桃园木门"))
        self.assertEqual(q.bot.pos, "桃园木门")
        self.assertTrue(asked, "桃园木门 route must ask the 下山 permit")
        self.assertTrue(q.to_shifang())
        self.assertEqual(q.bot.pos, "十方堂")

    def test_return_from_every_room_on_route(self):
        pos = "十方堂"
        rooms = []
        for d, _ in wdq.Q.SAFE_CHANT_PLACES["桃园木门"]:
            pos = GRAPH[pos][d]
            rooms.append(pos)
        for start in rooms + ["桃园小路(北)", "桃园小路(南)", "桃园篱笆"]:
            q = make_q(start)
            self.assertTrue(q.to_shifang(), start)
            self.assertEqual(q.bot.pos, "十方堂", start)

    def test_taoyuan_liba_is_safe_and_round_trip(self):
        self.assertIn("桃园篱笆", wdq.Q.SAFE_CHANT_PLACES)
        self.assertNotIn("桃园篱笆", wdq.Q.UNREACHABLE_CHANT_PLACES)
        self.assertIn("桃园篱笆", wdq.Q.XIASHAN_CHANT_PLACES)
        steps = wdq.Q.SAFE_CHANT_PLACES["桃园篱笆"]
        self.assertEqual(" ".join(d for d, _ in steps),
                         "sd ed n sed n sed e nw nd e se ned ne ned seu seu ed se ne ed sd ed sd ed se e n")
        q = make_q("紫霄殿")
        asked = []
        orig = q.permit_xiashan

        def permit():
            asked.append(True)
            return orig()
        q.permit_xiashan = permit
        self.assertTrue(q.go_chant_place("桃园篱笆"))
        self.assertEqual(q.bot.pos, "桃园篱笆")
        self.assertTrue(asked, "桃园篱笆 route must ask the 下山 permit")
        self.assertTrue(q.to_shifang())
        self.assertEqual(q.bot.pos, "十方堂")


class FuzhenguanTests(unittest.TestCase):
    def test_fuzhenguan_is_safe_and_needs_xiashan(self):
        self.assertIn("复真观", wdq.Q.SAFE_CHANT_PLACES)
        self.assertNotIn("复真观", wdq.Q.UNREACHABLE_CHANT_PLACES)
        self.assertIn("复真观", wdq.Q.XIASHAN_CHANT_PLACES)

    def test_route_matches_live_walk(self):
        steps = wdq.Q.SAFE_CHANT_PLACES["复真观"]
        self.assertEqual(" ".join(d for d, _ in steps),
                         "sd ed n sed n sed e nw nd e se su sw su ne")

    def test_go_and_return_from_library(self):
        # After borrowing the character stands in 复真观二层: shortcut down to 复真观.
        q = make_q("复真观二层")
        asked = []
        orig = q.permit_xiashan

        def permit():
            asked.append(True)
            return orig()
        q.permit_xiashan = permit
        self.assertTrue(q.go_chant_place("复真观"))
        self.assertEqual(q.bot.pos, "复真观")
        self.assertFalse(asked, "from 复真观二层 should step down directly without hiking back")
        self.assertTrue(q.to_shifang())
        self.assertEqual(q.bot.pos, "十方堂")

    def test_go_and_return_from_zixiao(self):
        # Starting from temple (e.g. loose book already carried), must ask 下山 permit.
        q = make_q("紫霄殿")
        asked = []
        orig = q.permit_xiashan

        def permit():
            asked.append(True)
            return orig()
        q.permit_xiashan = permit
        self.assertTrue(q.go_chant_place("复真观"))
        self.assertEqual(q.bot.pos, "复真观")
        self.assertTrue(asked, "复真观 route from temple must ask the 下山 permit")
        self.assertTrue(q.to_shifang())
        self.assertEqual(q.bot.pos, "十方堂")

    def test_return_from_every_room_on_route(self):
        pos = "十方堂"
        rooms = []
        for d, _ in wdq.Q.SAFE_CHANT_PLACES["复真观"]:
            pos = GRAPH[pos][d]
            rooms.append(pos)
        for start in rooms + ["复真观二层"]:
            q = make_q(start)
            self.assertTrue(q.to_shifang(), start)
            self.assertEqual(q.bot.pos, "十方堂", start)


class QiongtaiTests(unittest.TestCase):
    PLACES = ("琼台", "大阳坡")

    def test_places_are_safe_and_need_xiashan(self):
        for place in self.PLACES:
            self.assertIn(place, wdq.Q.SAFE_CHANT_PLACES)
            self.assertNotIn(place, wdq.Q.UNREACHABLE_CHANT_PLACES)
            self.assertIn(place, wdq.Q.XIASHAN_CHANT_PLACES)

    def test_route_matches_live_walk(self):
        self.assertEqual(" ".join(d for d, _ in wdq.Q.SAFE_CHANT_PLACES["琼台"]),
                         "sd ed n sed n sed e nw nd e se ned ne ned seu seu s s swu sw su")
        self.assertEqual(wdq.Q.SAFE_CHANT_PLACES["大阳坡"], wdq.Q.SAFE_CHANT_PLACES["琼台"][:-2])

    def test_go_and_return(self):
        for place in self.PLACES:
            for start in ("十方堂", "紫霄殿", "复真观二层"):
                q = make_q(start)
                asked = []
                orig = q.permit_xiashan

                def permit():
                    asked.append(True)
                    return orig()
                q.permit_xiashan = permit
                self.assertTrue(q.go_chant_place(place), (place, start))
                self.assertEqual(q.bot.pos, place)
                self.assertTrue(asked, f"{place} route must ask the 下山 permit")
                self.assertTrue(q.to_shifang(), place)
                self.assertEqual(q.bot.pos, "十方堂", place)

    def test_return_from_every_room_on_route(self):
        pos = "十方堂"
        rooms = []
        for d, _ in wdq.Q.SAFE_CHANT_PLACES["琼台"]:
            pos = GRAPH[pos][d]
            rooms.append(pos)
        for start in rooms:
            q = make_q(start)
            self.assertTrue(q.to_shifang(), start)
            self.assertEqual(q.bot.pos, "十方堂", start)

    def test_map_connects_places(self):
        from common import gps
        wm = gps.WorldMap()
        wm.load_json(os.path.join(ROOT, "common", "maps", "wudang.json"))
        for place, rid in (("琼台", "wd.qiongtai"), ("大阳坡", "wd.dayangpo")):
            for start in ("wd.shifangtang", "wd.fuzhenguan2"):
                path = wm.find_path(start, rid)
                self.assertIsNotNone(path, (start, place))
            self.assertEqual([c for c, _, _ in wm.find_path("wd.shifangtang", rid)],
                             [d for d, _ in wdq.Q.SAFE_CHANT_PLACES[place]])
            self.assertIsNotNone(wm.find_path(rid, "wd.shifangtang"), place)


class HuayangyanTests(unittest.TestCase):
    def test_huayangyan_documented_unsafe(self):
        self.assertIn("华阳岩", wdq.Q.UNREACHABLE_CHANT_PLACES)
        self.assertNotIn("华阳岩", wdq.Q.SAFE_CHANT_PLACES)
        self.assertIn("土匪", wdq.Q.UNREACHABLE_CHANT_PLACES["华阳岩"])




class HostileNpcDetectionTests(unittest.TestCase):
    CHASHI_LOOK = (
        "茶室 - \n"
        "    满屋的果香和茶香，沁人心脾。山西面的茶农们因感激武当弟子保护他们免受土匪的\n"
        "骚乱和官府的苛捐杂税，每年开春采茶季节，总要送来上好的茶叶。\n\n"
        "    这里唯一的出口有 north。\n\n"
        "    二碟水蜜桃(Tao)\n"
        "    香茶(Tea)\n"
        "    武当派第五代弟子「伺茶道童」小翠(Xiao cui)\n"
    )

    def test_chashi_room_prose_not_flagged_hostile(self):
        self.assertFalse(wdq.has_hostile_npc(self.CHASHI_LOOK))

    def test_chat_line_mentioning_bandit_not_flagged_hostile(self):
        text = self.CHASHI_LOOK + "【闲聊】路人甲(Luren): 山下土匪好多\n"
        self.assertFalse(wdq.has_hostile_npc(text))

    def test_real_hostile_npc_in_occupants_is_flagged(self):
        text = (
            "华阳岩 - \n"
            "    山崖险峻。\n"
            "    这里明显的出口有 southdown 和 northwest。\n\n"
            "    凶悍的土匪(Tu fei)\n"
        )
        self.assertTrue(wdq.has_hostile_npc(text))


if __name__ == "__main__":
    unittest.main()
