"""Unit tests for quests.newbie_village using 顾清和 2026-12-29 09:59–10:32 jq hints."""
import tempfile
import unittest

from quests import newbie_village as v

HINTS = [
    ("check_hp", "你来到这个陌生的地方，前途未卜，请先用hp命令检查自己的身体情况"),
    ("eat_drink", "使用look river或者l river命令，根据提示先让自己喝饱吃足。地上的野果也可以捡起来充饥。(get ye guo;eat ye guo)"),
    ("explore", "用east(或e)、west(或w)、south(或s)等方向命令来探索未明谷周围的三块地方，并回到未明谷"),
    ("leave_valley", "使用look path命令，根据提示离开未明谷"),
    ("find_village", "拿着刻有“柳秀山庄”的葫芦去柳秀山庄一问究竟"),
    ("knock", "拿着刻有“柳秀山庄”的葫芦去柳秀山庄一问究竟\n干的不错，你被奖励了二十点经验，五百点潜能！\n你怔怔地站在那里不知所措,不如去敲敲门(knock gate)，找里面的人问问"),
    ("ask_yahuan", "ask yahuan about 葫芦，向丫鬟询问有关“葫芦”的事情"),
    ("knock_again", "再次敲门(knock gate)，去见山庄庄主"),
    ("give_hulu", "give hulu to you kunyi，把葫芦交给游鲲翼"),
    ("ask_master", "向游鲲翼依次打听，here、name、葫芦、闯荡江湖"),
    ("follow", "使用follow a shu命令跟随丫鬟阿姝，然后她会带你熟悉一下山庄"),
    ("bath", "把脏衣服脱了，在浴室洗个澡"),
    ("dress", "洗完穿上衣服，向游鲲翼打听闯荡江湖"),
    ("fight", "尚武堂找武师比武，fight wushi"),
    ("sleep", "回到厢房睡一觉补充体力"),
    ("ask_after_sleep", "向游鲲翼打听闯荡江湖！"),
    ("bank", "使用localmaps命令查看票号的位置"),
    ("bank", "到票号把钱都给取出来"),
    ("medicine", "去药铺买药(buy yao)，吃药(eat yao)把身上的伤完全治好"),
    ("ask_after_sleep", "向游鲲翼打听闯荡江湖！！"),
    ("bai", "找武师拜师学艺，bai wushi"),
    ("errand_sword", "帮武师去铁匠铺买一把钢剑，去酒铺买一壶烧刀子酒，回来交给武师"),
    ("errand_food", "再去酒铺买个鸡腿，去杂货铺买个食盒，把鸡腿放到食盒里交给武师"),
    ("bai_after_errand", "bai wushi,查看武师技能，cha wushi"),
    ("learn", "学习武师身上所有基本功夫到5级，所有高级功夫到5级"),
    ("jifa", "激发内功为太乙神功、轻功为太乙轻功、掌法为太乙掌法、剑法为太乙剑法、招架为太乙剑法"),
    ("bei", "指定平时要用的空手技能-太乙掌法（bei taiyi-zhang）"),
    ("fight_again", "尚武堂找武师再次比武"),
    ("learn_bafang", "练习一级太乙剑法，学会用太乙剑法的一个绝招"),
    ("tiger", "去未明谷的树林除掉老虎"),
    ("ask_after_sleep", "向游鲲翼打听闯荡江湖！！！"),
    ("library", "去藏书阁读江湖掌故"),
    ("ask_after_sleep", "向游鲲翼打听闯荡江湖！！！！！"),
    ("farewell_xingzilin", "使用walk -c命令查看路径，并在路径起点按照说明去杏子林和游鲲翼道别"),
    ("qq_visit", "使用qq* visit命令向QQ群里的玩家们问个好"),
    ("leave_carriage", "到南面的车马行坐马车离开柳秀山庄"),
]

SKILLS = """┌───技能列表(共九项)────────────┬──────┬──────┐
│  基本轻功(dodge)                             │不堪一击    │    5.00/16   │
│  基本内功(force)                             │不堪一击    │    5.00/16   │
│  基本招架(parry)                             │不堪一击    │    4.52/16   │
│□太乙神剑(taiyi-jian)                        │不堪一击    │    3.37/16   │
└───────────────────────┴──────北大侠客行──┘
"""


