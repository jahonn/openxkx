import unittest

from common import continuous_train as ct


class SimplifiedRoomDescriptionTests(unittest.TestCase):
    def test_identifies_yangzhou_rooms_without_minimap(self):
        cases = {
            "north1": "北大街 - \n东边是一家生意兴隆的客栈，来自各地的人们进进出出，据说\n也是情人们的幽会地点。东南边新开了一个比武场。西边是\n一家钱庄。",
            "north2": "北大街 - \n东边挂着「太白遗风」的招帘。西边是一座古朴的庙宇，香火缭绕，那就是天下学武之人所共同敬仰的武庙了。",
            "south1": "南大街 - \n南大街乃是城里的繁华地段。东边墙上写着一个大大的「当」字。西边是最大的一家赌场。",
            "south2": "南大街 - \n南边通往南城门，西边是一家顾客众多的茶馆。东边是天下闻名的丽春院。",
            "inn": "客店 - ★\n这是一家价钱低廉的客栈，生意非常兴隆。客店的主人从不露面。",
        }
        for expected, text in cases.items():
            with self.subTest(expected=expected):
                self.assertEqual(ct.identify(text), expected)

    def test_does_not_identify_other_cities_or_bare_streets(self):
        self.assertIsNone(ct.identify("北大街 - \n你走在一条繁忙的街道上，那里有一个热闹的亭子。在东面是一个客店。"))
        self.assertIsNone(ct.identify("北大街 - \n这里是成都的北大街，西边一家茶馆总是人声鼎沸。"))
        self.assertIsNone(ct.identify("南大街 - \n这里是灵州南大街。"))
        self.assertIsNone(ct.identify("北大街 - "))
        self.assertIsNone(ct.identify("客店 - \n这是一家价钱适中的客栈，生意非常兴隆。"))
