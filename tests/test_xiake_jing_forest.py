"""Regression tests for the 2027-01-02 22:15 侠客 death in 小树林."""
import os
import sys
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import menpai.wudang.wdq as wdq  # noqa: E402
from common.combat import CombatEngine  # noqa: E402
from tests.test_xiake import FakeBot, make_q  # noqa: E402


def vitals(jing, eff_jing=None, max_jing=243):
    return {
        "max_qi": 621, "eff_qi": 621, "qi": 621,
        "max_jing": max_jing, "eff_jing": eff_jing if eff_jing is not None else jing, "jing": jing,
        "max_neili": 1655, "neili": 1600,
    }


class RecoverJingTests(unittest.TestCase):
    def test_low_jing_vs_max_jing_is_not_ready_even_when_jing_equals_eff_jing(self):
        # 22:14:01: jing 136/243 (56%) == eff_jing, qi full. wimpy 65 fled at once.
        bot = FakeBot(hpbrief_seq=[vitals(136)])
        eng = CombatEngine(bot, log_fn=lambda m: None)
        with patch("time.sleep", lambda s: None):
            ok = eng.recover(min_jing_pct=0.75, max_rounds=3)
        self.assertFalse(ok)

    def test_recovered_jing_is_ready(self):
        bot = FakeBot(hpbrief_seq=[vitals(220)])
        eng = CombatEngine(bot, log_fn=lambda m: None)
        self.assertTrue(eng.recover(min_jing_pct=0.75, max_rounds=3))

    def test_default_recover_ignores_jing_floor(self):
        bot = FakeBot(hpbrief_seq=[vitals(136)])
        eng = CombatEngine(bot, log_fn=lambda m: None)
        self.assertTrue(eng.recover(max_rounds=3))

    def test_xiake_recover_passes_jing_floor(self):
        q = make_q()
        seen = {}

        class Eng:
            def recover(self, **kw):
                seen.update(kw)
                return True
        q._combat_engine = lambda: Eng()
        self.assertTrue(q._recover_for_combat())
        self.assertEqual(seen.get("min_jing_pct"), q.XIAKE_MIN_JING_PCT)
        self.assertGreater(q.XIAKE_MIN_JING_PCT, q.XIAKE_WIMPY / 100)


class ForestBanditTests(unittest.TestCase):
    def test_leave_forest_fights_attacking_bandit_instead_of_walking(self):
        q = make_q()
        looks = iter([
            ("树丛", "south、northeast", "土匪(Tu fei) <战斗中>"),
            ("树丛", "south、northeast", ""),
            ("山寨", "west、south", ""),
        ])
        q.look = lambda: next(looks, ("山寨", "west", ""))
        q.where = lambda: "山寨"
        fought = []
        q._fight_forest_bandit = lambda: (fought.append(1), True)[1]
        sent = []
        q.send = lambda cmd, **kw: (sent.append(cmd), "")[1]
        q._mv_hostile_safe = lambda d, expect, **kw: False
        self.assertTrue(q._leave_forest())
        self.assertEqual(fought, [1])
        self.assertNotIn("north", sent)


if __name__ == "__main__":
    unittest.main()
