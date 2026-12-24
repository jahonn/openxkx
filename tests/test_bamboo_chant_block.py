"""Offline tests: 小园 / 小屋 / 竹林小院 stay skipped before borrowing, with an accurate reason.

Never touches the game connection.
"""
import inspect
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import menpai.wudang.wdq as wdq  # noqa: E402

BAMBOO = ("竹林小院", "小园", "小屋")


class BambooChantPlacesTest(unittest.TestCase):
    def test_bamboo_places_unreachable_not_safe(self):
        for room in BAMBOO:
            self.assertIn(room, wdq.Q.UNREACHABLE_CHANT_PLACES)
            self.assertNotIn(room, wdq.Q.SAFE_CHANT_PLACES)

    def test_reason_names_block_and_condition(self):
        for room in BAMBOO:
            why = wdq.Q.UNREACHABLE_CHANT_PLACES[room]
            self.assertIn("北侧门", why)
            self.assertIn("师祖正在静修", why)
            self.assertIn("张三丰", why)
            self.assertIn("道德>=100000", why)
            self.assertIn("门忠>=1000", why)
            self.assertNotIn("high skill", why)

    def test_skip_happens_before_borrowing(self):
        src = inspect.getsource(wdq.Q.do_songjing)
        skip = src.index("unreachable/unsafe")
        self.assertLess(skip, src.index("held_books()"))
        self.assertLess(skip, src.index("jie {book}"))
        # The unreachable branch returns through songjing_abort (cancel), no move west.
        branch = src[skip:src.index("held_books()")]
        self.assertIn("songjing_abort", branch)


if __name__ == "__main__":
    unittest.main()
