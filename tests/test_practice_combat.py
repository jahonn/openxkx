"""Unit tests for menpai.wudang.practice_combat."""
import unittest
from unittest.mock import patch

from menpai.wudang import practice_combat as pc


def _sample_skills(**overrides):
    sk = {
        "sword": 75.52,
        "taiji-jian": 60.02,
        "parry": 70.43,
        "dodge": 66.82,
        "tiyunzong": 66.00,
        "force": 77.00,
        "taiji-shengong": 77.56,
        "cuff": 60.55,
        "taiji-quan": 60.00,
    }
    sk.update(overrides)
    return sk


class PracticeCombatTest(unittest.TestCase):
    def test_capped_skills_skip_lian(self):
        sk = _sample_skills()
        capped = {"cuff": True, "dodge": True}
        self.assertFalse(pc.can_lian_cuff(sk, capped))
        # taiji-jian (60.02) >= taiji-quan (60.00), so sword cannot lian even if uncapped
        self.assertFalse(pc.can_lian_sword(sk, capped))
        self.assertFalse(pc.can_lian_dodge(sk, capped))

    def test_all_practice_done_on_dazuo_cap(self):
        sk = _sample_skills()
        capped = {"cuff": True, "dodge": True}
        st = {"max_neili": 1150}
        self.assertFalse(pc.all_practice_done(sk, st, capped, target_nl=1200))
        capped["dazuo"] = True
        self.assertTrue(pc.all_practice_done(sk, st, capped, target_nl=1200))

    def test_all_practice_done_on_target_neili(self):
        sk = _sample_skills()
        capped = {"cuff": True, "dodge": True}
        st = {"max_neili": 1200}
        self.assertTrue(pc.all_practice_done(sk, st, capped, target_nl=1200))

    def test_dazuo_rounds_marks_cap_in_state(self):
        state = {}
        fake_st = {"qi": 300, "max_qi": 516, "neili": 1000, "max_neili": 1150}
        with patch.object(pc, "hp_state", return_value=fake_st), \
             patch.object(pc, "dazuo_once", return_value="你的内力修为似乎已经达到了瓶颈。"):
            pc.dazuo_rounds(object(), 3, target=1200, state=state)
        self.assertTrue(state.get("capped", {}).get("dazuo"))


if __name__ == "__main__":
    unittest.main()
