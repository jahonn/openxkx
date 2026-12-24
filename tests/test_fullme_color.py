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
