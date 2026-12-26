"""Offline tests for colour-rule fullme captchas (e.g. 本次fullme请输入只含晚霞颜色的字)."""
import base64
import io
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from common import fullme

try:
    from PIL import Image
except Exception:  # pragma: no cover
    Image = None

PREFIX = "你过去24小时只休息了6小时，请注意劳逸结合，本次fullme请输入"


def hint(rule):
    return PREFIX + rule + "。\n请输入你看到的图片上的内容。\n"


def make_frame():
    """Pink background with a grid, one black, one blue and two red blocks, plus a red doodle."""
    im = Image.new("RGB", (120, 40), (240, 205, 201))  # pale pink background
    px = im.load()
    for x in range(0, 120, 20):
        for y in range(40):
            px[x, y] = (30, 30, 30)
    def block(x0, y0, x1, y1, color):
        for x in range(x0, x1):
            for y in range(y0, y1):
                px[x, y] = color
    block(8, 10, 18, 30, (10, 10, 10))       # black
    block(40, 10, 52, 30, (20, 20, 220))     # blue
    block(70, 10, 84, 30, (220, 30, 30))     # red
    block(100, 8, 112, 32, (200, 20, 20))    # red
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def decode(part):
    return Image.open(io.BytesIO(base64.b64decode(part["inline_data"]["data"]))).convert("RGB")


def dark_columns(im):
    px = im.load()
    cols = []
    for x in range(im.width):
        if any(max(px[x, y]) < 100 for y in range(im.height)):
            cols.append(x)
    return cols


class ColorRuleParseTests(unittest.TestCase):
    def test_observed_rules(self):
        cases = {
            "只包括大红色的字": ("include", "red"),
            "留下来蓝颜色的字": ("include", "blue"),
            "忽略纯黑色的字": ("exclude", "black"),
            "仅有大海颜色的字": ("include", "blue"),
            "不包括红色的字": ("exclude", "red"),
            "只留下黑色的字": ("include", "black"),
            "只含晚霞颜色的字": ("include", "red"),
            "不包括深墨色的字": ("exclude", "black"),
            "避开蓝颜色的字": ("exclude", "blue"),
            "排除black的字": ("exclude", "black"),
            "只含red的字": ("include", "red"),
            "不包括Blue的字": ("exclude", "blue"),
            "没去除green的字": ("include", "green"),
        }
        for rule, expected in cases.items():
            self.assertEqual(fullme.parse_color_rule(hint(rule)), expected, rule)

    def test_no_rule(self):
        self.assertIsNone(fullme.parse_color_rule(None))
        self.assertIsNone(fullme.parse_color_rule("请输入你看到的图片上的内容。如果感觉难以识别，可以刷新一下再看看。"))
        self.assertIsNone(fullme.parse_color_rule("本次fullme请输入中括号内的字。"))

    def test_dec25_and_extended_rules(self):
        cases = {
            # 2026-12-25 observed failures & passing dark-colour rule
            "包含有最常见字体颜色的字": ("include", "black"),
            "不保留与青相近颜色的字": ("exclude", "blue"),
            "没去掉炭黑色的字": ("include", "black"),
            "留下最暗颜色的字": ("include", "black"),
            # 2026-12-24 22:00 bug: 不包含 must be exclude, not include
            "不包含深墨色的字": ("exclude", "black"),
            "不包含乌黑色的字": ("exclude", "black"),
            "不包含与橙色相近颜色的字": ("exclude", "red"),
            # Extended exclude verbs
            "不保留夜幕色的字": ("exclude", "black"),
            "不取晴天颜色的字": ("exclude", "blue"),
            "不留清澈湖水色的字": ("exclude", "blue"),
            "不留鲜血色的字": ("exclude", "red"),
            "不算深墨色的字": ("exclude", "black"),
            "剔除深墨色的字": ("exclude", "black"),
            "除掉墨黑色的字": ("exclude", "black"),
            "没有天空色的字": ("exclude", "blue"),
            "没有激情颜色的字": ("exclude", "red"),
            "非暖色的字": ("exclude", "red"),
            "避开暖色的字": ("exclude", "red"),
            "避开绯红色的字": ("exclude", "red"),
            "略过激情颜色的字": ("exclude", "red"),
            # Extended include verbs & negated removals
            "保留与白色相对颜色的字": ("include", "black"),
            "保留兰色的字": ("include", "blue"),
            "包含有夕阳颜色的字": ("include", "red"),
            "包括有清澈湖水色的字": ("include", "blue"),
            "包括有湛蓝色的字": ("include", "blue"),
            "含有血色的字": ("include", "red"),
            "找出暗夜色的字": ("include", "black"),
            "包含有夜晚颜色的字": ("include", "black"),
            "挑出海水色的字": ("include", "blue"),
            "选出晴天颜色的字": ("include", "blue"),
            "有乌黑色的字": ("include", "black"),
            "有天空色的字": ("include", "blue"),
            "没除掉深墨色的字": ("include", "black"),
            "没除掉碧蓝色的字": ("include", "blue"),
            "没除掉鲜血色的字": ("include", "red"),
            "没去除夕阳颜色的字": ("include", "red"),
            "没去除暗夜色的字": ("include", "black"),
            # 2026-12-25 07:15-07:53 observed rules & symmetric include/exclude pairs
            "算上赤色的字": ("include", "red"),
            "是海水色的字": ("include", "blue"),
            "不留夜幕色的字": ("exclude", "black"),
            "保留朱红色的字": ("include", "red"),
            "不算赤色的字": ("exclude", "red"),
            "不是海水色的字": ("exclude", "blue"),
            "为深墨色的字": ("include", "black"),
            "不为深墨色的字": ("exclude", "black"),
            "取晴天颜色的字": ("include", "blue"),
            "留鲜血色的字": ("include", "red"),
            "要乌黑色的字": ("include", "black"),
            "含夕阳颜色的字": ("include", "red"),
            "计入蓝色的字": ("include", "blue"),
            "带有赤红色的字": ("include", "red"),
            "属于暖色的字": ("include", "red"),
            "不选蓝色的字": ("exclude", "blue"),
            "不带红色的字": ("exclude", "red"),
            # Extended English aliases
            "不保留cyan的字": ("exclude", "blue"),
            "只含orange的字": ("include", "red"),
            "排除crimson的字": ("exclude", "red"),
        }
        for rule, expected in cases.items():
            self.assertEqual(fullme.parse_color_rule(hint(rule)), expected, rule)

    def test_color_rule_text_guides_layout_and_noise(self):
        inc = fullme.color_rule_text(("include", "black"))
        exc = fullme.color_rule_text(("exclude", "blue"))
        self.assertIn("2 characters", inc)
        self.assertIn("4 characters", exc)
        self.assertIn("grid lines", inc)
        self.assertIn("pinyin", inc)

    def test_page_hint_fallback(self):
        self.assertEqual(fullme.parse_color_rule("", hint("只含晚霞颜色的字")), ("include", "red"))


