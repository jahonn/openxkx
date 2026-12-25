"""Offline tests for the Gemini fullme solver and the trainer's missing-teacher recovery."""
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from common import fullme
import menpai.wudang.train_wudang as tw

PAGE = "http://fullme.pkuxkx.net/robot.php?filename=123"
HTML_REL = ('<html><img src="./b2evo_captcha_tmp/b2evo_captcha_ABC.jpg" alt="This is a captcha-picture."><br>\n'
            '<H3>If you can not read the image, please refresh the page to genenrate new.<H3><br></html>'
            '如果是方向性文字，每对中括号内文字为一组<br>本图还可刷新2次<br>')
HTML_ABS = '<html><img src="http://fullme.pkuxkx.net/b2evo_captcha_tmp/x.jpg"></html>'
HTML_ROOT = "<html><img src='/b2evo_captcha_tmp/y.jpg'></html>"
JPG = b"\xff\xd8\xff\xe0" + b"jpegdata"

MUD_ISSUE = (">>> [2026-12-23 02:56:00] fullme\n你现在才来呀，不过总比不来好。\n"
             "你的客户端不支持MXP,请直接打开链接查看图片。\n" + PAGE + "\n"
             "请输入你看到的图片上的内容。如果感觉难以识别，可以刷新一下再看看。\n"
             "还是用这个命令，指令格式: fullme 验证码\n> \n")
SUCCESS = "你突然感到精神一振，浑身似乎又充满了力量！\n> \n"
WRONG = "好像什么都没有发生，但是又好像有什么事情做错了。再来一次试试！\n> \n"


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


class HtmlTests(unittest.TestCase):
    def test_relative_image(self):
        self.assertEqual(fullme.extract_image_url(HTML_REL, PAGE),
                         "http://fullme.pkuxkx.net/b2evo_captcha_tmp/b2evo_captcha_ABC.jpg")

    def test_absolute_and_root_relative(self):
        self.assertEqual(fullme.extract_image_url(HTML_ABS, PAGE), "http://fullme.pkuxkx.net/b2evo_captcha_tmp/x.jpg")
        self.assertEqual(fullme.extract_image_url(HTML_ROOT, PAGE), "http://fullme.pkuxkx.net/b2evo_captcha_tmp/y.jpg")

    def test_expired_page_has_no_image(self):
        self.assertIsNone(fullme.extract_image_url("请确认是否已超时（距离生成时间超过3分钟）。<br>", PAGE))

    def test_extract_fullme_url(self):
        self.assertEqual(fullme.extract_fullme_url(MUD_ISSUE), PAGE)

    def test_page_text_hint(self):
        txt = fullme.html_to_text("<script>var x=1</script><style>p{}</style>" + HTML_REL + "&amp;")
        self.assertIn("如果是方向性文字，每对中括号内文字为一组", txt)
        self.assertNotIn("<", txt)
        self.assertNotIn("var x", txt)

    def test_fetch_frames_dedup_and_hint(self):
        calls = []
        imgs = [JPG + b"1", JPG + b"1", JPG + b"2"]

        def getter(url):
            calls.append(url)
            if "robot.php" in url:
                return HTML_REL.encode("utf-8"), "text/html"
            return imgs.pop(0), "image/jpeg"

        images, hint = fullme.fetch_captcha(PAGE, frames=3, getter=getter, sleep=lambda s: None)
        self.assertEqual(images, [JPG + b"1", JPG + b"2"])
        self.assertIn("中括号内文字为一组", hint)
        self.assertEqual(fullme.fetch_captcha_frames(PAGE, frames=1, getter=lambda u: (HTML_REL.encode(), "")
                                                     if "robot.php" in u else (JPG, ""), sleep=lambda s: None), [JPG])


