"""Unit tests for quests.changan_baron using real 顾清和 baron logs (2026-12-30)."""
import json
import os
import tempfile
import unittest

from quests import changan_baron as cb

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "baron")


def load_cases():
    with open(os.path.join(FIX, "cases.json"), encoding="utf-8") as f:
        return json.load(f)


def case_inputs(case):
    """Rebuild profiles/clues/asked from fixture look and ask texts, like replay_log."""
    profiles = {}
    for lk in case["looks"]:
        p = cb.parse_npc_profile(lk["plain"], ansi_text=lk["raw"], npc_id=lk["target"])
        pid = p["id"] if lk["target"] == "luren" and p.get("id") else lk["target"]
        p["id"] = pid
        profiles[pid] = p
    clues, asked = [], set()
    for a in case["asks"]:
        clue = cb.parse_clue(a["plain"])
        if clue["status"] == "absent":
            continue
        target = a["target"].split()[0] if a["target"] else ""
        if target not in profiles:
            for pid, p in profiles.items():
                if p.get("name") == clue.get("speaker"):
                    target = pid
                    break
        asked.add(target)
        if clue["status"] == "clue":
            clues.append((target, clue["feature"], clue["value"]))
    return profiles, clues, asked


class ProfileParseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = load_cases()

    def find(self, case_id, target):
        for lk in self.cases[case_id]["looks"]:
            if lk["target"] == target:
                return lk
        self.fail("missing look %s in %s" % (target, case_id))

    def parse(self, case_id, target):
        lk = self.find(case_id, target)
        return cb.parse_npc_profile(lk["plain"], ansi_text=lk["raw"], npc_id=target)

    def test_bamboo_male(self):
        p = self.parse("1_988", "zuo linli")
        self.assertEqual(p["name"], "左林立")
        self.assertTrue(p["is_pedestrian"])
        self.assertEqual((p["gender"], p["age"], p["height"], p["build"]), ("male", "young", "tall", "slim"))
        self.assertEqual((p["cloth_name"], p["cloth_material"], p["cloth_color"]), ("狼皮袄", "padded", "dark"))
        self.assertEqual((p["shoe_name"], p["shoe_style"], p["shoe_color"]), ("马靴", "boot", "light"))
        self.assertEqual(p["hair"], "bald")

    def test_female_tall_fat(self):
        p = self.parse("1_988", "dugu yongxi")
        self.assertEqual((p["gender"], p["height"], p["build"]), ("female", "tall", "fat"))
        self.assertEqual(p["age"], "middle")  # 四十多岁
        self.assertEqual((p["cloth_name"], p["cloth_material"], p["cloth_color"]), ("旗袍", "silk", "light"))
        self.assertEqual((p["shoe_style"], p["shoe_color"]), ("cloth", "dark"))

    def test_eunuch_counts_as_both_genders(self):
        p = self.parse("1_988", "shui piaohui")
        self.assertTrue(p["eunuch"])
        self.assertEqual(sorted(p["genders"]), ["female", "male"])
        self.assertEqual(p["hair"], "black")
        self.assertEqual(p["cloth_material"], "silk")
        # 粉红绸衫 / 绣花小鞋 have no ANSI colour in the real output
        self.assertIsNone(p["cloth_color"])
        self.assertEqual(p["shoe_style"], "cloth")

    def test_short_fat_male_old(self):
        p = self.parse("1_988", "song yiyue")
        self.assertEqual((p["gender"], p["age"], p["height"], p["build"]), ("male", "old", "short", "fat"))
        self.assertEqual((p["cloth_material"], p["shoe_style"], p["shoe_color"]), ("silk", "cloth", "dark"))

    def test_all_fixture_pedestrians_fully_parsed(self):
        missing = []
        for cid, case in self.cases.items():
            for lk in case["looks"]:
                p = cb.parse_npc_profile(lk["plain"], ansi_text=lk["raw"], npc_id=lk["target"])
                for field in ("name", "gender", "age", "height", "build", "cloth_material", "shoe_style"):
                    if p.get(field) is None:
                        missing.append((cid, lk["target"], field))
        self.assertEqual(missing, [])

    def test_desc_table_covers_all_eight_descriptions(self):
        seen = set()
        for case in self.cases.values():
            for lk in case["looks"]:
                p = cb.parse_npc_profile(lk["plain"])
                seen.add(p["desc"].rstrip("。"))
        self.assertEqual(seen, set(cb.DESC_TABLE))

    def test_plain_text_without_ansi_leaves_colour_unknown(self):
        lk = self.find("1_988", "zuo linli")
        p = cb.parse_npc_profile(lk["plain"])
        self.assertIsNone(p["cloth_color"])
        self.assertEqual(p["cloth_material"], "padded")

    def test_non_pedestrian_not_marked(self):
        p = cb.parse_npc_profile("    LV 50\n            庙祝(Miao zhu)\n    他看起来约五十多岁。\n")
        self.assertFalse(p["is_pedestrian"])

    def test_age_boundaries(self):
        self.assertEqual([cb.age_group(y) for y in (10, 20, 30, 40, 50, 60, 70)],
                         ["young", "young", "young", "middle", "middle", "old", "old"])

    def test_colour_groups(self):
        self.assertEqual([cb.color_group(c) for c in (30, 31, 34, 35)], ["dark"] * 4)
        self.assertEqual([cb.color_group(c) for c in (32, 33, 36, 37)], ["light"] * 4)
        self.assertIsNone(cb.color_group(None))


class ClueParseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = load_cases()

    def test_every_real_reply_is_classified(self):
        unknown = []
        total = 0
        for cid, case in self.cases.items():
            for a in case["asks"]:
                c = cb.parse_clue(a["plain"])
                total += 1
                if c["status"] == "unknown" and "你说话太快" not in a["plain"]:
                    unknown.append((cid, a["plain"]))
        self.assertGreater(total, 100)
        self.assertEqual(unknown, [])

    def test_templates(self):
        samples = {
            "我注意到那天傍晚有一个有点发胖的人的在附近鬼鬼崇崇地转悠了好几次。": ("build", "fat"),
            "当时我正路过这个商铺，看见一个男子在附近鬼鬼祟祟地不知道干嘛。": ("gender", "male"),
            "前一阵子有一个高个子的顾客每天都到店里来，但是从不买东西，出事以后就再也没有看见这个人了。": ("height", "tall"),
            "当时我注意到这个人了，就是没敢上前，是一个中年人。": ("age", "middle"),
            "我记得当时有一个身穿浅色衣服的人非常值得怀疑": ("cloth_color", "light"),
            "我记得当时有一个身穿深色衣服的人非常值得怀疑": ("cloth_color", "dark"),
            "我记得当时有一个脚上穿着浅色鞋子的人非常值得怀疑": ("shoe_color", "light"),
            "只记得当时那个人身穿夹袄，非常破旧了，就这点印象非常深刻。": ("cloth_material", "padded"),
            "只记得当时那个人脚上穿着一双靴子，非常破旧了，就这点印象非常深刻。": ("shoe_style", "boot"),
            "当时晚上我看见有一个身穿丝绸衣服的人总在附近出没。": ("cloth_material", "silk"),
            "当时有一个脚上穿着一双布鞋的流民从店铺后面翻墙而出。": ("shoe_style", "cloth"),
            "当时有一个身穿布衣的流民从店铺后面翻墙而出。": ("cloth_material", "cloth"),
            "当时晚上我看见有一个脚上穿着一双凉鞋的人总在附近出没。": ("shoe_style", "sandal"),
            "前几天我去那家店里买东西的时候总有一个像个猴子一样的流民在附近转悠。": ("build", "slim"),
            "当时我正路过这个商铺，看见一个竹竿似的流民在附近鬼鬼祟祟地不知道干嘛。": ("build", "slim"),
            "我记不太清楚了，不过当时有一道黑影从店后面翻墙而出，长得有点偏瘦。": ("build", "slim"),
            "我记不太清楚了，不过当时有一道黑影从店后面翻墙而入，个子不太高。": ("height", "short"),
            "我记不太清楚了，不过当时有一道黑影从店后面翻墙而入，象一个女盗贼。": ("gender", "female"),
            "最近这条街上多了很多女流浪者，估计是她们干的。": ("gender", "female"),
            "我感觉这些路边的流浪汉嫌疑非常大。": ("gender", "male"),
            "那天我在附近乘凉，就感觉那时候有一个女流浪者走得比较急，拌了我一下，怀疑就是她干的。": ("gender", "female"),
            "当时我注意到这个人了，就是没敢上前，不过那个盗贼非常年轻。": ("age", "young"),
            "世风日下啊，头发花白了还出来干这种事情。": ("age", "old"),
            "这个案件我有点印象，那时候我看见有一个中年人背着一大袋东西从那家店铺的后门出来。": ("age", "middle"),
            "我家就在那家商铺后身，当天晚上看见有一个高个子从商铺后面翻墙而出。": ("height", "tall"),
            "前几天我去那家店里买东西的时候总有一个矮个子的流民在附近转悠。": ("height", "short"),
            "前一阵子有一个微微发福的顾客每天都到店里来，但是从不买东西，出事以后就再也没有看见这个人了。": ("build", "fat"),
            "我家就在那家商铺后身，当天晚上看见有一个人从商铺后面翻墙而出，身材有点胖。": ("build", "fat"),
            "长安城没法住人了，都快半只脚埋入棺材的人还出来偷东西。": ("age", "old"),
            "我注意到那天傍晚有一个高个子的在附近鬼鬼崇崇地转悠了好几次。": ("height", "tall"),
        }
        for text, (f, v) in samples.items():
            c = cb.parse_clue("某人说道：「%s」" % text)
            self.assertEqual((c["status"], c["feature"], c["value"]), ("clue", f, v), text)

    def test_no_info_and_absent(self):
        self.assertEqual(cb.parse_clue("罗晨说道：「我啥消息也不了解啊。」")["status"], "none")
        self.assertEqual(cb.parse_clue("仲燕雅说道：「你已经问过了，我这里就了解那么多消息。」")["status"], "none")
        self.assertEqual(cb.parse_clue("这里没有这个人。")["status"], "absent")

    def test_speaker(self):
        c = cb.parse_clue("你向左林立问道：这位大师，不知最近有没有听说什么消息？\n左林立说道：「我啥消息也不了解啊。」")
        self.assertEqual(c["speaker"], "左林立")


class SolverTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = load_cases()

    def solve(self, cid):
        profiles, clues, asked = case_inputs(self.cases[cid])
        return cb.solve_thief(profiles, clues, asked=len(asked)), profiles

    def test_successful_testifies_are_reproduced(self):
        checked = 0
        for cid, case in self.cases.items():
            wins = [t for t, lines in case["testify"] if any("正准备潜逃的罪犯" in l for l in lines)]
            if not wins:
                continue
            res, _ = self.solve(cid)
            self.assertIn(wins[0], res["candidates"], cid)
            if cid != "1_981":
                self.assertEqual(res["thief"], wins[0], cid)
                self.assertTrue(res["safe_to_testify"], (cid, res["diagnosis"]))
            checked += 1
        self.assertGreaterEqual(checked, 8)

    def test_981_rule_based_candidates_include_real_thief(self):
        res, _ = self.solve("1_981")
        self.assertIn("sun fei", res["candidates"])
        # luren duplicate of 金珍灵 must be merged
        self.assertNotIn("luren", res["reasons"])

    def test_failed_cases_are_not_safe_to_testify(self):
        for cid in ("1_1056", "1_1067", "1_1068", "1_1077"):
            res, _ = self.solve(cid)
            self.assertFalse(res["safe_to_testify"], cid)

    def test_missed_rooms_when_all_excluded(self):
        for cid in ("1_1009", "1_1058", "1_1068"):
            res, _ = self.solve(cid)
            self.assertEqual(res["candidates"], [], cid)
            self.assertTrue(res["missed_rooms_suspected"], cid)

    def test_too_few_asked_flags_missed(self):
        res, _ = self.solve("1_1056")
        self.assertTrue(res["missed_rooms_suspected"])
        self.assertLess(res["asked_count"], 6)

    def test_speaker_self_consistent_is_innocent(self):
        profiles = {
            "a": {"id": "a", "name": "甲", "genders": ["male"], "build": "slim"},
            "b": {"id": "b", "name": "乙", "genders": ["male"], "build": "fat"},
            "c": {"id": "c", "name": "丙", "genders": ["female"], "build": "slim"},
        }
        res = cb.solve_thief(profiles, [("a", "build", "slim")], min_asked=1)
        self.assertIn("a", res["innocent"])
        self.assertIn("b", res["innocent"])
        self.assertEqual(res["candidates"], ["c"])

    def test_others_not_matching_are_innocent_but_speaker_may_lie(self):
        profiles = {
            "a": {"id": "a", "name": "甲", "build": "fat"},
            "b": {"id": "b", "name": "乙", "build": "slim"},
            "c": {"id": "c", "name": "丙", "build": "fat"},
        }
        res = cb.solve_thief(profiles, [("a", "build", "slim")], min_asked=1)
        self.assertEqual(res["candidates"], ["a", "b"])
        self.assertIn("c", res["innocent"])

    def test_unknown_feature_does_not_exclude(self):
        profiles = {
            "a": {"id": "a", "name": "甲", "cloth_color": None},
            "b": {"id": "b", "name": "乙", "cloth_color": "dark"},
        }
        res = cb.solve_thief(profiles, [("b", "cloth_color", "light")], min_asked=1)
        self.assertIn("a", res["candidates"])

    def test_reasons_are_reported(self):
        res, _ = self.solve("1_988")
        self.assertTrue(res["reasons"]["dugu yongxi"])
        self.assertTrue(any(r["reasons"] for r in [res]))


