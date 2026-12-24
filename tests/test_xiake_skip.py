"""Offline tests: 侠客 quests are recognised and cancelled, never fought."""
import inspect
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import menpai.wudang.wdq as wdq  # noqa: E402


class XiakeTest(unittest.TestCase):
    def test_classify(self):
        reply = "冲虚道长说道：「山下双井子村的崔老汉似乎有点麻烦，你现在下山一趟帮他解决麻烦。」"
        self.assertEqual(wdq.classify_quest_reply(reply), "xiake")

    def test_xiake_branch_cancels_without_combat(self):
        src = inspect.getsource(wdq.Q.loop)
        start = src.index('qtype == "xiake"')
        branch = src[start:src.index("else:", start)]
        self.assertIn("self.cancel(", branch)
        code = "\n".join(l for l in branch.splitlines() if not l.strip().startswith("#"))
        for cmd in ("kill", "fight", "kun ", "hit"):
            self.assertNotIn(cmd, code)


if __name__ == "__main__":
    unittest.main()