class EnvTests(unittest.TestCase):
    def setUp(self):
        self.saved = {k: os.environ.pop(k, None) for k in ("GEMINI_API_KEY", "OPENXKX_GEMINI_MODEL", "OPENXKX_DIR")}
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_parse(self):
        cfg = fullme.parse_env_text("# c\nexport GEMINI_API_KEY=\"abc\"\nOPENXKX_GEMINI_MODEL='m1'\nBAD\n")
        self.assertEqual(cfg, {"GEMINI_API_KEY": "abc", "OPENXKX_GEMINI_MODEL": "m1"})

    def test_file_then_env_override(self):
        with open(os.path.join(self.dir, ".env"), "w") as f:
            f.write("GEMINI_API_KEY=fromfile\n")
        self.assertEqual(fullme.get_api_key(self.dir), "fromfile")
        self.assertEqual(fullme.get_model(self.dir), fullme.DEFAULT_MODEL)
        os.environ["GEMINI_API_KEY"] = "fromenv"
        os.environ["OPENXKX_GEMINI_MODEL"] = "custom"
        self.assertEqual(fullme.get_api_key(self.dir), "fromenv")
        self.assertEqual(fullme.get_model(self.dir), "custom")

    def test_missing(self):
        self.assertIsNone(fullme.get_api_key(self.dir))

    def test_gitignore(self):
        with open(os.path.join(ROOT, ".gitignore")) as f:
            self.assertIn(".env", f.read().split())


class GeminiTests(unittest.TestCase):
    def test_parse_response(self):
        d = {"candidates": [{"content": {"parts": [{"text": "thinking", "thought": True}, {"text": "名师\n"}]}}]}
        self.assertEqual(fullme.parse_gemini_response(json.dumps(d)), "名师\n")
        with self.assertRaises(fullme.FullmeError):
            fullme.parse_gemini_response({"promptFeedback": {"blockReason": "SAFETY"}})

    def test_sanitize(self):
        self.assertEqual(fullme.sanitize_answer(" 名师。 "), "名师")
        self.assertEqual(fullme.sanitize_answer("答案是：脱手"), "答案是脱手")
        self.assertEqual(fullme.sanitize_answer("blah\n东西\n"), "东西")
        self.assertEqual(fullme.sanitize_answer("abc"), "")
        self.assertEqual(fullme.sanitize_answer(""), "")

    def test_hints_in_payload(self):
        captured = {}

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(req, timeout=None):
            captured["req"] = req
            return Resp(json.dumps({"candidates": [{"content": {"parts": [{"text": "【名】师"}]}}]}).encode())

        ans = fullme.recognize([JPG], api_key="SECRET-KEY", model="m", opener=opener,
                               mud_hint="请输入图片中括号内的文字", page_hint="如果是方向性文字，每对中括号内文字为一组")
        self.assertEqual(ans, "名师")
        req = captured["req"]
        body = json.loads(req.data.decode("utf-8"))
        text = body["contents"][0]["parts"][0]["text"]
        self.assertIn("请输入图片中括号内的文字", text)
        self.assertIn("如果是方向性文字，每对中括号内文字为一组", text)
        self.assertIn("rule or hint", text)
        self.assertEqual(body["contents"][0]["parts"][1]["inline_data"]["mime_type"], "image/jpeg")
        self.assertNotIn("SECRET-KEY", req.full_url)
        self.assertEqual(req.get_header("X-goog-api-key"), "SECRET-KEY")

    def test_fallback_on_429(self):
        seen = []

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(req, timeout=None):
            seen.append(req.full_url)
            if len(seen) == 1:
                raise urllib.error.HTTPError(req.full_url, 429, "quota", {}, io.BytesIO(b'{"error":{"status":"RESOURCE_EXHAUSTED"}}'))
            return Resp(json.dumps({"candidates": [{"content": {"parts": [{"text": "东西"}]}}]}).encode())

        ans = fullme.recognize([JPG], api_key="K", model="primary", opener=opener, fallbacks=("backup",))
        self.assertEqual(ans, "东西")
        self.assertIn("primary", seen[0])
        self.assertIn("backup", seen[1])

    def test_http_error_hides_key(self):
        def opener(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 400, "bad", {}, io.BytesIO(b'{"error":{"message":"bad KEY123"}}'))

        with self.assertRaises(fullme.FullmeError) as cm:
            fullme.recognize([JPG], api_key="KEY123", model="m", opener=opener, fallbacks=())
        self.assertNotIn("KEY123", str(cm.exception))