class TaskAndRoomParseTest(unittest.TestCase):
    def test_task_list(self):
        text = open(os.path.join(FIX, "task_list.txt"), encoding="utf-8").read()
        tasks = cb.parse_task_list(text)
        self.assertEqual(len(tasks), 5)
        self.assertEqual(cb.choose_task(tasks)["id"], "1_988")
        self.assertEqual(cb.choose_task(tasks, ("普通",))["difficulty"], "普通")
        self.assertIsNone(cb.choose_task(tasks, ("困难",)))

    def test_reward(self):
        self.assertEqual(cb.parse_reward("由于你的突出贡献，特奖励爵位贡献二点，用于提升爵位。"), 2)
        self.assertEqual(cb.parse_reward("由于你的突出贡献，特奖励爵位贡献十二点，用于提升爵位。"), 12)
        self.assertEqual(cb.parse_reward("由于你的突出贡献，特奖励爵位贡献二十四点，用于提升爵位。"), 24)
        self.assertIsNone(cb.parse_reward("你未领取任务，也不能领取奖励。"))

    def test_room(self):
        text = """                    顺街                        
                         ＼          
                朱雀大街---大慈恩寺---大雁塔    
大慈恩寺 - 
    大慈恩寺是唐高宗为追念他的母亲文德皇后而建。

    这里明显的方向有 northwest、east、west 和 southeast。

    「金刚怒目」左林立(Zuo linli)
    独孤咏希(Dugu yongxi)
    庙祝(Miao zhu)
> """
        r = cb.parse_room(text)
        self.assertEqual(r["name"], "大慈恩寺")
        self.assertEqual(r["exits"], ["nw", "e", "w", "se"])
        self.assertEqual([p[1] for p in r["people"]], ["zuo linli", "dugu yongxi", "miao zhu"])
        self.assertFalse(cb.is_pedestrian_candidate("庙祝", "miao zhu"))


class FakeGame:
    """Tiny world: 大慈恩寺 with neighbours, pedestrians answer clues."""

    def __init__(self):
        self.room = "大慈恩寺"
        self.sent = []
        self.links = {
            ("大慈恩寺", "w"): "朱雀大街", ("朱雀大街", "e"): "大慈恩寺",
            ("大慈恩寺", "nw"): "顺街", ("顺街", "se"): "大慈恩寺",
            ("大慈恩寺", "se"): "曲江池边", ("曲江池边", "nw"): "大慈恩寺",
            ("大慈恩寺", "e"): "大雁塔", ("大雁塔", "w"): "大慈恩寺",
        }
        self.exits = {"大慈恩寺": ["northwest", "east", "west", "southeast"], "朱雀大街": ["east"],
                      "顺街": ["southeast"], "曲江池边": ["northwest"], "大雁塔": ["west"]}
        self.people = {
            "大慈恩寺": [("左林立", "zuo linli"), ("罗晨", "luo chen"), ("独孤咏希", "dugu yongxi")],
            "朱雀大街": [("水飘慧", "shui piaohui")],
            "顺街": [("宋仪月", "song yiyue")],
            "曲江池边": [("陶茜翠", "tao xicui")],
            "大雁塔": [],
        }
        cases = load_cases()["1_988"]
        self.looks = {lk["target"]: lk for lk in cases["looks"]}
        self.asks = {}
        for a in cases["asks"]:
            c = cb.parse_clue(a["plain"])
            self.asks[c["speaker"]] = a["plain"]
        self.names = {pid: d for ps in self.people.values() for d, pid in ps}

    def room_text(self):
        lines = [self.room + " - ", "    描述", "", "    这里明显的方向有 " + "、".join(self.exits[self.room]) + "。", ""]
        for d, pid in self.people[self.room]:
            lines.append("    %s(%s)" % (d, pid.title()))
        return "\n".join(lines) + "\n> "

    def send(self, cmd, wait=4.0):
        self.sent.append(cmd)
        if cmd == "look":
            return self.room_text()
        if cmd in cb.MOVE_DIRS:
            nxt = self.links.get((self.room, cmd))
            if not nxt:
                return "这个方向没有出路。"
            self.room = nxt
            return self.room_text()
        if cmd.startswith("look "):
            return self.looks[cmd[5:]]["raw"]
        if cmd.startswith("ask ") and "消息" in cmd:
            pid = cmd[4:].split(" about")[0].strip()
            name = self.names.get(pid)
            here = [p for _, p in self.people[self.room]]
            if pid not in here:
                return "这里没有这个人。"
            return self.asks.get(name, "%s说道：「我啥消息也不了解啊。」" % name)
        if cmd.startswith("testify"):
            return "你发现了正准备潜逃的罪犯，向附近巡街的金吾卫举报了，可以去衙门领奖了。"
        if "领赏" in cmd:
            return "由于你的突出贡献，特奖励爵位贡献十二点，用于提升爵位。"
        return ""


