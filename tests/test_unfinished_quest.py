"""Offline tests: a quest still held at loop start is continued, not cancelled."""
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import menpai.wudang.wdq as wdq  # noqa: E402
from test_xiake import make_q  # noqa: E402

HELD = "你向冲虚道长打听有关『quest』的消息。\n冲虚道长说道：「道兄还有任务在身，请完成以后再领新任务。」\n> \n"
XIAKE_DESC = ("你向冲虚道长打听有关『success』的消息。\n"
              "冲虚道长说道：「你的侠客任务需要你到双井子村帮崔老汉解决麻烦。」\n> \n")
SONG_DESC = ("你向冲虚道长打听有关『success』的消息。\n"
             "冲虚道长说道：「你的诵经任务需要你在十方堂诵唱庄子·杂篇「下卷」的庄子·杂篇·让王(29)\n"
             "。」\n> \n")
NEW_ZHENFA = ("你向冲虚道长打听有关『quest』的消息。\n"
              "冲虚道长说道：「武当派以真武七截阵闻名天下，每个拜入武当的入门弟子都需要学习阵法演练（zhenfa），\n"
              "我们就从最简单的五行阵开始吧。」\n> \n")


class UnfinishedQuestTests(unittest.TestCase):
    def _q(self, inv="麻绳(Ma sheng)"):
        q = make_q()
        q.sent = []
        q.cancelled = []
        q.send = lambda cmd, **kw: (q.sent.append(cmd), inv)[1]
        q.where = lambda: "十方堂"
        q.to_shifang = lambda *a, **k: True
        q.cancel = lambda why="": q.cancelled.append(why) or ""
        q.held_books = lambda: []
        q.inventory = lambda: inv
        q.return_books = lambda: None
        q.supply = lambda: None
        return q

    def _run_loop(self, q, replies):
        replies = list(replies)

        def ask():
            if replies:
                return replies.pop(0)
            raise StopLoop()
        q.ask_quest = ask
        with patch.object(wdq, "log"), patch.object(wdq, "periodic_fullme", lambda bot: False), \
                patch.object(wdq.time, "sleep", lambda s: None):
            try:
                q.loop(0.05)
            except StopLoop:
                pass

    def test_held_xiake_is_resumed_not_cancelled(self):
        q = self._q()
        q.ask_held_quest = lambda: XIAKE_DESC
        calls = []
        q.do_xiake = lambda: calls.append("do_xiake") or True
        self._run_loop(q, [HELD])
        self.assertEqual(calls, ["do_xiake"])
        self.assertEqual(q.cancelled, [])

    def test_held_xiake_with_bracelet_delivers_instead_of_fighting(self):
        q = self._q(inv="银镯子(Yin zhuozi)  麻绳(Ma sheng)")
        q.ask_held_quest = lambda: XIAKE_DESC
        calls = []
        q.do_xiake = lambda: calls.append("do_xiake")
        q._deliver_xiake_bracelet = lambda: calls.append("deliver") or True
        self._run_loop(q, [HELD])
        self.assertEqual(calls, ["deliver"])
        self.assertEqual(q.cancelled, [])

    def test_held_songjing_is_continued_with_its_description(self):
        q = self._q()
        q.ask_held_quest = lambda: SONG_DESC
        seen = []
        q.do_songjing = lambda text: seen.append(text) or True
        self._run_loop(q, [HELD])
        self.assertEqual(len(seen), 1)
        self.assertIn("要在十方堂熟读典籍", seen[0])
        self.assertIn("诵唱庄子·杂篇「下卷」的庄子·杂篇·让王(29)", seen[0])
        self.assertEqual(q.cancelled, [])

    def test_unknown_held_quest_is_not_cancelled(self):
        q = self._q()
        q.ask_held_quest = lambda: "你向冲虚道长打听有关『success』的消息。\n？？？\n"
        self._run_loop(q, [HELD])
        self.assertEqual(q.cancelled, [])
        self.assertNotIn("ask chongxu about cancel", q.sent)

    def test_loop_source_has_no_unfinished_cancel(self):
        import inspect
        src = inspect.getsource(wdq.Q.loop)
        self.assertNotIn('cancel("unfinished")', src)
        self.assertIn("handle_unfinished_quest", src)

    def test_normal_dispatch_still_works_after_resume(self):
        q = self._q()
        q.ask_held_quest = lambda: XIAKE_DESC
        calls = []
        q.do_xiake = lambda: calls.append("xiake") or True
        q.do_zhenfa = lambda: calls.append("zhenfa") or True
        self._run_loop(q, [HELD, NEW_ZHENFA])
        self.assertEqual(calls, ["xiake", "zhenfa"])
        self.assertEqual(q.cancelled, [])


class SongjingHeldDescTests(unittest.TestCase):
    def test_convert(self):
        text = wdq.songjing_text_from_held_desc(SONG_DESC)
        self.assertIn("要在十方堂熟读典籍", text)
        self.assertRegex(text, r"诵唱(\S+?)的(\S+?)\((\d+)\)")

    def test_daode(self):
        text = wdq.songjing_text_from_held_desc("你的诵经任务需要你在紫霄殿诵唱道德经「上卷」的第二十三章。")
        self.assertTrue(wdq.DAODE_QUEST_RE.search(text))

    def test_unparseable(self):
        self.assertIsNone(wdq.songjing_text_from_held_desc("nothing"))


class QuestLogIsolationTests(unittest.TestCase):
    def test_unittest_does_not_write_live_quest_log(self):
        self.assertNotEqual(os.path.abspath(wdq.quest_log_path()), os.path.abspath(wdq.QLOG))
        self.assertTrue(wdq.quest_log_path().startswith(tempfile.gettempdir()))

    def test_env_override(self):
        with patch.dict(os.environ, {"OPENXKX_QUEST_LOG": "/tmp/x-custom-quest.log"}):
            self.assertEqual(wdq.quest_log_path(), "/tmp/x-custom-quest.log")


class StopLoop(Exception):
    pass


if __name__ == "__main__":
    unittest.main()
