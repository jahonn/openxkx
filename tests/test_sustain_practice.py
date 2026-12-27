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
        self.assertTrue(sp.practice_tired("你的精血不足，无法练习「太极拳」。"))

    def test_offline(self):
        self.assertTrue(sp.is_offline("connection closed by server"))
        self.assertFalse(sp.is_offline(HP))

    def test_no_quest_commands(self):
        src = open(sp.__file__, encoding="utf-8").read()
        for bad in ("ask chongxu", "wdq", "quest"):
            self.assertNotIn('"' + bad, src)


if __name__ == "__main__":
    unittest.main()