class FlowSafetyTest(unittest.TestCase):
    def test_forbidden_commands(self):
        self.assertTrue(cb.is_forbidden("ask dugu yongxi about 盗贼"))
        self.assertTrue(cb.is_forbidden("kill dugu yongxi"))
        self.assertFalse(cb.is_forbidden("ask dugu yongxi about 消息"))
        self.assertFalse(cb.is_forbidden("testify dugu yongxi"))
        game = FakeGame()
        bb = cb.BaronBot(game, data_dir=tempfile.mkdtemp())
        with self.assertRaises(cb.ForbiddenCommand):
            bb.send("ask dugu yongxi about 盗贼")
        self.assertEqual(game.sent, [])

    def test_collect_solve_and_testify_real_case(self):
        game = FakeGame()
        d = tempfile.mkdtemp()
        bb = cb.BaronBot(game, data_dir=d, radius=2)
        res = bb.solve_here()
        self.assertEqual(game.room, "大慈恩寺")  # returned to start
        self.assertEqual(len(res and bb.sent) > 0, True)
        self.assertEqual(res["thief"], "dugu yongxi", res)
        self.assertEqual(res["testified"], "success")
        self.assertFalse(any("盗贼" in c for c in game.sent))
        pts, _ = bb.claim()
        self.assertEqual(pts, 12)
        self.assertEqual(bb.contribution, 12)
        self.assertTrue(os.path.exists(os.path.join(d, "baron_state.json")))

    def test_dry_run_never_testifies(self):
        game = FakeGame()
        bb = cb.BaronBot(game, data_dir=tempfile.mkdtemp(), radius=2, dry_run=True)
        res = bb.solve_here()
        self.assertEqual(res["thief"], "dugu yongxi")
        self.assertIsNone(res["testified"])
        self.assertFalse(any(c.startswith("testify") for c in game.sent))

    def test_openxkx_dir_isolation(self):
        d = tempfile.mkdtemp()
        old = os.environ.get("OPENXKX_DIR")
        os.environ["OPENXKX_DIR"] = d
        try:
            bb = cb.BaronBot(FakeGame())
            self.assertEqual(bb.data_dir, d)
        finally:
            if old is None:
                os.environ.pop("OPENXKX_DIR", None)
            else:
                os.environ["OPENXKX_DIR"] = old


class ContendedTaskTest(unittest.TestCase):
    def make_bot(self, responses):
        game = FakeGame()
        self.sleeps = []
        self.listings = 0
        listing = (
            "  1_1170  缉拿罪犯「挑战」     新建  11:45:46   12:00:46             某地 无 0\n"
            "  1_1171  缉拿罪犯「简单」     新建  11:45:46   12:00:46             某地 无 0\n"
        )
        empty = "官府公布以下任务请全城百姓协助完成："
        self.queue = list(responses)

        def send(cmd, wait=4.0):
            game.sent.append(cmd)
            if cmd == "ask shaoyin about 任务信息":
                self.listings += 1
                item = self.queue.pop(0) if len(self.queue) > 1 else self.queue[0]
                return {"list": listing, "empty": empty,
                        "cooldown": "郭隆说道：你刚刚才问过，等等再来吧。"}[item]
            if cmd == "record 1_1170":
                return "任务「缉拿罪犯「挑战」」并不是你的任务。\n这个任务不是你能领取的，请查询一下别的任务。"
            if cmd == "record 1_1171":
                return "丢失了几件贵重物品，你过去协助查看一下案情。"
            return ""

        game.send = send
        bb = cb.BaronBot(game, data_dir=tempfile.mkdtemp(), sleep=self.sleeps.append)
        bb.locate_by_image = lambda: ([], "大慈恩寺")
        bb.solve_here = lambda: {"testified": "success", "thief": "x"}
        bb.return_to_hall = lambda: True
        return game, bb

    def test_taken_task_falls_back_without_relisting(self):
        game, bb = self.make_bot(["list"])
        report = bb.run()[0]
        self.assertEqual(report["result"], "success", report)
        self.assertEqual(report["task"]["id"], "1_1171")
        self.assertEqual(report["unavailable_tasks"], ["1_1170"])
        self.assertEqual(self.listings, 1)
        self.assertEqual(self.sleeps, [])

    def test_wait_for_refresh_then_complete(self):
        game, bb = self.make_bot(["empty", "cooldown", "cooldown", "list"])
        report = bb.run(wait_minutes=2)[0]
        self.assertEqual(report["result"], "success", report)
        self.assertTrue(self.sleeps)
        self.assertTrue(all(x >= 15 for x in self.sleeps))

    def test_wait_is_bounded(self):
        game, bb = self.make_bot(["empty"])
        report = bb.run(wait_minutes=0.5)[0]
        self.assertEqual(report["result"], "no_task")
        self.assertEqual(sum(self.sleeps), 30)
        self.assertFalse(any(c.startswith("record ") for c in game.sent))


