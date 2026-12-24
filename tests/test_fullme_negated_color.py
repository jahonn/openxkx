"""Offline tests for the 2026-12-24 10:45 fullme failure.

- Colour rule "本次fullme请输入没去除蓝色的字" (negated removal = keep blue) was not parsed.
- The third attempt re-downloaded the captcha, the page had no image any more
  (refresh limit), and the solver gave up with fetch_error without saving the
  frames downloaded on attempts 1-2.
"""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from common import fullme

JPG = b"\xff\xd8\xff\xe0" + b"jpegdata"
JPG2 = b"\xff\xd8\xff\xe0" + b"otherframe"
PAGE = "http://fullme.pkuxkx.net/robot.php?filename=123"
MUD_ISSUE = ("你的客户端不支持MXP,请直接打开链接查看图片。\n" + PAGE + "\n"
             "你过去24小时只休息了6小时，请注意劳逸结合，本次fullme请输入没去除蓝色的字。\n"
             "请输入你看到的图片上的内容。\n> \n")
SUCCESS = "你突然感到精神一振，浑身似乎又充满了力量！\n> \n"
WRONG = "好像什么都没有发生，但是又好像有什么事情做错了。再来一次试试！\n> \n"
PREFIX = "你过去24小时只休息了6小时，请注意劳逸结合，本次fullme请输入"


def hint(rule):
    return PREFIX + rule + "。\n"


class NegatedRemovalRuleTests(unittest.TestCase):
    def test_mei_quchu_blue_is_include_blue(self):
        self.assertEqual(fullme.parse_color_rule(MUD_ISSUE), ("include", "blue"))
        self.assertEqual(fullme.parse_color_rule(hint("没去除蓝色的字")), ("include", "blue"))

    def test_other_negated_removals_are_include(self):
        for rule, color in (("没有去除红色的字", "red"), ("未去掉黑色的字", "black"),
                            ("没除去蓝颜色的字", "blue")):
            self.assertEqual(fullme.parse_color_rule(hint(rule)), ("include", color), rule)

    def test_bushi_red_is_exclude_red(self):
        # 2026-12-24 11:03 live captcha: "本次fullme请输入不是红色的字。"
        self.assertEqual(fullme.parse_color_rule(hint("不是红色的字")), ("exclude", "red"))
        self.assertEqual(fullme.parse_color_rule(hint("不是蓝色的字")), ("exclude", "blue"))
        body = fullme.build_request_body([JPG], mud_hint=hint("不是红色的字"))
        self.assertIn("EXCEPT those drawn in RED", body["contents"][0]["parts"][0]["text"])

    def test_plain_removal_is_exclude(self):
        self.assertEqual(fullme.parse_color_rule(hint("去除蓝色的字")), ("exclude", "blue"))
        self.assertEqual(fullme.parse_color_rule(hint("去掉赤色的字")), ("exclude", "red"))

    def test_previously_supported_rules_unchanged(self):
        cases = {
            "只包括大红色的字": ("include", "red"),
            "留下来蓝色的字": ("include", "blue"),
            "留下来蓝颜色的字": ("include", "blue"),
            "仅有大海颜色的字": ("include", "blue"),
            "只留下黑色的字": ("include", "black"),
            "只含晚霞颜色的字": ("include", "red"),
            "忽略纯黑色的字": ("exclude", "black"),
            "不包括红色的字": ("exclude", "red"),
            "不包括深墨色的字": ("exclude", "black"),
            "避开蓝颜色的字": ("exclude", "blue"),
            "避开海蓝色的字": ("exclude", "blue"),
            "排除赤红色的字": ("exclude", "red"),
        }
        for rule, expected in cases.items():
            self.assertEqual(fullme.parse_color_rule(hint(rule)), expected, rule)
        self.assertIsNone(fullme.parse_color_rule("请输入你看到的图片上的内容。"))

    def test_request_carries_include_blue_rule(self):
        body = fullme.build_request_body([JPG], mud_hint=MUD_ISSUE)
        text = body["contents"][0]["parts"][0]["text"]
        self.assertIn("COLOUR RULE", text)
        self.assertIn("ONLY the Chinese characters drawn in BLUE", text)


