import unittest
from unittest.mock import MagicMock, patch

from menpai.wudang import wdq


class QuestReplyDispatchTests(unittest.TestCase):
    def test_classify_quest_with_low_activity_fullme_notice(self):
        reply = (
            "你向冲虚道长打听有关『quest』的消息。\n"
            "冲虚道长说道：「武当派以真武七截阵闻名天下，每个拜入武当的入门弟子都需要学习阵法演练（zhenfa），\n"
            "我们就从最简单的五行阵开始吧，旁边小校场上有教习教大家怎么行走五行阵。」\n"
            "> 请注意，你的活跃度已经偏低。exp 5M以前，你可以使用fullme每15分钟补满全部状态，double内力。\n"
            "5M后长时间不使用fullme，会被系统判定为机器人。"
        )
        self.assertEqual(wdq.classify_quest_reply(reply), "zhenfa")

    def test_classify_pure_fullme_block_is_none(self):
        reply = (
            "你向冲虚道长打听有关『quest』的消息。\n"
            "冲虚道长说道：「我看你是机器人吧，先 fullme 验证一下。」"
        )
        self.assertIsNone(wdq.classify_quest_reply(reply))

    def test_loop_executes_quest_after_fullme_notice_instead_of_cancelling(self):
        q = object.__new__(wdq.Q)
        q.fullme_block = False
        q.stats = {"zhenfa": 0, "caiqi": 0, "liandan": 0, "songjing": 0, "cancel": 0}
        q._last_supply = 1e18
        q.to_shifang = MagicMock()
        q.held_books = MagicMock(return_value=[])
        q.supply = MagicMock()
        q.cancel = MagicMock()
        q.do_zhenfa = MagicMock()
        q.handle_fullme_block = MagicMock(return_value=True)
        q.bot = MagicMock()
        q.bot.hpbrief.return_value = {"exp": 27084, "pot": 7613, "max_neili": 153}

        reply = (
            "你向冲虚道长打听有关『quest』的消息。\n"
            "冲虚道长说道：「武当派以真武七截阵闻名天下，每个拜入武当的入门弟子都需要学习阵法演练（zhenfa）。」\n"
            "> 请注意，你的活跃度已经偏低。exp 5M以前，你可以使用fullme每15分钟补满全部状态，double内力。"
        )
        q.ask_quest = MagicMock(return_value=reply)

        # Advance time after first quest so loop exits cleanly after 1 iteration
        times = [1000.0, 1000.1, 2000.0]
        def fake_time():
            return times.pop(0) if len(times) > 1 else times[0]

        with patch.object(wdq.time, "monotonic", side_effect=fake_time), \
             patch.object(wdq.time, "sleep"), \
             patch.object(wdq, "periodic_fullme") as periodic, \
             patch.object(wdq, "log"):
            q.loop(minutes=1.0)

        periodic.assert_called()  # between-quest safe point ran before asking
        q.handle_fullme_block.assert_called_once()
        q.do_zhenfa.assert_called_once()
        q.cancel.assert_not_called()

    def test_loop_reasks_when_chongxu_blocks_without_assigning_quest(self):
        q = object.__new__(wdq.Q)
        q.fullme_block = False
        q.stats = {"zhenfa": 0, "caiqi": 0, "liandan": 0, "songjing": 0, "cancel": 0}
        q._last_supply = 1e18
        q.to_shifang = MagicMock()
        q.held_books = MagicMock(return_value=[])
        q.supply = MagicMock()
        q.cancel = MagicMock()
        q.do_liandan = MagicMock()
        q.handle_fullme_block = MagicMock(return_value=True)
        q.bot = MagicMock()
        q.bot.hpbrief.return_value = {"exp": 27084, "pot": 7613, "max_neili": 153}

        replies = [
            "冲虚道长说道：「我看你是机器人，请先 fullme。」",
            "冲虚道长说道：「你去帮俞岱岩看看炼丹炉火吧。」",
        ]
        q.ask_quest = MagicMock(side_effect=replies)

        times = [1000.0, 1000.1, 1000.2, 2000.0]
        def fake_time():
            return times.pop(0) if len(times) > 1 else times[0]

        with patch.object(wdq.time, "monotonic", side_effect=fake_time), \
             patch.object(wdq.time, "sleep"), \
             patch.object(wdq, "periodic_fullme") as periodic, \
             patch.object(wdq, "log"):
            q.loop(minutes=1.0)

        q.handle_fullme_block.assert_called_once()
        q.do_liandan.assert_called_once()
        q.cancel.assert_not_called()


    def test_send_ignores_other_player_fullme_chatter(self):
        q = object.__new__(wdq.Q)
        q.fullme_block = False
        q.bot = MagicMock()
        q.bot.send.return_value = (
            "十方堂 - ★\n"
            "> 徐师傅向冲虚道长打听有关『quest』的消息。\n"
            "冲虚道长说道：「你已经很长时间没有fullme了，我看你是机器人吧！」\n"
        )
        q.send("look")
        self.assertFalse(q.fullme_block)

    def test_ask_quest_strips_other_player_fullme_block_before_and_after(self):
        q = object.__new__(wdq.Q)
        q.fullme_block = False
        q.bot = MagicMock()
        q.bot.send.return_value = (
            "徐师傅向冲虚道长打听有关『quest』的消息。\n"
            "冲虚道长说道：「你已经很长时间没有fullme了，我看你是机器人吧！」\n"
            "你向冲虚道长打听有关『quest』的消息。\n"
            "冲虚道长说道：「武当三侠最近迷上了炼丹，需要一个道童帮他看守丹炉。」\n"
            "澜沧向冲虚道长打听有关『quest』的消息。\n"
            "冲虚道长说道：「你已经很长时间没有fullme了，我看你是机器人吧！」\n"
        )
        out = q.ask_quest()
        self.assertNotIn("fullme", out)
        self.assertNotIn("机器人", out)
        self.assertEqual(wdq.classify_quest_reply(out), "liandan")


if __name__ == "__main__":
    unittest.main()
