"""Offline tests: the Wudang quest loop does fullme periodically between quests."""
import os
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from menpai.wudang import wdq
from menpai.wudang import train_wudang as tw
from common import fullme


class FakeBot:
    asleep = False


def write_log(text):
    with open(tw.SESSION_LOG, "a", encoding="utf-8") as f:
        f.write(text)


class PeriodicBase(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self._saved = (tw.SESSION_LOG, tw.FULLME_STATE, dict(tw._fm), tw.log)
        tw.SESSION_LOG = os.path.join(self.d, "session.log")
        tw.FULLME_STATE = os.path.join(self.d, "fullme_train.state")
        tw._fm.update(offset=None, last_success=None, next_try=0.0, last_check=0.0, need=None, failures=0)
        write_log("")

    def tearDown(self):
        tw.SESSION_LOG, tw.FULLME_STATE, fm, tw.log = self._saved
        tw._fm.clear()
        tw._fm.update(fm)

    def save_state(self, ts):
        with open(tw.FULLME_STATE, "w", encoding="utf-8") as f:
            f.write(str(ts))


class HookTests(PeriodicBase):
    def test_due_after_period_solves_with_shared_solver(self):
        self.save_state(time.time() - 20 * 60)  # last success by the trainer, 20 min ago
        solver = MagicMock(return_value=True)
        with patch.object(wdq, "log"):
            self.assertTrue(wdq.periodic_fullme(FakeBot(), solver=solver))
        solver.assert_called_once()

    def test_not_due_within_period(self):
        self.save_state(time.time() - 5 * 60)
        solver = MagicMock(return_value=True)
        with patch.object(wdq, "log"):
            self.assertFalse(wdq.periodic_fullme(FakeBot(), solver=solver))
        solver.assert_not_called()

    def test_low_activity_notice_in_session_log_triggers_solve(self):
        self.save_state(time.time() - 5 * 60)
        write_log(">>> [2026-12-24 08:28:14] look\n请注意，你的活跃度已经偏低。exp 5M以前，你可以使用fullme每15分钟补满全部状态\n")
        solver = MagicMock(return_value=True)
        with patch.object(wdq, "log"):
            self.assertTrue(wdq.periodic_fullme(FakeBot(), solver=solver))
        solver.assert_called_once()

    def test_default_solver_is_common_fullme(self):
        self.save_state(time.time() - 20 * 60)
        with patch.object(wdq, "log"), patch.object(fullme, "solve_fullme", return_value=True) as sf:
            self.assertTrue(wdq.periodic_fullme(FakeBot()))
        sf.assert_called_once()

    def test_cooldown_backs_off_and_does_not_hammer(self):
        self.save_state(time.time() - 20 * 60)

        def cooldown(bot):
            fullme.solve_fullme.last_status = "cooldown"
            return False
        solver = MagicMock(side_effect=cooldown)
        with patch.object(wdq, "log"):
            self.assertFalse(wdq.periodic_fullme(FakeBot(), solver=solver))
            tw._fm["last_check"] = 0.0
            self.assertFalse(wdq.periodic_fullme(FakeBot(), solver=solver))
        self.assertEqual(solver.call_count, 1)
        self.assertGreater(tw._fm["next_try"], time.time() + 60)

    def test_failure_backs_off(self):
        self.save_state(time.time() - 20 * 60)

        def failed(bot):
            fullme.solve_fullme.last_status = "failed"
            return False
        solver = MagicMock(side_effect=failed)
        with patch.object(wdq, "log"):
            self.assertFalse(wdq.periodic_fullme(FakeBot(), solver=solver))
            self.assertFalse(wdq.periodic_fullme(FakeBot(), solver=solver))
        self.assertEqual(solver.call_count, 1)

    def test_solver_exception_never_escapes(self):
        self.save_state(time.time() - 20 * 60)
        solver = MagicMock(side_effect=RuntimeError("boom"))
        with patch.object(wdq, "log"):
            self.assertFalse(wdq.periodic_fullme(FakeBot(), solver=solver))

    def test_success_is_persisted_to_shared_state(self):
        self.save_state(time.time() - 20 * 60)
        with patch.object(wdq, "log"):
            wdq.periodic_fullme(FakeBot(), solver=MagicMock(return_value=True))
        with open(tw.FULLME_STATE, encoding="utf-8") as f:
            self.assertGreater(float(f.read()), time.time() - 60)

    def test_trainer_log_restored(self):
        before = tw.log
        with patch.object(wdq, "log"):
            wdq.periodic_fullme(FakeBot(), solver=MagicMock(return_value=True))
        self.assertIs(tw.log, before)


def make_loop_q(replies):
    q = object.__new__(wdq.Q)
    q.fullme_block = False
    q.stats = {"zhenfa": 0, "caiqi": 0, "liandan": 0, "songjing": 0, "cancel": 0}
    q._last_supply = 1e18
    q.to_shifang = MagicMock()
    q.held_books = MagicMock(return_value=[])
    q.supply = MagicMock()
    q.cancel = MagicMock()
    q.do_zhenfa = MagicMock()
    q.do_liandan = MagicMock()
    q.handle_fullme_block = MagicMock(return_value=True)
    q.bot = MagicMock()
    q.bot.hpbrief.return_value = {"exp": 31010, "pot": 3095, "max_neili": 158}
    q.ask_quest = MagicMock(side_effect=replies)
    return q


ZHENFA = "冲虚道长说道：「武当派以真武七截阵闻名天下，每个拜入武当的入门弟子都需要学习阵法演练（zhenfa）。」"


class LoopTests(PeriodicBase):
    def run_loop(self, q, periodic):
        times = [1000.0, 1000.1, 2000.0]

        def fake_time():
            return times.pop(0) if len(times) > 1 else times[0]
        with patch.object(wdq.time, "monotonic", side_effect=fake_time), \
             patch.object(wdq.time, "sleep"), \
             patch.object(wdq, "periodic_fullme", side_effect=periodic) as p, \
             patch.object(wdq, "log"):
            q.loop(minutes=1.0)
        return p

    def test_loop_runs_periodic_fullme_before_asking_quest(self):
        order = []
        q = make_loop_q([ZHENFA])
        q.ask_quest.side_effect = lambda: order.append("ask") or ZHENFA
        q.do_zhenfa.side_effect = lambda: order.append("zhenfa")
        self.run_loop(q, lambda bot: order.append("periodic"))
        self.assertEqual(order[:3], ["periodic", "ask", "zhenfa"])

    def test_quest_with_low_activity_notice_still_executed(self):
        reply = ZHENFA + "\n> 请注意，你的活跃度已经偏低。exp 5M以前，你可以使用fullme每15分钟补满全部状态"
        q = make_loop_q([reply])
        self.run_loop(q, lambda bot: False)
        q.handle_fullme_block.assert_called_once()
        q.do_zhenfa.assert_called_once()
        q.cancel.assert_not_called()

    def test_periodic_failure_does_not_stop_quests(self):
        q = make_loop_q(["冲虚道长说道：「你去帮俞岱岩看看炼丹炉火吧。」"])
        self.run_loop(q, lambda bot: False)
        q.do_liandan.assert_called_once()


if __name__ == "__main__":
    unittest.main()
