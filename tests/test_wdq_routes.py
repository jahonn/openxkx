import json
import pathlib
import sys
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "menpai" / "wudang"))
import wdq  # noqa: E402


class FakeMoveBot:
    def __init__(self, responses):
        self.responses = list(responses)
        self.sent = []

    def send(self, cmd, wait=3.0, quiet=0.5, until=None):
        self.sent.append(cmd)
        if not self.responses:
            return ""
        return self.responses.pop(0)

    def ensure_online(self):
        return True


class WdqRouteAndMoveTests(unittest.TestCase):
    def test_fuzhenguan_and_taoyuan_routes_match_wudang_map_shibapan(self):
        data = json.loads((ROOT / "common" / "maps" / "wudang.json").read_text(encoding="utf-8"))
        rooms = {r["id"]: r for r in data["rooms"]}

        # Walk the full 复真观 route on wudang.json starting from 十方堂
        cur = "wd.shifangtang"
        for cmd, expected_name in wdq.Q.SAFE_CHANT_PLACES["复真观"]:
            links = {lk["cmd"]: lk["to"] for lk in rooms[cur]["links"]}
            self.assertIn(cmd, links, f"cmd {cmd!r} missing from {cur} ({rooms[cur]['name']})")
            cur = links[cmd]
            self.assertIn(expected_name, rooms[cur]["name"])
        self.assertEqual(cur, "wd.fuzhenguan")

        # Verify 桃园木门's 十八盘 descent prefix matches 复真观 through 太子坡
        self.assertEqual(
            wdq.Q.SAFE_CHANT_PLACES["桃园木门"][:11],
            wdq.Q.SAFE_CHANT_PLACES["复真观"][:11],
        )

    def test_mv_retries_on_shibapan_busy_instead_of_false_success(self):
        busy_reply = "武当十八盘石阶陡峭如天梯，夹道乱石纵横，每迈一步都得稳住身形，压根快不起来。\n> "
        arrived_reply = (
            "上十八盘 - \n"
            "    一条由青石铺就的古栈道盘桓向上。\n"
            "    这里明显的方向有 south 和 southeastdown。\n> "
        )
        bot = FakeMoveBot([busy_reply, arrived_reply])
        q = wdq.Q.__new__(wdq.Q); q.bot = bot; q.room = None; q.tail = ""; q.fullme_block = False
        with patch.object(wdq.time, "sleep"):
            ok = q.mv("n", "上十八盘")
        self.assertTrue(ok)
        self.assertEqual(bot.sent, ["n", "n"])
        self.assertEqual(q.room, "上十八盘")

    def test_go_chant_place_fuzhenguan_shortcuts_from_library_floor(self):
        bot = FakeMoveBot([])
        q = wdq.Q.__new__(wdq.Q); q.bot = bot; q.room = None; q.tail = ""; q.fullme_block = False
        floors = ["复真观二层", "复真观"]
        q.where = lambda: floors[0]
        moved = []

        def fake_mv(d, expect=None, retries=2):
            moved.append(d)
            if d == "down" and len(floors) > 1:
                floors.pop(0)
            return True

        q.mv = fake_mv
        q.permit_xiashan = lambda: (_ for _ in ()).throw(AssertionError("should not hike back to 十方堂"))
        self.assertTrue(q.go_chant_place("复真观"))
        self.assertEqual(moved, ["down"])


    def test_to_shifang_recovers_from_longquanguan(self):
        # 龙泉观 -e-> 石阶(nd,w,se) -se-> 剑河桥 -w-> 上十八盘(e,nwu) -nwu-> 上十八盘(s,sed) -s-> 十方堂
        looks = [
            ("龙泉观", "east", ""),
            ("石阶", "northdown、west 和 southeast", ""),
            ("石阶", "northdown、west 和 southeast", ""),
            ("剑河桥", "northwest 和 west", ""),
            ("上十八盘", "east 和 northwestup", ""),
            ("上十八盘", "east 和 northwestup", ""),
            ("十方堂", "north 和 southdown", ""),
        ]
        moved = []
        q = wdq.Q.__new__(wdq.Q)
        q.look = lambda: looks.pop(0)
        q.mv = lambda d, expect=None: (moved.append(d), True)[1]
        self.assertTrue(q.to_shifang())
        self.assertEqual(moved, ["e", "se", "w", "nwu"])

    def test_acquire_loop_lock_blocks_second_holder(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            lp = str(pathlib.Path(td) / "wdq.lock")
            fh1 = wdq.acquire_loop_lock(lp)
            self.assertIsNotNone(fh1)
            try:
                fh2 = wdq.acquire_loop_lock(lp)
                self.assertIsNone(fh2)
            finally:
                fh1.close()
            fh3 = wdq.acquire_loop_lock(lp)
            self.assertIsNotNone(fh3)
            fh3.close()


if __name__ == "__main__":
    unittest.main()
