"""Offline tests for 诵经 page parsing, book-title detection and fast page lookup."""
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
if os.path.isdir(os.path.join(ROOT, "menpai")):
    import menpai.wudang.wdq as wdq
else:
    import wdq

SEP = "=" * 64


def page_text(head, body, book, page_cn, total_cn):
    return "\n".join([head, SEP, "==" + " " * 60 + "==",
                      "==   " + body + "   ==",
                      "==" + " " * 60 + "==", SEP,
                      f"{book}                             第{page_cn}页/总{total_cn}页",
                      "上一页(pageup)/下一页(pagedown)                   诵经(chanting)", "> "])


ZA = page_text("庄子·杂篇·让王(19)", "屠羊说曰楚国之法", "庄子·杂篇「下卷」", "十九", "二百零八")
NEI = page_text("庄子·内篇·逍遥游(1)", "北冥有鱼其名为鲲", "庄子·内篇「上卷」", "一", "九十五")


class ParseTests(unittest.TestCase):
    def test_cn_num(self):
        self.assertEqual(wdq.Q.cn_num("十九"), 19)
        self.assertEqual(wdq.Q.cn_num("二百零八"), 208)
        self.assertEqual(wdq.Q.cn_num("九十五"), 95)

    def test_parse_footer_book_and_pages(self):
        info = wdq.parse_page(ZA, 19)
        self.assertEqual(info["book"], "庄子·杂篇「下卷」")
        self.assertEqual(info["chapter"], "庄子·杂篇·让王")
        self.assertEqual(info["section"], 19)
        self.assertEqual(info["page"], 19)
        self.assertEqual(info["total"], 208)
        self.assertIn("屠羊说", info["text"])

    def test_parse_detects_wrong_book(self):
        # page 1 of the shadowing loose copy (the 15:03 failure)
        info = wdq.parse_page(NEI, 1)
        self.assertEqual(info["book"], "庄子·内篇「上卷」")
        self.assertNotEqual(info["book"], "庄子·杂篇「下卷」")

    def test_parse_with_chat_noise(self):
        noisy = "【北侠QQ群】某人(X): 抢了偶然大佬的奖励\n" + ZA
        info = wdq.parse_page(noisy, 19)
        self.assertEqual(info["section"], 19)
        self.assertEqual(info["book"], "庄子·杂篇「下卷」")

    def test_parse_busy_is_none(self):
        self.assertIsNone(wdq.parse_page("你正忙着。\n> ", 3))

    def test_estimate_page(self):
        info = {"chapter": "庄子·杂篇·让王", "section": 1, "page": 1, "total": 208}
        self.assertEqual(wdq.estimate_page(info, [], "让王", 19), 19)
        info = {"chapter": "庄子·内篇·齐物论", "section": 28, "page": 48, "total": 95}
        self.assertEqual(wdq.estimate_page(info, [], "齐物论", 19), 39)
        self.assertIsNone(wdq.estimate_page(info, [], "养生主", 3))


class FakeBook:
    """Book model: chapters laid out back to back, one section per page."""

    def __init__(self, title, chapters):
        self.title = title
        self.chapters = chapters  # [(short, count)]
        self.pages = []
        for short, n in chapters:
            for s in range(1, n + 1):
                self.pages.append((short, s))

    def render(self, p):
        short, s = self.pages[p - 1]
        total = len(self.pages)
        return {"book": self.title, "chapter": "庄子·杂篇·" + short, "section": s,
                "page": p, "total": total, "text": "正文"}


class FakeQ(wdq.Q):
    def __init__(self, books):
        # books: stack, last = most recently acquired = opened by 'page'
        self.stack = list(books)
        self.reads = []
        self.dropped = []

    def read_page(self, n):
        self.reads.append(n)
        top = self.stack[-1]
        n = max(1, min(len(top.pages), n))
        return top.render(n)

    def book_chapters(self):
        return [c for c, _ in self.stack[-1].chapters]

    def held_books(self):
        return [(b.title, "zhuang zi") for b in self.stack]

    def drop_active_book(self, bid="zhuang zi"):
        self.dropped.append(self.stack.pop().title)
        return True


ZA_BOOK = lambda: FakeBook("庄子·杂篇「下卷」", [("让王", 45), ("盗跖", 40), ("说剑", 20),
                                              ("渔父", 25), ("列御寇", 34), ("天下", 44)])
NEI_BOOK = lambda: FakeBook("庄子·内篇「上卷」", [("逍遥游", 20), ("齐物论", 48), ("养生主", 27)])


