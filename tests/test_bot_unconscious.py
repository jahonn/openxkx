"""Offline tests: unconscious/rescued character waits to wake instead of restarting mud.py."""
import os
import sys
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from base.bot import Bot  # noqa: E402


class BotUnconsciousTests(unittest.TestCase):
    def _make_bot(self):
        b = Bot.__new__(Bot)
        b.auto_reconnect = True
        b.disconnected = False
        b.allow_speech = False
        b.asleep = False
        b.min_gap = 0.0
        b.quiet = 0.1
        b.last_send = 0.0
        b.notes = []
        b.note = lambda msg: b.notes.append(msg)
        return b

    def test_is_unconscious_true_after_ko_false_after_wakeup(self):
        b = self._make_bot()
        ko_log = (
            "你的眼前一黑，接著什么也不知道了....\n"
            "你气力耗尽，眼前一黑……师门弟子及时赶到，将你送入「太极真意阁」救治。\n"
        )
        self.assertTrue(b.is_unconscious(ko_log))
        awake_log = ko_log + "内力缓缓聚拢，四肢不再那么沉重无力。\n"
        self.assertFalse(b.is_unconscious(awake_log))
        room_log = ko_log + "太极真意阁 -\n这里明显的出口有 down。\n"
        self.assertFalse(b.is_unconscious(room_log))

    def test_send_waits_when_unconscious_instead_of_marking_link_dead(self):
        b = self._make_bot()
        b.pull = lambda: ""
        b._settle_late_reply = lambda: None
        b._raw_send = lambda cmd, secret=False: {"ok": True}
        b.wait_output = lambda *a, **kw: ""
        b.check_stall = lambda: False
        b.is_unconscious = lambda text=None: True
        waited = []
        b.wait_until_awake = lambda maxwait=90.0: (waited.append(True), True)[1]
        reconnected = []
        b.reconnect = lambda force=False: (reconnected.append(True), True)[1]

        b.send("look")
        self.assertTrue(waited)
        self.assertFalse(b.disconnected)
        self.assertEqual(reconnected, [])


    def test_wait_until_awake_exits_immediately_when_server_closes_socket(self):
        b = self._make_bot()
        b.daemon_alive = lambda: True
        b.connected = lambda: False
        b.probe_alive = lambda: False
        with patch("time.sleep") as mock_sleep:
            self.assertFalse(b.wait_until_awake(maxwait=120.0))
        mock_sleep.assert_not_called()
        self.assertTrue(any("connection closed while unconscious" in n for n in b.notes))


if __name__ == "__main__":
    unittest.main()