class IdenticalStreetCollectionTest(unittest.TestCase):
    def test_collects_from_identical_adjacent_streets(self):
        class StreetGame:
            def __init__(self):
                self.pos = 0
                self.sent = []

            def room(self, pos):
                people = {0: "wei le", 1: "pan ying", 2: "dong rongling"}
                names = {"wei le": "卫乐", "pan ying": "潘莹", "dong rongling": "董融灵"}
                pid = people.get(pos)
                text = "通化门大街 - \n    描述\n    这里明显的方向有 east 和 west。\n"
                if pid:
                    text += "    %s(%s)\n" % (names[pid], pid.title())
                return text

            def send(self, cmd, wait=4.0):
                self.sent.append(cmd)
                if cmd == "look":
                    return self.room(self.pos)
                if cmd == "e":
                    self.pos += 1
                    return self.room(self.pos)
                if cmd == "w":
                    if self.pos == 0:
                        return "这个方向没有出路。"
                    self.pos -= 1
                    return self.room(self.pos)
                if cmd.startswith("look "):
                    return "    LV 10   \n    某人(%s)\n这是一位矮小粗胖的行人。\n" % cmd[5:].title()
                if cmd.startswith("ask "):
                    return "某人说道：「我啥消息也不了解啊。」"
                return ""

        game = StreetGame()
        bb = cb.BaronBot(game, data_dir=tempfile.mkdtemp(), radius=2)
        collected = bb.collect()
        self.assertEqual(collected["asked"], {"wei le", "pan ying", "dong rongling"})
        self.assertEqual(game.pos, 0)


class ImperialSafetyTest(unittest.TestCase):
    def test_search_never_enters_imperial_city(self):
        game = FakeGame()
        game.room = "朱雀门"
        game.exits = {"朱雀门": ["south", "north", "eastup", "westup"]}
        game.people = {"朱雀门": [], "内城墙": []}
        game.links = {("朱雀门", "wu"): "内城墙", ("朱雀门", "eu"): "内城墙",
                      ("朱雀门", "n"): "内城墙"}
        for mode in ("locate", "collect", "target"):
            bb = cb.BaronBot(game, data_dir=tempfile.mkdtemp(), radius=2)
            if mode == "locate":
                bb.locate_scene(search_radius=2)
            elif mode == "collect":
                bb.collect()
            else:
                bb.find_target_nearby("nobody here", radius=2)
            self.assertFalse(any(c in ("n", "wu", "eu") for c in game.sent), (mode, game.sent))
        self.assertFalse(cb.is_imperial_move({"name": "安福门"}, "w"))
        self.assertTrue(cb.is_imperial_move({"name": "安福门"}, "nu"))

    def test_guard_attack_stops_run_without_more_commands(self):
        game = FakeGame()

        def send(cmd, wait=4.0):
            game.sent.append(cmd)
            return "金吾卫卫士大喝道：大胆毛贼，这个地方也是你等能够闯的？"

        game.send = send
        bb = cb.BaronBot(game, data_dir=tempfile.mkdtemp())
        reports = bb.run()
        self.assertEqual(reports[0]["result"], "character_down")
        self.assertEqual(len(game.sent), 1)


class RoomDescriptionExitTest(unittest.TestCase):
    def test_description_mentioning_directions_does_not_hide_exits(self):
        text = chr(10).join([
            "春明门大街 - ",
            "    这里是长安的东大街，东西北三个方向分别通往春明门、朱雀大街和丹凤门，南面是",
            "热闹的东市。",
            "    这里明显的方向有 north、east、west 和 south。",
            "    欧灵瑞(Ou lingrui)",
            ">",
        ])
        room = cb.parse_room(text)
        self.assertEqual(room["exits"], ["n", "e", "w", "s"])
        self.assertEqual(room["people"], [("欧灵瑞", "ou lingrui")])