class FakeBot:
    def __init__(self, replies):
        self.replies = list(replies)
        self.sent = []
        self.notes = []

    def send(self, cmd, wait=5.0, **kw):
        self.sent.append(cmd)
        return self.replies.pop(0) if self.replies else ""

    def note(self, msg):
        self.notes.append(msg)


class RetryDownloadTests(unittest.TestCase):
    def setUp(self):
        self.debug = tempfile.mkdtemp()

    def groups(self):
        return sorted(os.listdir(self.debug))

    def run_solve(self, fetch_script, answers, replies):
        calls = {"fetch": 0, "seen": []}
        answers = list(answers)

        def fetcher(url, frames=3):
            step = fetch_script[calls["fetch"]]
            calls["fetch"] += 1
            if isinstance(step, Exception):
                raise step
            return step

        def recognizer(images, **kw):
            calls["seen"].append(list(images))
            return answers.pop(0)

        bot = FakeBot(replies)
        ok = fullme.solve_fullme(bot, fetcher=fetcher, recognizer=recognizer, api_key="K",
                                 debug_dir=self.debug)
        return ok, bot, calls

    def test_third_attempt_reuses_frames_when_redownload_has_no_image(self):
        # 10:45 case: attempts 1-2 download frames, attempt 3 page has no image.
        err = fullme.FullmeError("captcha image not found in page (expired?)")
        ok, bot, calls = self.run_solve(
            [([JPG, JPG2], "page"), ([JPG], "page"), err],
            ["不知一副", "原实", "答案"],
            [MUD_ISSUE, WRONG, WRONG, SUCCESS])
        self.assertTrue(ok)
        self.assertEqual(bot.sent, ["fullme", "fullme 不知一副", "fullme 原实", "fullme 答案"])
        self.assertEqual(calls["seen"][2], [JPG, JPG2])
        self.assertTrue(any("reusing" in n for n in bot.notes))
        self.assertEqual(self.groups(), [])  # success: nothing saved

    def test_third_attempt_reuses_frames_when_redownload_returns_empty(self):
        ok, bot, calls = self.run_solve(
            [([JPG], "page"), ([JPG2], "page"), ([], "")],
            ["甲乙", "丙丁", "戊己"],
            [MUD_ISSUE, WRONG, WRONG, SUCCESS])
        self.assertTrue(ok)
        self.assertEqual(calls["seen"][2], [JPG, JPG2])

    def test_failed_third_attempt_saves_all_downloaded_frames(self):
        err = fullme.FullmeError("captcha image not found in page (expired?)")
        ok, bot, calls = self.run_solve(
            [([JPG], "page"), ([JPG2], "page"), err],
            ["甲乙", "丙丁", "戊己"],
            [MUD_ISSUE, WRONG, WRONG, WRONG])
        self.assertFalse(ok)
        self.assertEqual(fullme.solve_fullme.last_status, "failed")
        groups = self.groups()
        self.assertEqual(len(groups), 1)
        files = sorted(os.listdir(os.path.join(self.debug, groups[0])))
        self.assertEqual([f for f in files if f.startswith("frame_")], ["frame_1.jpg", "frame_2.jpg"])
        with open(os.path.join(self.debug, groups[0], "hints.txt"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("没去除蓝色", text)
        self.assertIn("甲乙、丙丁、戊己", text)
        self.assertNotIn("filename=123", text)

    def test_first_download_failure_still_fetch_error(self):
        err = fullme.FullmeError("captcha image not found in page (expired?)")
        ok, bot, calls = self.run_solve([err], [], [MUD_ISSUE])
        self.assertFalse(ok)
        self.assertEqual(fullme.solve_fullme.last_status, "fetch_error")
        self.assertEqual(bot.sent, ["fullme"])
        self.assertEqual(self.groups(), [])  # nothing downloaded: nothing to save

    def test_successful_redownload_still_uses_fresh_frames(self):
        ok, bot, calls = self.run_solve(
            [([JPG], "page"), ([JPG2], "page")],
            ["甲乙", "丙丁"],
            [MUD_ISSUE, WRONG, SUCCESS])
        self.assertTrue(ok)
        self.assertEqual(calls["seen"], [[JPG], [JPG2]])
        self.assertFalse(any("reusing" in n for n in bot.notes))


if __name__ == "__main__":
    unittest.main()
