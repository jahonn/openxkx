"""Unit tests for common/combat.py."""
import unittest
from unittest.mock import patch

from common.combat import (
    CombatConfig,
    CombatEngine,
    OUTCOME_MISSING_TARGET,
    OUTCOME_MULTI_AGGRO,
    OUTCOME_RETREAT,
    OUTCOME_TIMEOUT,
    OUTCOME_UNCONSCIOUS,
    OUTCOME_VICTORY,
    PerformSpec,
    compute_safe_jiali,
    count_aggro_lines,
    detect_flee_trigger,
    detect_target_killed,
    detect_unconscious,
    has_wielded_weapon,
    parse_combat_qi_pct,
    parse_qishi,
    wudang_sword_config,
)


class FakeBot:
    def __init__(self, hp_seq=None, wait_seq=None, send_map=None):
        self.hp_seq = list(hp_seq or [])
        self.wait_seq = list(wait_seq or [])
        self.send_map = dict(send_map or {})
        self.sent = []
        self.awake_waited = False

    def send(self, cmd, **kw):
        self.sent.append(cmd)
        if cmd in self.send_map:
            v = self.send_map[cmd]
            return v(cmd) if callable(v) else v
        return ""

    def hpbrief(self):
        if len(self.hp_seq) > 1:
            return self.hp_seq.pop(0)
        return self.hp_seq[0] if self.hp_seq else {
            "max_qi": 400, "eff_qi": 400, "qi": 400,
            "max_jing": 210, "eff_jing": 210, "jing": 210,
            "max_neili": 608, "neili": 550,
        }

    def wait_output(self, wait=1.0, quiet=0.3):
        if self.wait_seq:
            return self.wait_seq.pop(0)
        return ""

    def ensure_online(self):
        return True

    def is_unconscious(self):
        return True

    def wait_until_awake(self):
        self.awake_waited = True


class CombatParserTests(unittest.TestCase):
    def test_parse_combat_qi_pct(self):
        text = (
            "( 你气喘嘘嘘 )『沈青岚(damage:+45 气血:78%/100%)』\n"
            "( 你受伤不轻 )『沈青岚(damage:+113 wound:+50 气血:46%/86%)』\n"
        )
        self.assertEqual(parse_combat_qi_pct(text, "沈青岚"), 46)
        self.assertIsNone(parse_combat_qi_pct(text, "路人甲"))

    def test_detect_target_killed(self):
        self.assertTrue(detect_target_killed("你消灭了武当山周围无恶不作的土匪！", "沈青岚的土匪头"))
        self.assertTrue(detect_target_killed("沈青岚的土匪头死了。", "沈青岚的土匪头"))
        self.assertFalse(detect_target_killed("路人甲死了。", "沈青岚的土匪头"))

    def test_detect_unconscious_and_flee(self):
        self.assertTrue(detect_unconscious("你眼前一黑，晕倒在地。"))
        self.assertTrue(detect_unconscious("太极真意阁 -"))
        self.assertTrue(detect_flee_trigger("你逃跑失败。"))
        self.assertTrue(detect_flee_trigger("山寨 -\n", room_hints=("山寨 -",)))
        self.assertFalse(detect_flee_trigger("你一剑刺向土匪头。"))

    def test_count_aggro_lines(self):
        text = (
            "看起来沈青岚的土匪头想杀死你！\n"
            "看起来沈青岚的土匪头想杀死你！\n"
        )
        self.assertEqual(count_aggro_lines(text), 2)

    def test_has_wielded_weapon(self):
        self.assertFalse(has_wielded_weapon("[主兵] --"))
        self.assertTrue(has_wielded_weapon("[主兵] 竹剑(Zhu jian)"))

    def test_compute_safe_jiali(self):
        self.assertEqual(compute_safe_jiali(300, 300), 0)
        self.assertEqual(compute_safe_jiali(608, 200), 0)
        self.assertEqual(compute_safe_jiali(608, 550, cap=25), 24)
        self.assertEqual(compute_safe_jiali(1000, 900, cap=25), 25)


