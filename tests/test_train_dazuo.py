import unittest
from menpai.wudang import train_wudang as tw


class _FakeBot:
    def __init__(self, chunks):
        self._chunks = list(chunks)

    def pull(self):
        return self._chunks.pop(0) if self._chunks else ""


class TrainDazuoTests(unittest.TestCase):
    def test_compute_dazuo_amt_respects_pkuxkx_ratio(self):
        # At qi=364, 349/338/334 fail on server; 331 is the max that passes.
        amt = tw.compute_dazuo_amt(qi=364, max_neili=300, neili=232)
        self.assertEqual(amt, 329)
        self.assertLessEqual((amt * 11) // 10, 364)

        # At qi=202, 187 failed on server.
        amt2 = tw.compute_dazuo_amt(qi=202, max_neili=300, neili=100)
        self.assertEqual(amt2, 182)
        self.assertLessEqual((amt2 * 11) // 10, 202)

    def test_compute_dazuo_amt_small_qi_and_need_bound(self):
        self.assertEqual(tw.compute_dazuo_amt(qi=43, max_neili=300, neili=478), 28)
        self.assertEqual(tw.compute_dazuo_amt(qi=364, max_neili=300, neili=550), 55)
        self.assertEqual(tw.compute_dazuo_amt(qi=24, max_neili=300, neili=100), 0)

    def test_wait_dazuo_done_exits_immediately_on_qi_too_low(self):
        bot = _FakeBot(["你现在的气太少了，无法产生内息运行全身经脉。\n"])
        out = tw.wait_dazuo_done(bot, timeout=10.0)
        self.assertIn("你现在的气太少了", out)


if __name__ == "__main__":
    unittest.main()