class MiddleAgeClueTest(unittest.TestCase):
    def test_laodabuxiao_means_middle_aged(self):
        c = cb.parse_clue("木彪豹说道：「这个事情百分百是街头黑衣帮的那些人干的，那些人也老大不小了，还在到处混日子。」")
        self.assertEqual((c["status"], c["feature"], c["value"]), ("clue", "age", "middle"))


if __name__ == "__main__":
    unittest.main()


class RunFlowTest(unittest.TestCase):
    def test_run_accepts_by_priority_locates_solves_and_claims(self):
        game = FakeGame()
        game.room = "京兆府侧厅"
        game.links[("京兆府侧厅", "e")] = "京兆府"
        game.links[("京兆府", "w")] = "京兆府侧厅"
        game.links[("京兆府", "n")] = "大慈恩寺"
        game.links[("大慈恩寺", "s")] = "京兆府"
        game.exits["京兆府侧厅"] = ["east"]
        game.exits["京兆府"] = ["west", "north"]
        game.exits["大慈恩寺"] = ["northwest", "east", "west", "southeast", "south"]
        game.people["京兆府侧厅"] = [("京兆少尹 郭隆", "guo long")]
        game.people["京兆府"] = [("京兆尹 孟温礼", "meng wenli")]
        orig = game.send

        def send(cmd, wait=4.0):
            if cmd == "ask shaoyin about 任务信息":
                game.sent.append(cmd)
                return open(os.path.join(FIX, "task_list.txt"), encoding="utf-8").read()
            if cmd.startswith("record 1_"):
                game.sent.append(cmd)
                return "最近长安城内出现不少盗窃事件，有人报告此地附近商铺\n丢失了几件贵重物品，你过去协助查看一下案情。"
            return orig(cmd, wait)

        game.send = send
        bb = cb.BaronBot(game, data_dir=tempfile.mkdtemp(), radius=2)
        reports = bb.run(rounds=1, priority=("挑战", "普通", "简单"))
        self.assertEqual(reports[0]["task"]["difficulty"], "挑战")
        self.assertEqual(reports[0]["result"], "success", reports)
        self.assertEqual(reports[0]["reward"], 12)
        self.assertEqual(game.room, "京兆府侧厅")
        self.assertFalse(any("盗贼" in c for c in game.sent))
        self.assertTrue(any(c.startswith("testify") for c in game.sent))

    def test_run_dry_run_does_not_testify_or_cancel(self):
        game = FakeGame()
        bb = cb.BaronBot(game, data_dir=tempfile.mkdtemp(), radius=2, dry_run=True)
        orig = game.send

        def send(cmd, wait=4.0):
            if cmd == "ask shaoyin about 任务信息":
                game.sent.append(cmd)
                return open(os.path.join(FIX, "task_list.txt"), encoding="utf-8").read()
            if cmd.startswith("record 1_"):
                game.sent.append(cmd)
                return "丢失了几件贵重物品，你过去协助查看一下案情。"
            return orig(cmd, wait)

        game.send = send
        reports = bb.run(rounds=1)
        self.assertIsNone(reports[0]["solve"]["testified"])
        self.assertFalse(any(c.startswith("testify") for c in game.sent))
        self.assertNotIn("record cancel", game.sent)


class ListCooldownTest(unittest.TestCase):
    def test_cooldown_reply_is_retried_until_list_arrives(self):
        game = FakeGame()
        calls = {"n": 0}
        listing = open(os.path.join(FIX, "task_list.txt"), encoding="utf-8").read()

        def send(cmd, wait=4.0):
            game.sent.append(cmd)
            if cmd == "ask shaoyin about 任务信息":
                calls["n"] += 1
                if calls["n"] < 3:
                    return "你向郭隆打听有关『任务信息』的消息。\n郭隆说道：你刚刚才问过，等等再来吧。"
                return listing
            return ""

        game.send = send
        bb = cb.BaronBot(game, data_dir=tempfile.mkdtemp(), sleep=lambda s: None)
        tasks, out = bb.list_tasks()
        self.assertGreaterEqual(calls["n"], 3)
        self.assertTrue(tasks, out)
        self.assertNotIn("刚刚才问过", out)

    def test_persistent_cooldown_is_not_reported_as_no_task(self):
        game = FakeGame()

        def send(cmd, wait=4.0):
            game.sent.append(cmd)
            if cmd == "ask shaoyin about 任务信息":
                return "郭隆说道：你刚刚才问过，等等再来吧。"
            return ""

        game.send = send
        bb = cb.BaronBot(game, data_dir=tempfile.mkdtemp(), sleep=lambda s: None)
        reports = bb.run(rounds=1)
        self.assertEqual(reports[0]["result"], "list_cooldown")
        self.assertFalse(any(c.startswith("record ") for c in game.sent))