class CombatEngineTests(unittest.TestCase):
    def test_prepare_sets_wimpy_jiali_weapon_and_powerup(self):
        bot = FakeBot(
            hp_seq=[{"max_qi": 364, "eff_qi": 364, "qi": 364, "max_neili": 608, "neili": 580}],
            send_map={
                "i": "[主兵] 竹剑(Zhu jian)",
                "yun powerup": "你气沉丹田，运用太极神功来提升自己的战斗力。",
            },
        )
        eng = CombatEngine(bot, wudang_sword_config(wimpy=60, jiali_cap=25))
        self.assertTrue(eng.prepare(apply_buffs=True))
        self.assertIn("wimpy 60", bot.sent)
        self.assertIn("jiali 24", bot.sent)
        self.assertIn("yun powerup", bot.sent)

    def test_engage_uses_perform_and_recover_until_victory(self):
        bot = FakeBot(
            hp_seq=[
                {"max_qi": 400, "eff_qi": 400, "qi": 320, "max_jing": 210, "eff_jing": 210, "jing": 210, "max_neili": 608, "neili": 520},
                {"max_qi": 400, "eff_qi": 400, "qi": 390, "max_jing": 210, "eff_jing": 210, "jing": 210, "max_neili": 608, "neili": 480},
            ],
            wait_seq=[
                "土匪头对你刺来一剑。你在攻击中不断积蓄攻势。(气势：8%)",
                "土匪头招架不住。",
                "沈青岚的土匪头死了。",
            ],
        )
        cfg = wudang_sword_config(retreat_qi_pct=0.60)
        eng = CombatEngine(bot, cfg)
        res = eng.engage("qinglanxu's tufeitou", char_name="沈青岚", target_name="沈青岚的土匪头")
        self.assertEqual(res.outcome, OUTCOME_VICTORY)
        self.assertIn("kill qinglanxu's tufeitou", bot.sent)
        self.assertIn("yun recover", bot.sent)
        self.assertTrue(any(c.startswith("perform taiji-jian.") for c in bot.sent))
        self.assertGreaterEqual(res.performs_used, 1)
        self.assertGreaterEqual(res.recovers_used, 1)

    def test_engage_retreats_on_multi_aggro(self):
        bot = FakeBot(
            wait_seq=[
                "看起来沈青岚的土匪头想杀死你！\n看起来沈青岚的土匪头想杀死你！\n",
            ]
        )
        retreated = []
        eng = CombatEngine(bot, wudang_sword_config())
        res = eng.engage(
            "qinglanxu's tufeitou",
            char_name="沈青岚",
            target_name="沈青岚的土匪头",
            on_retreat=lambda: retreated.append(True),
        )
        self.assertEqual(res.outcome, OUTCOME_MULTI_AGGRO)
        self.assertTrue(retreated)

    def test_engage_handles_unconscious_and_waits_awake(self):
        bot = FakeBot(wait_seq=["你的眼前一黑，接著什么也不知道了。"])
        eng = CombatEngine(bot, wudang_sword_config())
        res = eng.engage("qinglanxu's tufeitou", char_name="沈青岚")
        self.assertEqual(res.outcome, OUTCOME_UNCONSCIOUS)
        self.assertTrue(bot.awake_waited)

    def test_engage_throttles_jiali_when_neili_low(self):
        bot = FakeBot(
            hp_seq=[
                {"max_qi": 400, "eff_qi": 400, "qi": 380, "max_jing": 210, "eff_jing": 210, "jing": 210, "max_neili": 608, "neili": 180},
            ],
            wait_seq=[
                "你一剑刺去。",
                "土匪头死了。",
            ],
        )
        eng = CombatEngine(bot, wudang_sword_config())
        eng._active_jiali = 24
        res = eng.engage("tufei", target_name="土匪头")
        self.assertEqual(res.outcome, OUTCOME_VICTORY)
        self.assertIn("jiali 0", bot.sent)

    def test_engage_missing_target(self):
        bot = FakeBot(send_map={"kill ghost": "这里没有这个人。"})
        eng = CombatEngine(bot, wudang_sword_config())
        res = eng.engage("ghost")
        self.assertEqual(res.outcome, OUTCOME_MISSING_TARGET)


class CombatVitalsAndQishiTests(unittest.TestCase):
    def test_parse_qishi(self):
        self.assertEqual(parse_qishi("你在攻击中不断积蓄攻势。(气势：8%)"), 8)
        self.assertEqual(parse_qishi("你蓄势不足，目前只积累了4%气势。"), 4)
        self.assertIsNone(parse_qishi("普通一剑"))

    def test_prepare_retries_throttled_hpbrief_instead_of_zeroing_jiali(self):
        bot = FakeBot(
            hp_seq=[
                {},
                {"max_qi": 364, "eff_qi": 364, "qi": 364, "max_neili": 612, "neili": 1024},
            ],
            send_map={"i": "[主兵] 竹剑(Zhu jian)"},
        )
        eng = CombatEngine(bot, wudang_sword_config(wimpy=65, jiali_cap=25))
        with patch("common.combat.time.sleep", lambda s: None):
            eng.prepare(apply_buffs=True)
        self.assertIn("jiali 24", bot.sent)
        self.assertNotIn("jiali 0", bot.sent)
        self.assertIn("yun powerup", bot.sent)

    def test_perform_waits_for_qishi_and_is_not_starved_by_recover(self):
        bot = FakeBot(
            hp_seq=[{"max_qi": 364, "eff_qi": 364, "qi": 250, "max_jing": 210, "eff_jing": 210, "jing": 210, "max_neili": 612, "neili": 900}],
            wait_seq=[
                "你在攻击中不断积蓄攻势。(气势：4%)",
                "你在攻击中不断积蓄攻势。(气势：8%)",
                "沈青岚的土匪头死了。",
            ],
        )
        eng = CombatEngine(bot, wudang_sword_config(retreat_qi_pct=0.5))
        res = eng.engage("qinglanxu's tufeitou", char_name="沈青岚", target_name="沈青岚的土匪头")
        self.assertEqual(res.outcome, OUTCOME_VICTORY)
        self.assertIn("perform taiji-jian.chan", bot.sent)



if __name__ == "__main__":
    unittest.main()
