import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

from menpai.wudang import sustain_practice as sp


class FullResupplyTest(unittest.TestCase):
    def setUp(self):
        p = patch.object(sp.os.path, "exists", return_value=False)
        p.start()
        self.addCleanup(p.stop)
        self.st = {"food": 119, "water": 119, "pot": 477}
        self.fullme = Mock(return_value=False)
        self.s = sp.Sustain(Mock(), sleep=Mock(), fullme_fn=self.fullme)
        self.s.guarded = True
        self.s.room = "kefang_sleep"
        self.s.hp = Mock(side_effect=lambda: dict(self.st))
        self.s.goto = Mock(side_effect=lambda r: setattr(self.s, "room", r))
        self.s.eat_carried = Mock(side_effect=lambda: self.change(food=318))
        self.s.drink_carried = Mock(side_effect=lambda: self.change(water=147))
        self.s.shanfang_food = Mock(side_effect=lambda: self.change(food=300))
        self.s.guiquan_drink = Mock(side_effect=lambda: self.change(water=320))
        self.s.shanfang_hulu = Mock(return_value=2)

    def change(self, **kw):
        self.st.update(kw)
        return dict(self.st) if any(k in ("food", "water") for k in kw) else False

    def run_supply(self):
        with redirect_stdout(io.StringIO()):
            return self.s.supply()

    def test_partial_carried_water_goes_to_spring(self):
        # 2027-01-03 03:51: carried water raised 119 to 147; the bot collected
        # two gourds but returned to the guest room still short of water.
        st = self.run_supply()
        self.s.guiquan_drink.assert_called_once()
        self.assertEqual(st["water"], 320)
        self.assertEqual(st["food"], 318)
        self.assertEqual(st["pot"], 477)
        self.assertEqual(self.s.room, "kefang_sleep")
        self.fullme.assert_not_called()

    def test_partial_carried_food_goes_to_kitchen(self):
        self.st["water"] = 210
        self.s.eat_carried.side_effect = lambda: self.change(food=152)
        st = self.run_supply()
        self.s.shanfang_food.assert_called_once()
        self.assertEqual(st["food"], 300)
        self.assertEqual(st["water"], 210)
        self.s.guiquan_drink.assert_not_called()

    def test_restocked_water_used_if_spring_does_not_refill(self):
        self.s.guiquan_drink.side_effect = lambda: dict(self.st)
        drinks = [147, 315]

        def drink():
            self.change(water=drinks.pop(0))
            return self.st["water"] == 315

        self.s.drink_carried.side_effect = drink
        st = self.run_supply()
        self.assertEqual(st["water"], 315)
        self.s.shanfang_hulu.assert_called_once()

    def test_partial_refill_retries_are_bounded(self):
        self.s.guiquan_drink.side_effect = lambda: dict(self.st)
        self.s.shanfang_hulu.return_value = 0
        st = self.run_supply()
        self.assertEqual(st["water"], 147)
        self.assertEqual(self.s.guiquan_drink.call_count, 1 + sp.SUPPLY_RETRIES)
        self.fullme.assert_not_called()
        self.s.sleep.assert_called_with(sp.SUPPLY_RETRY_WAIT)

    def test_normal_levels_do_not_trigger_refill(self):
        self.st.update(food=180, water=180)
        self.run_supply()
        self.s.eat_carried.assert_not_called()
        self.s.drink_carried.assert_not_called()
        self.s.goto.assert_not_called()

    def test_guarded_training_never_spends_potential(self):
        s = self.s
        s.cuff_blocked = s.sword_blocked = True
        s.last_skills = {"cuff": 60}
        s.wield = Mock()
        s.send = Mock()
        with redirect_stdout(io.StringIO()):
            s.after_both_blocked(dict(self.st))
            self.assertEqual(s.learn_cuff(dict(self.st)), "none")
            self.assertEqual(s.learn_sword(dict(self.st)), "none")
        s.send.assert_not_called()
        self.assertGreater(s.idle_until, 0)
        s.wield.assert_called()


if __name__ == "__main__":
    unittest.main()