class ClassifyTests(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(fullme.classify_reply(MUD_ISSUE), "url")
        self.assertEqual(fullme.classify_reply(SUCCESS), "success")
        self.assertEqual(fullme.classify_reply(WRONG), "wrong")
        self.assertEqual(fullme.classify_reply("你刚刚用过这个命令不久，还要14分钟7秒才能再用。"), "cooldown")
        self.assertEqual(fullme.classify_reply("你之前请求的fullme还没有完成。如果图片已过期，可以打三次“fullme 1”放弃本次fullme。"), "pending")

    def test_chat_ignored(self):
        chat = ">>> [t] fullme 名师\n" + WRONG + "【闲聊】某人(Mouren): 你突然感到精神一振\n"
        self.assertEqual(fullme.classify_reply(chat), "wrong")


class SolveTests(unittest.TestCase):
    def setUp(self):
        self.debug = tempfile.mkdtemp()

    def solve(self, bot, answers, **kw):
        answers = list(answers)
        calls = []
        kw.setdefault("debug_dir", self.debug)

        def fetcher(url, frames=3):
            calls.append(url)
            return [JPG], "页面提示"

        def recognizer(images, api_key=None, mud_hint=None, page_hint=None, previous_wrong=None):
            recognizer.hints.append((mud_hint, page_hint))
            recognizer.previous.append(previous_wrong)
            return answers.pop(0)
        recognizer.previous = []
        recognizer.hints = []
        ok = fullme.solve_fullme(bot, fetcher=fetcher, recognizer=recognizer, api_key="K", **kw)
        self.last_previous = recognizer.previous
        return ok, calls, recognizer.hints

    def test_success(self):
        bot = FakeBot([MUD_ISSUE, SUCCESS])
        ok, calls, hints = self.solve(bot, ["名师"])
        self.assertTrue(ok)
        self.assertEqual(bot.sent, ["fullme", "fullme 名师"])
        self.assertEqual(calls, [PAGE])
        self.assertIn("请输入你看到的图片上的内容", hints[0][0])
        self.assertEqual(hints[0][1], "页面提示")
        self.assertTrue(any("success" in n for n in bot.notes))

    def test_eight_character_answer_is_submitted(self):
        # 2026-12-25 10:52 「不要包括红色的字」: model read 第三十六英雄好汉, length cap 6 dropped it.
        bot = FakeBot([MUD_ISSUE, SUCCESS])
        ok, _, _ = self.solve(bot, ["第三十六英雄好汉"])
        self.assertTrue(ok)
        self.assertEqual(bot.sent, ["fullme", "fullme 第三十六英雄好汉"])
        self.assertEqual(fullme.sanitize_answer("第三十六英雄好汉\n"), "第三十六英雄好汉")

    def test_wrong_then_retry_success(self):
        bot = FakeBot([MUD_ISSUE, WRONG, SUCCESS])
        ok, calls, _ = self.solve(bot, ["名帅", "名师"])
        self.assertTrue(ok)
        self.assertEqual(bot.sent, ["fullme", "fullme 名帅", "fullme 名师"])
        self.assertEqual(len(calls), 2)

    def test_wrong_three_times_gives_up(self):
        # The game allows 3 wrong answers ("可以再试两次"); the 3rd wrong one ends it with 太遗憾.
        bot = FakeBot([MUD_ISSUE, WRONG, WRONG, "太遗憾了。\n"])
        ok, _, _ = self.solve(bot, ["甲", "乙", "丙"])
        self.assertFalse(ok)
        self.assertEqual(bot.sent, ["fullme", "fullme 甲", "fullme 乙", "fullme 丙"])
        self.assertEqual(fullme.solve_fullme.last_status, "failed")

    def test_third_attempt_can_succeed(self):
        bot = FakeBot([MUD_ISSUE, WRONG, WRONG, SUCCESS])
        ok, _, _ = self.solve(bot, ["甲", "乙", "丙"])
        self.assertTrue(ok)
        self.assertEqual(bot.sent[-1], "fullme 丙")

    def test_cooldown(self):
        bot = FakeBot(["你刚刚用过这个命令不久，还要14分钟7秒才能再用。"])
        ok, calls, _ = self.solve(bot, [])
        self.assertFalse(ok)
        self.assertEqual(fullme.solve_fullme.last_status, "cooldown")
        self.assertEqual(bot.sent, ["fullme"])
        self.assertEqual(calls, [])

    def test_pending_abandoned_then_solved(self):
        bot = FakeBot(["你之前请求的fullme还没有完成。如果图片已过期，可以打三次“fullme 1”放弃本次fullme。",
                       WRONG, "太遗憾了。", MUD_ISSUE, SUCCESS])
        ok, _, _ = self.solve(bot, ["脱手"])
        self.assertTrue(ok)
        self.assertEqual(bot.sent, ["fullme", "fullme 1", "fullme 1", "fullme", "fullme 脱手"])

    def test_missing_key_sends_nothing(self):
        saved = {k: os.environ.pop(k, None) for k in ("GEMINI_API_KEY",)}
        orig = fullme.get_api_key
        fullme.get_api_key = lambda data_dir=None: None
        try:
            bot = FakeBot([MUD_ISSUE])
            ok = fullme.solve_fullme(bot, fetcher=None, recognizer=None)
        finally:
            fullme.get_api_key = orig
            if saved["GEMINI_API_KEY"] is not None:
                os.environ["GEMINI_API_KEY"] = saved["GEMINI_API_KEY"]
        self.assertFalse(ok)
        self.assertEqual(bot.sent, [])
        self.assertEqual(fullme.solve_fullme.last_status, "nokey")

    def test_api_error_graceful(self):
        def bad(images, **kw):
            raise fullme.FullmeError("gemini HTTP 500")
        bot = FakeBot([MUD_ISSUE])
        ok = fullme.solve_fullme(bot, fetcher=lambda u, frames=3: [JPG], recognizer=bad, api_key="K", debug_dir=self.debug)
        self.assertFalse(ok)
        self.assertEqual(fullme.solve_fullme.last_status, "api_error")
        self.assertEqual(bot.sent, ["fullme"])


class FakeTrainerBot:
    """Starts in east 客房; guxu is only present in 紫霄殿."""
    def __init__(self):
        self.room = "客房"
        self.sent = []
        self.learned = 0

    def send(self, cmd, wait=3.0, quiet=0.5, **kw):
        self.sent.append(cmd)
        if cmd == "look":
            if self.room == "客房":
                return "客房 - \n    只能依稀看见一张大通铺\n    这里唯一的出口有 west。\n> "
            if self.room == "右配殿":
                return "右配殿 - \n    这里明显的出口有 west 和 east。\n> "
            return "紫霄殿 - ★\n    武当派道长 谷虚道长(Guxu daozhang)\n> "
        if cmd in ("w", "e"):
            order = ["客房", "右配殿", "紫霄殿"]
            i = order.index(self.room)
            i = min(2, i + 1) if cmd == "w" else max(0, i - 1)
            self.room = order[i]
            return ""
        if cmd.startswith("xue guxu"):
            if self.room != "紫霄殿":
                return "你附近没有 guxu 这个人，请用 id here 指令看看周围人物 id 。\n> "
            self.learned += 1
            if self.learned >= 3:
                return "依你目前的能力，没有办法学习这种技能。\n> "
            return "你听了谷虚道长的指导，似乎有些心得。\n> "
        return "> "

    def ensure_online(self):
        return True

    def skills(self):
        return {"tiyunzong": 37.0}

    def hp(self):
        return None

    def note(self, msg):
        pass


    def test_retry_passes_previous_wrong(self):
        bot = FakeBot([MUD_ISSUE, WRONG, SUCCESS])
        ok, _, _ = self.solve(bot, ["名帅", "名师"])
        self.assertTrue(ok)
        self.assertEqual(self.last_previous, [None, ["名帅"]])
        # success: nothing saved for review
        self.assertEqual(os.listdir(self.debug), [])

    def test_retry_does_not_resubmit_rejected_answer(self):
        bot = FakeBot([MUD_ISSUE, WRONG, SUCCESS])
        ok, _, _ = self.solve(bot, ["畏缩", "畏缩"])
        self.assertFalse(ok)
        self.assertEqual(bot.sent, ["fullme", "fullme 畏缩"])
        self.assertEqual(self.last_previous, [None, ["畏缩"]])

    def test_failure_saves_debug_without_url(self):
        bot = FakeBot([MUD_ISSUE, WRONG, WRONG])
        ok, _, _ = self.solve(bot, ["甲乙", "丙丁"])
        self.assertFalse(ok)
        groups = os.listdir(self.debug)
        self.assertEqual(len(groups), 1)
        g = os.path.join(self.debug, groups[0])
        names = sorted(os.listdir(g))
        self.assertIn("hints.txt", names)
        self.assertIn("frame_1.jpg", names)
        with open(os.path.join(g, "hints.txt"), encoding="utf-8") as f:
            txt = f.read()
        self.assertIn("甲乙、丙丁", txt)
        self.assertIn("请输入你看到的图片上的内容", txt)
        self.assertIn("页面提示", txt)
        self.assertNotIn("robot.php", txt)
        self.assertNotIn("filename=", txt)
        for n in names + groups:
            self.assertNotIn("123", n)


class PreviousWrongPromptTests(unittest.TestCase):
    def test_body_lists_rejected(self):
        body = fullme.build_request_body([JPG], "mud", "page", previous_wrong=["畏缩"])
        text = body["contents"][0]["parts"][0]["text"]
        self.assertIn("畏缩", text)
        self.assertIn("REJECTED", text)
        plain = fullme.build_request_body([JPG], "mud", "page")["contents"][0]["parts"][0]["text"]
        self.assertNotIn("REJECTED", plain)

    def test_recognize_sends_previous_wrong(self):
        captured = {}

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(req, timeout=None):
            captured["req"] = req
            return Resp(json.dumps({"candidates": [{"content": {"parts": [{"text": "畏难"}]}}]}).encode())

        ans = fullme.recognize([JPG], api_key="K", model="m", opener=opener, fallbacks=(),
                               previous_wrong=["畏缩"])
        self.assertEqual(ans, "畏难")
        text = json.loads(captured["req"].data.decode())["contents"][0]["parts"][0]["text"]
        self.assertIn("畏缩", text)
        self.assertIn("不要重复", text)


class DebugSaveTests(unittest.TestCase):
    def test_keep_latest_and_safe_names(self):
        root = tempfile.mkdtemp()
        made = []
        for i in range(7):
            g = fullme.save_debug_captcha([JPG + bytes([i])], MUD_ISSUE, "页面提示", ["错"], "wrong", root=root)
            self.assertIsNotNone(g)
            made.append(os.path.basename(g))
        left = sorted(os.listdir(root))
        self.assertEqual(len(left), 5)
        self.assertEqual(left, sorted(made)[-5:])
        for n in left:
            self.assertNotIn("filename", n)
            self.assertNotIn("robot", n)
        with open(os.path.join(root, left[-1], "hints.txt"), encoding="utf-8") as f:
            self.assertNotIn("filename=123", f.read())

    def test_default_root_and_gitignore(self):
        self.assertTrue(fullme.debug_root("/x").endswith("/captcha_debug"))
        with open(os.path.join(ROOT, ".gitignore")) as f:
            self.assertIn("captcha_debug/", f.read().split())


class TrainerRecoveryTests(unittest.TestCase):
    def test_teacher_missing_regex(self):
        self.assertTrue(tw.teacher_missing("你附近没有 guxu 这个人，请用 id here 指令看看周围人物 id 。"))
        self.assertTrue(tw.teacher_missing("这里没有这个人。"))
        self.assertFalse(tw.teacher_missing("你听了谷虚道长的指导，似乎有些心得。"))

    def test_recover_instead_of_skipping(self):
        bot = FakeTrainerBot()
        orig_sleep = tw.time.sleep
        tw.time.sleep = lambda s: None
        try:
            tw.do_learn_skills(bot, [("tiyunzong", 44), ("parry", 44)])
        finally:
            tw.time.sleep = orig_sleep
        xue = [c for c in bot.sent if c.startswith("xue")]
        self.assertEqual(bot.room, "紫霄殿")
        # Both skills were actually practised with the teacher present.
        self.assertTrue(any("tiyunzong" in c for c in xue))
        self.assertTrue(any("parry" in c for c in xue))
        missing_attempts = sum(1 for c in xue)
        self.assertGreaterEqual(missing_attempts, 4)


if __name__ == "__main__":
    unittest.main()