class ParseTests(unittest.TestCase):
    def test_stage_hints(self):
        for expected, hint in HINTS:
            self.assertEqual(v.classify_stage(hint), expected, hint)

    def test_chat_lines_ignored(self):
        text = "【北侠QQ群】某人(abc): 老虎好可怕\n到票号把钱都给取出来\n"
        self.assertEqual(v.classify_stage(text), "bank")

    def test_skills(self):
        s = v.parse_skills(SKILLS)
        self.assertEqual(s["parry"], 4.52)
        self.assertEqual(s["taiyi-jian"], 3.37)
        self.assertEqual(s["force"], 5.0)

    def test_gift_validation(self):
        self.assertEqual(v.validate_gift("22 20 22 16 30 20"), [22, 20, 22, 16, 30, 20])
        with self.assertRaises(v.VillageError):
            v.validate_gift("22 20 22 20 30 20")
        with self.assertRaises(v.VillageError):
            v.validate_gift("22 20 22")

    def test_room_name(self):
        self.assertEqual(v.room_name("柳秀山庄正厅 - ★\n"), "柳秀山庄正厅")
        self.assertEqual(v.room_name("山庄大门 - [夏风]\n"), "山庄大门")

    def test_speech_guard(self):
        bot = v.VillageBot(object(), data_dir=tempfile.mkdtemp(), sleep=lambda s: None)
        for cmd in ("chat hi", "qq* visit", "chat* bye you", "say hi"):
            with self.assertRaises(v.VillageError):
                bot.send(cmd)
        self.assertEqual(bot.sent, [])


class FakeVillage:
    """Minimal late-stage village: 杏子林 farewell through carriage departure."""

    def __init__(self, stage="farewell"):
        self.stage = stage
        self.room = "杏子林"
        self.sent = []
        self.gift_done = False
        self.qu = 0

    def look(self):
        return "%s - \n" % self.room

    def send(self, cmd, wait=3.0):
        self.sent.append(cmd)
        if cmd == "look":
            return self.look()
        if cmd == "hp":
            return "│【食物】 289     / 300 │【潜能】 17641 │\n"
        if cmd == "jq":
            return {
                "farewell": "使用walk -c命令查看路径，并在路径起点按照说明去杏子林和游鲲翼道别\n",
                "qq": "使用qq* visit命令向QQ群里的玩家们问个好\n",
                "leave": "到南面的车马行坐马车离开柳秀山庄\n",
                "done": "",
            }[self.stage]
        if cmd.startswith("changegift"):
            self.gift_done = True
            return "恭喜你，游庄主成功为你改善先天资质！\n请输入chat* bye you\n"
        if cmd == "chat* bye you":
            self.stage = "qq"
            return "干的不错，你被奖励了五十点经验，一千二百五十点潜能！\n"
        if cmd == "qq* visit":
            self.stage = "leave"
            return "去车马行坐车离去开始你的江湖路吧！\n"
        if cmd == "s" and self.room == "杏子林":
            self.room = "车马行"
            return self.look()
        if cmd.startswith("gu "):
            self.room = "马车"
            return "马车 - \n你走上了一辆马车。\n"
        if cmd.startswith("qu "):
            self.qu += 1
            if self.qu == 1:
                return "你真的决定离开了吗？今日一别，再不能回。如果你下定了决心，请再输入一次:qu changan\n"
            return "马车缓缓开动，向着长安驶去。\n"
        if cmd == "xia":
            if self.qu >= 2:
                self.room = "三秦客栈"
                self.stage = "done"
            return self.look()
        if cmd == "i":
            return "│路引(Lu yin)                                                                │\n"
        return ""


class RunTests(unittest.TestCase):
    def make(self, game, **kw):
        return v.VillageBot(game, data_dir=tempfile.mkdtemp(), sleep=lambda s: None, **kw)

    def test_farewell_requires_gift(self):
        g = FakeVillage()
        with self.assertRaises(v.VillageError):
            self.make(g).run()
        self.assertFalse(any(c.startswith("changegift") for c in g.sent))

    def test_farewell_to_departure(self):
        g = FakeVillage()
        res = self.make(g, gift="22 20 22 16 30 20").run()
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["end_room"], "三秦客栈")
        self.assertTrue(res["leave"]["luyin"])
        self.assertIn("changegift 22 20 22 16 30 20", g.sent)
        self.assertIn("chat* bye you", g.sent)
        self.assertIn("qq* visit", g.sent)
        self.assertEqual(g.qu, 2)

    def test_dry_run(self):
        g = FakeVillage()
        res = self.make(g).run(dry_run=True)
        self.assertTrue(res["ok"])
        self.assertNotIn("chat* bye you", g.sent)


if __name__ == "__main__":
    unittest.main()