@unittest.skipIf(Image is None, "Pillow not installed")
class ColorViewTests(unittest.TestCase):
    def setUp(self):
        self.frames = [make_frame()] * 4

    def parts(self, mud):
        return fullme.build_request_body(self.frames, mud_hint=mud)["contents"][0]["parts"]

    def test_plain_captcha_unchanged(self):
        parts = self.parts("请输入你看到的图片上的内容。")
        self.assertEqual(len(parts), 1 + 4)
        self.assertNotIn("COLOUR RULE", parts[0]["text"])

    def test_include_red_views(self):
        parts = self.parts(hint("只含晚霞颜色的字"))
        # text + 4 originals + 3 frames * (label + filtered + label + highlight)
        self.assertEqual(len(parts), 1 + 4 + 12)
        self.assertIn("COLOUR RULE", parts[0]["text"])
        self.assertIn("ONLY the Chinese characters drawn in RED", parts[0]["text"])
        self.assertIn("ONLY the RED ink kept", parts[5]["text"])
        kept = decode(parts[6])
        self.assertEqual(kept.size, (360, 120))
        cols = dark_columns(kept)
        # red blocks at x 70-84 and 100-112 (x3 scaled); black/blue blocks and grid removed
        self.assertTrue(cols)
        self.assertGreaterEqual(min(cols), 70 * 3 - 2)
        self.assertFalse(any(6 * 3 <= x <= 19 * 3 for x in cols))
        self.assertFalse(any(39 * 3 <= x <= 53 * 3 for x in cols))

    def test_exclude_black_views(self):
        parts = self.parts(hint("不包括深墨色的字"))
        self.assertIn("EXCEPT those drawn in BLACK", parts[0]["text"])
        self.assertIn("BLACK ink REMOVED", parts[5]["text"])
        kept = decode(parts[6])
        cols = dark_columns(kept)
        # blue and red blocks remain, the black block is removed
        self.assertTrue(any(40 * 3 <= x <= 52 * 3 for x in cols))
        self.assertTrue(any(70 * 3 <= x <= 84 * 3 for x in cols))
        self.assertFalse(any(8 * 3 <= x < 18 * 3 for x in cols))

    def test_undecodable_images_fall_back_to_instruction(self):
        body = fullme.build_request_body([b"not an image"], mud_hint=hint("仅有大海颜色的字"))
        parts = body["contents"][0]["parts"]
        self.assertEqual(len(parts), 2)
        self.assertIn("ONLY the Chinese characters drawn in BLUE", parts[0]["text"])


class SubmitLimitTests(unittest.TestCase):
    def test_default_allows_three_submissions(self):
        import inspect
        self.assertEqual(inspect.signature(fullme.solve_fullme).parameters["max_submit"].default, 3)


if __name__ == "__main__":
    unittest.main()