class LocationRouteTest(unittest.TestCase):
    def test_match_scene_name_prefers_longer_name(self):
        self.assertEqual(cb.match_scene_name("地点：大雁塔"), "大雁塔")
        self.assertEqual(cb.match_scene_name("东市"), "东市")
        self.assertIsNone(cb.match_scene_name("未知地方"))

    def test_extract_location_url(self):
        text = "你的客户端不支持MXP\nhttp://fullme.pkuxkx.net/robot.php?filename=1798592108186967\n案情"
        self.assertEqual(cb.extract_location_url(text), "http://fullme.pkuxkx.net/robot.php?filename=1798592108186967")

    def test_read_scene_uses_injected_recognizer(self):
        text = "http://fullme.pkuxkx.net/robot.php?filename=1\n案情"
        name = cb.read_scene_from_accept(text, fetcher=lambda url: [b"img"], recognizer=lambda images: "大雁塔")
        self.assertEqual(name, "大雁塔")

    def test_failed_scene_returns_to_hall_before_cancel(self):
        game = FakeGame()
        game.room = "京兆府侧厅"
        game.links[("京兆府侧厅", "e")] = "京兆府"
        game.links[("京兆府", "w")] = "京兆府侧厅"
        game.exits["京兆府侧厅"] = ["east"]
        game.exits["京兆府"] = ["west"]
        game.people["京兆府侧厅"] = []
        game.people["京兆府"] = []
        orig = game.send

        def send(cmd, wait=4.0):
            if cmd == "ask shaoyin about 任务信息":
                game.sent.append(cmd)
                return open(os.path.join(FIX, "task_list.txt"), encoding="utf-8").read()
            if cmd.startswith("record 1_"):
                game.sent.append(cmd)
                return "http://fullme.pkuxkx.net/robot.php?filename=1\n丢失了几件贵重物品，你过去协助查看一下案情。"
            if cmd == "record cancel":
                game.sent.append(cmd)
                return "你取消了上一次领取的通缉任务。" if game.room == "京兆府侧厅" else "什么？"
            return orig(cmd, wait)

        game.send = send
        bb = cb.BaronBot(game, data_dir=tempfile.mkdtemp(), radius=1, sleep=lambda s: None)
        bb.location_fetcher = lambda url: [b"img"]
        bb.location_recognizer = lambda images: "大雁塔"
        reports = bb.run(rounds=1, priority=("挑战", "普通", "简单"))
        self.assertEqual(game.room, "京兆府侧厅")
        if "record cancel" in game.sent:
            self.assertEqual(game.room, "京兆府侧厅")
        self.assertIn(reports[0]["result"], ("scene_not_found", "not_safe", "success", "insufficient", "wrong", "unknown"))


class TestifyPresenceTest(unittest.TestCase):
    def test_shunjie_has_two_routes(self):
        self.assertEqual(len(cb.SCENE_ALTERNATES["顺街"]), 2)
        self.assertNotEqual(cb.SCENE_ALTERNATES["顺街"][0], cb.SCENE_ALTERNATES["顺街"][1])

    def test_testify_moves_to_room_where_target_is(self):
        game = FakeGame()
        game.room = "大慈恩寺"
        # target is on 朱雀大街, not in 大慈恩寺
        game.people["大慈恩寺"] = [("罗晨", "luo chen")]
        game.people["朱雀大街"] = [("独孤咏希", "dugu yongxi")]
        bb = cb.BaronBot(game, data_dir=tempfile.mkdtemp())
        status, out = bb.testify("dugu yongxi")
        self.assertEqual(game.room, "朱雀大街")
        self.assertEqual(status, "success", out)
        self.assertIn("testify dugu yongxi", game.sent)

    def test_testify_absent_does_not_send_when_missing(self):
        game = FakeGame()
        game.room = "大雁塔"
        game.people["大雁塔"] = []
        game.people["大慈恩寺"] = []
        bb = cb.BaronBot(game, data_dir=tempfile.mkdtemp())
        status, _ = bb.testify("nobody here")
        self.assertEqual(status, "absent")
        self.assertFalse(any(c.startswith("testify") for c in game.sent))
