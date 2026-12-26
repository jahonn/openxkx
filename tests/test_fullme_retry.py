"""Offline tests for the fullme retry model chain (after a rejected answer)."""
import io
import json
import os
import socket
import sys
import tempfile
import unittest
import urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from common import fullme

JPG = b"\xff\xd8\xff\xe0" + b"jpegdata"
MUD_ISSUE = ("你的客户端不支持MXP,请直接打开链接查看图片。\n"
             "http://fullme.pkuxkx.net/robot.php?filename=123\n请输入你看到的图片上的内容。\n> \n")
SUCCESS = "你突然感到精神一振，浑身似乎又充满了力量！\n> \n"
WRONG = "好像什么都没有发生，但是又好像有什么事情做错了。再来一次试试！\n> \n"


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def reply(text):
    return Resp(json.dumps({"candidates": [{"content": {"parts": [{"text": text}]}}]}).encode())


def http_error(req, code, status):
    return urllib.error.HTTPError(req.full_url, code, status, {},
                                  io.BytesIO(json.dumps({"error": {"status": status}}).encode()))


class Recorder:
    """Fake opener: script is a list of reply texts or exceptions factories, keyed by call order."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def __call__(self, req, timeout=None):
        model = req.full_url.split("/models/", 1)[1].split(":", 1)[0]
        self.calls.append({"model": model, "timeout": timeout,
                           "body": json.loads(req.data.decode("utf-8"))})
        step = self.script.pop(0)
        if callable(step):
            raise step(req)
        return reply(step)

    @property
    def models(self):
        return [c["model"] for c in self.calls]

    def gen(self, i):
        return self.calls[i]["body"]["generationConfig"]


class RetryChainTests(unittest.TestCase):
    def setUp(self):
        self.saved = {k: os.environ.pop(k, None) for k in
                      ("GEMINI_API_KEY", "OPENXKX_GEMINI_MODEL", "GEMINI_RETRY_MODEL", "OPENXKX_DIR")}
        self.dir = tempfile.mkdtemp()
        os.environ["OPENXKX_DIR"] = self.dir  # ignore any real .env
        self.saved_debug_root = fullme.debug_root
        fullme.debug_root = lambda data_dir=None: os.path.join(self.dir, "captcha_debug")

    def tearDown(self):
        fullme.debug_root = self.saved_debug_root
        for k, v in self.saved.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v

    # ------------------------------------------------ first attempt
    def test_first_attempt_uses_preview_with_room_for_thinking(self):
        rec = Recorder(["奶般"])
        ans = fullme.recognize([JPG], api_key="K", opener=rec)
        self.assertEqual(ans, "奶般")
        self.assertEqual(fullme.DEFAULT_MODEL, "gemini-3-flash-preview")
        self.assertEqual(rec.models, ["gemini-3-flash-preview"])
        self.assertNotIn("thinkingConfig", rec.gen(0))
        self.assertGreaterEqual(rec.gen(0)["maxOutputTokens"], 4096)
        self.assertGreaterEqual(rec.calls[0]["timeout"], 30)
        self.assertLessEqual(rec.calls[0]["timeout"], 40)

    def test_thought_parts_are_skipped(self):
        data = {"candidates": [{"content": {"parts": [{"text": "想一想", "thought": True}, {"text": "奶奶"}]}}]}
        self.assertEqual(fullme.sanitize_answer(fullme.parse_gemini_response(data)), "奶奶")

    def test_first_attempt_429_falls_back_to_31_then_35_lite(self):
        rec = Recorder([lambda req: http_error(req, 429, "RESOURCE_EXHAUSTED"),
                        lambda req: http_error(req, 503, "UNAVAILABLE"), "东西"])
        self.assertEqual(fullme.recognize([JPG], api_key="K", opener=rec), "东西")
        self.assertEqual(rec.models, ["gemini-3-flash-preview", "gemini-3.1-flash-lite", "gemini-3.5-flash-lite"])
        self.assertEqual(rec.gen(1)["maxOutputTokens"], 2048)

    def test_first_attempt_timeout_falls_back(self):
        rec = Recorder([lambda req: urllib.error.URLError(socket.timeout("timed out")), "东西"])
        self.assertEqual(fullme.recognize([JPG], api_key="K", opener=rec), "东西")
        self.assertEqual(rec.models, ["gemini-3-flash-preview", "gemini-3.1-flash-lite"])

    def test_first_attempt_empty_answer_falls_back(self):
        rec = Recorder(["", "东西"])
        self.assertEqual(fullme.recognize([JPG], api_key="K", opener=rec), "东西")
        self.assertEqual(rec.models, ["gemini-3-flash-preview", "gemini-3.1-flash-lite"])

    def test_first_attempt_all_empty_returns_empty(self):
        rec = Recorder(["", "", ""])
        self.assertEqual(fullme.recognize([JPG], api_key="K", opener=rec), "")
        self.assertEqual(len(rec.calls), 3)

    def test_primary_override_not_duplicated_in_fallbacks(self):
        os.environ["OPENXKX_GEMINI_MODEL"] = "gemini-3.1-flash-lite"
        rec = Recorder([lambda req: http_error(req, 500, "INTERNAL"), "东西"])
        self.assertEqual(fullme.recognize([JPG], api_key="K", opener=rec), "东西")
        self.assertEqual(rec.models, ["gemini-3.1-flash-lite", "gemini-3.5-flash-lite"])

    # ------------------------------------------------ retry (cross-check)
    def test_retry_cross_checks_with_high_thinking_first(self):
        rec = Recorder(["奶奶"])
        ans = fullme.recognize([JPG], api_key="K", opener=rec, previous_wrong=["奶般"])
        self.assertEqual(ans, "奶奶")
        self.assertEqual(rec.models, ["gemini-3.1-flash-lite"])
        self.assertEqual(rec.gen(0).get("thinkingConfig"), {"thinkingLevel": "high"})
        self.assertGreaterEqual(rec.gen(0)["maxOutputTokens"], 4096)
        self.assertGreaterEqual(rec.calls[0]["timeout"], 30)
        self.assertIn("奶般", rec.calls[0]["body"]["contents"][0]["parts"][0]["text"])

    def test_retry_flag_without_previous_wrong(self):
        rec = Recorder(["莫让"])
        self.assertEqual(fullme.recognize([JPG], api_key="K", opener=rec, retry=True), "莫让")
        self.assertEqual(rec.models, ["gemini-3.1-flash-lite"])

    def test_default_retry_order(self):
        self.assertEqual([c[1] for c in fullme.retry_candidates()],
                         ["gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-3-flash-preview"])

    def test_retry_model_env_override_goes_first(self):
        os.environ["GEMINI_RETRY_MODEL"] = "custom-strong"
        rec = Recorder(["奶奶"])
        fullme.recognize([JPG], api_key="K", opener=rec, previous_wrong=["奶般"])
        self.assertEqual(rec.models, ["custom-strong"])
        self.assertEqual([c[1] for c in fullme.retry_candidates()],
                         ["custom-strong", "gemini-3.1-flash-lite", "gemini-3.5-flash-lite",
                          "gemini-3-flash-preview"])

    def test_retry_model_env_duplicate_skipped(self):
        os.environ["GEMINI_RETRY_MODEL"] = "gemini-3.5-flash-lite"
        self.assertEqual([c[1] for c in fullme.retry_candidates()],
                         ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3-flash-preview"])

    def _assert_lite_fallback(self, rec, expected):
        self.assertEqual(rec.models, ["gemini-3.1-flash-lite", "gemini-3.5-flash-lite"])
        self.assertNotIn("thinkingConfig", rec.gen(1))
        self.assertEqual(expected, "奶奶")

    def test_retry_429_falls_back_to_35_lite(self):
        rec = Recorder([lambda req: http_error(req, 429, "RESOURCE_EXHAUSTED"), "奶奶"])
        self._assert_lite_fallback(rec, fullme.recognize([JPG], api_key="K", opener=rec, previous_wrong=["奶般"]))

    def test_retry_503_falls_back_to_35_lite(self):
        rec = Recorder([lambda req: http_error(req, 503, "UNAVAILABLE"), "奶奶"])
        self._assert_lite_fallback(rec, fullme.recognize([JPG], api_key="K", opener=rec, previous_wrong=["奶般"]))

    def test_retry_timeout_falls_back_to_35_lite(self):
        rec = Recorder([lambda req: urllib.error.URLError(socket.timeout("timed out")), "奶奶"])
        self._assert_lite_fallback(rec, fullme.recognize([JPG], api_key="K", opener=rec, previous_wrong=["奶般"]))

    def test_retry_repeated_rejected_answer_tries_next(self):
        rec = Recorder(["奶妈", "奶奶"])
        self._assert_lite_fallback(rec, fullme.recognize([JPG], api_key="K", opener=rec,
                                                         previous_wrong=["奶般", "奶妈"]))

    def test_retry_empty_answer_tries_next(self):
        rec = Recorder(["???", "奶奶"])
        self._assert_lite_fallback(rec, fullme.recognize([JPG], api_key="K", opener=rec, previous_wrong=["奶般"]))

    def test_lite_failures_fall_back_to_preview_last_resort(self):
        rec = Recorder([lambda req: http_error(req, 429, "RESOURCE_EXHAUSTED"), "奶般", "奶奶"])
        ans = fullme.recognize([JPG], api_key="K", opener=rec, previous_wrong=["奶般"])
        self.assertEqual(ans, "奶奶")
        self.assertEqual(rec.models, ["gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-3-flash-preview"])
        self.assertGreaterEqual(rec.gen(2)["maxOutputTokens"], 4096)

    def test_all_repeat_returns_rejected_and_game_not_submitted(self):
        rec = Recorder(["奶般", "奶妈", "奶般"])
        ans = fullme.recognize([JPG], api_key="K", opener=rec, previous_wrong=["奶般", "奶妈"])
        self.assertIn(ans, ("奶般", "奶妈"))
        self.assertEqual(len(rec.calls), 3)

    def test_all_errors_raise(self):
        rec = Recorder([lambda req: http_error(req, 429, "RESOURCE_EXHAUSTED")] * 3)
        with self.assertRaises(fullme.FullmeError):
            fullme.recognize([JPG], api_key="K", opener=rec, previous_wrong=["奶般"])
        self.assertEqual(len(rec.calls), 3)


class FakeBot:
    def __init__(self, replies):
        self.replies = list(replies)
        self.sent = []
        self.notes = []

    def send(self, cmd, wait=5.0, **kw):
        self.sent.append(cmd)
        return self.replies.pop(0) if self.replies else ""

    def note(self, msg):
        self.notes.append(msg)


class SolveRetryIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.saved = {k: os.environ.pop(k, None) for k in ("OPENXKX_GEMINI_MODEL", "GEMINI_RETRY_MODEL", "OPENXKX_DIR")}
        os.environ["OPENXKX_DIR"] = tempfile.mkdtemp()
        self.debug = tempfile.mkdtemp()
        self.orig = fullme._recognize_once

    def tearDown(self):
        fullme._recognize_once = self.orig
        for k, v in self.saved.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v

    def test_solve_uses_chain_on_retry_and_never_submits_rejected(self):
        seen = []
        script = {("gemini-3-flash-preview", False): "奶般",
                  ("gemini-3.1-flash-lite", True): "奶般",       # repeats rejected -> skipped
                  }

        def fake_once(images, api_key, model, timeout, opener, mud_hint, page_hint, previous_wrong=None,
                      max_output_tokens=2048, thinking=None):
            seen.append((model, bool(previous_wrong), timeout, max_output_tokens, thinking))
            if model == "gemini-3.5-flash-lite" and previous_wrong:
                return "奶奶"
            return script[(model, bool(previous_wrong))]
        fullme._recognize_once = fake_once

        bot = FakeBot([MUD_ISSUE, WRONG, SUCCESS])
        ok = fullme.solve_fullme(bot, fetcher=lambda url, frames=3: ([JPG], ""), api_key="K",
                                 debug_dir=self.debug)
        self.assertTrue(ok)
        self.assertEqual(bot.sent, ["fullme", "fullme 奶般", "fullme 奶奶"])
        self.assertEqual(seen[0][:2], ("gemini-3-flash-preview", False))
        self.assertIsNone(seen[0][4])
        self.assertGreaterEqual(seen[0][3], 4096)
        self.assertEqual(seen[1][0], "gemini-3.1-flash-lite")
        self.assertEqual(seen[1][4], {"thinkingLevel": "high"})
        self.assertEqual(seen[2][0], "gemini-3.5-flash-lite")
        self.assertTrue(any("trying next model" in n for n in bot.notes))
        self.assertEqual(os.listdir(self.debug), [])


    def test_attempt_3_escalates_to_strong_model(self):
        self.assertEqual([c[1] for c in fullme.retry_candidates(prefer_strong=True)],
                         ["gemini-3-flash-preview", "gemini-3.1-flash-lite", "gemini-3.5-flash-lite"])

        seen = []
        answers = ["这拗便是", "请拗便是", "远拗便是"]

        def fake_once(images, api_key, model, timeout, opener, mud_hint, page_hint, previous_wrong=None,
                      max_output_tokens=2048, thinking=None):
            seen.append((model, list(previous_wrong or []), thinking))
            return answers[len(seen) - 1]
        fullme._recognize_once = fake_once

        bot = FakeBot([MUD_ISSUE, WRONG, WRONG, SUCCESS])
        ok = fullme.solve_fullme(bot, fetcher=lambda url, frames=3: ([JPG], ""), api_key="K",
                                 debug_dir=self.debug)
        self.assertTrue(ok)
        self.assertEqual(bot.sent, ["fullme", "fullme 这拗便是", "fullme 请拗便是", "fullme 远拗便是"])
        self.assertEqual([s[0] for s in seen],
                         ["gemini-3-flash-preview", "gemini-3.1-flash-lite", "gemini-3-flash-preview"])
        self.assertEqual(seen[2][1], ["这拗便是", "请拗便是"])


if __name__ == "__main__":
    unittest.main()