class FindTests(unittest.TestCase):
    def test_first_chapter_direct_hit(self):
        q = FakeQ([ZA_BOOK()])
        info = q.find_section("庄子·杂篇·让王", 19, "庄子·杂篇「下卷」")
        self.assertEqual(info["page"], 19)
        self.assertLessEqual(len(q.reads), 3)

    def test_later_chapter(self):
        q = FakeQ([ZA_BOOK()])
        info = q.find_section("庄子·杂篇·天下", 30, "庄子·杂篇「下卷」")
        self.assertEqual((info["chapter"], info["section"]), ("庄子·杂篇·天下", 30))
        self.assertLessEqual(len(q.reads), 8)

    def test_every_section_found_quickly(self):
        for short, n in ZA_BOOK().chapters:
            for s in (1, n // 2, n):
                q = FakeQ([ZA_BOOK()])
                info = q.find_section("庄子·杂篇·" + short, s, "庄子·杂篇「下卷」")
                self.assertIsNotNone(info, (short, s))
                self.assertEqual((info["chapter"].split("·")[-1], info["section"]), (short, s))
                self.assertLessEqual(len(q.reads), 9, (short, s, q.reads))

    def test_shadowing_loose_book_is_dropped(self):
        # borrowed 杂篇下卷 first, then a loose 内篇上卷 picked up -> page opens 内篇
        q = FakeQ([ZA_BOOK(), NEI_BOOK()])
        info = q.find_section("庄子·杂篇·让王", 19, "庄子·杂篇「下卷」")
        self.assertEqual(q.dropped, ["庄子·内篇「上卷」"])
        self.assertEqual(info["book"], "庄子·杂篇「下卷」")
        self.assertEqual(info["page"], 19)

    def test_missing_target_book_fails_fast(self):
        q = FakeQ([NEI_BOOK()])
        info = q.find_section("庄子·杂篇·让王", 19, "庄子·杂篇「下卷」")
        self.assertIsNone(info)
        self.assertEqual(q.dropped, [])
        self.assertLess(len(q.reads), 10)

    def test_chapter_alias_yangshengzhu_typo_in_toc(self):
        # PKUXKX 'l zhuang zi' for 庄子·内篇「上卷」 prints '养身主' while quest asks '养生主'.
        class TypoTocQ(FakeQ):
            def book_chapters(self):
                return ["逍遥游", "齐物论", "养身主"]

        q = TypoTocQ([NEI_BOOK()])
        info = q.find_section("庄子·内篇·养生主", 11, "庄子·内篇「上卷」")
        self.assertIsNotNone(info)
        self.assertEqual(info["page"], 20 + 48 + 11)
        self.assertEqual(info["section"], 11)

    def test_chapter_alias_yangshengzhu_typo_in_page_header(self):
        typo_book = FakeBook("庄子·内篇「上卷」", [("逍遥游", 20), ("齐物论", 48), ("养身主", 27)])
        q = FakeQ([typo_book])
        info = q.find_section("庄子·内篇·养生主", 11, "庄子·内篇「上卷」")
        self.assertIsNotNone(info)
        self.assertEqual(info["page"], 20 + 48 + 11)
        self.assertEqual(info["section"], 11)


if __name__ == "__main__":
    unittest.main()


DDJ26 = page_text("第二十六章", "重为轻根静为躁君", "道德经「上卷」", "二十八", "四十五")
DDJ20A = page_text("第二十章(1)", "绝学无忧唯之与阿", "道德经「上卷」", "二十一", "四十五")
DDJ20B = page_text("第二十章(2)", "若无所归众人皆有余", "道德经「上卷」", "二十二", "四十五")


class DaodejingTests(unittest.TestCase):
    def test_parse_single_page_chapter(self):
        info = wdq.parse_page(DDJ26, 28)
        self.assertEqual(info["book"], "道德经「上卷」")
        self.assertEqual(info["chapter"], "道德经")
        self.assertEqual(info["section"], 26)
        self.assertEqual(info["part"], 1)
        self.assertEqual(info["page"], 28)
        self.assertEqual(info["total"], 45)
        self.assertIn("重为轻根", info["text"])

    def test_parse_split_chapter_parts(self):
        a = wdq.parse_page(DDJ20A, 21)
        b = wdq.parse_page(DDJ20B, 22)
        self.assertEqual((a["section"], a["part"]), (20, 1))
        self.assertEqual((b["section"], b["part"]), (20, 2))

    def test_quest_wording(self):
        text = "冲虚道长说道：「今天全派弟子要在天柱峰下熟读典籍，据说要诵唱道德经「上卷」的第二十六章。道教典籍可以从复真观找到或者找知客道长租借！」"
        m = wdq.DAODE_QUEST_RE.search(text)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), "道德经「上卷」")
        self.assertEqual(wdq.Q.cn_num(m.group(2)), 26)
        self.assertIsNone(re.search(r"诵唱(\S+?)的(\S+?)\((\d+)\)", text))

    def test_split_chapter_quest_wording_is_daode(self):
        # Seen 2026-12-24 13:57: '据说要诵唱道德经「上卷」的第三十八章(2)'.
        text = ("冲虚道长说道：「今天全派弟子要在复真观熟读典籍，据说要诵唱道德经「上卷」的第三十八章(2)"
                "。道教典籍可以从复真观找到或者找知客道长租借！」")
        dm = wdq.DAODE_QUEST_RE.search(text)
        self.assertIsNotNone(dm)
        self.assertEqual(dm.group(1), "道德经「上卷」")
        self.assertEqual(wdq.Q.cn_num(dm.group(2)), 38)
        # the 庄子 form also matches this text, so 道德经 must be tried first
        self.assertIsNotNone(re.search(r"诵唱(\S+?)的(\S+?)\((\d+)\)", text))
        import inspect
        src = inspect.getsource(wdq.Q.do_songjing)
        self.assertLess(src.index("dm = DAODE_QUEST_RE.search(text)"),
                        src.index('m = None if dm else re.search'))

    def test_zhuangzi_still_parsed(self):
        info = wdq.parse_page(ZA, 19)
        self.assertEqual(info["chapter"], "庄子·杂篇·让王")
        self.assertNotIn("part", info)


if __name__ == "__main__":
    unittest.main()
