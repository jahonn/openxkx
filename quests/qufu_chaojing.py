#!/usr/bin/env python3
"""曲阜石门寺抄经（新手挣钱任务）脚本。

流程（2026-12-29 23:03 与 2026-12-30 10:23 顾清和实测）：
  1. 到曲阜石门寺，``ask sengren about job`` 领任务。云游僧人给出一个「工号」，
     以图片链接形式出现（``http://fullme.pkuxkx.net/robot.php?filename=...``，
     这不是 fullme 验证，而是口令图片）。脚本下载图片并用 Gemini 识别口令。
  2. ``node walk sms_sjy`` 去泰山经石峪，``write jing`` 抄经，等到
     「终于抄完了」/「已经抄了一本」。
  3. ``node walk sjy_sms`` 回石门寺，``ask sengren about done``，
     僧人要求「报上你的口令」，``report <口令>``。成功时
     「我已经吩咐人存了100两银子到您的帐号」。
  僧人提示最好三分钟内做完，所以口令在出发前就识别好。口令错误会作废本次，
  需要重新领任务，脚本会带上已错答案重新识别。

路线：长安京兆府侧厅 -> 关中马车行，乘马车到扬州 -> 中央广场
``node walk yz_cj`` 到石门寺。回程 ``node walk cj_yz`` 回扬州中央广场，
再乘马车回长安，走回京兆府侧厅。

CLI（数据目录默认仓库根目录，可用 OPENXKX_DIR 指定以支持多号隔离）：
  OPENXKX_DIR=/path python3 -m quests.qufu_chaojing run [--rounds N] [--no-travel] [--no-return]
  OPENXKX_DIR=/path python3 -m quests.qufu_chaojing deposit
"""
import argparse
import fcntl
import base64
import json
import os
import re
import sys
import time
import urllib.request

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

DATA_DIR = os.environ.get("OPENXKX_DIR") or REPO_ROOT

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\\\)|\x1b[()][A-Za-z0-9]")
URL_RE = re.compile(r"https?://fullme\.pkuxkx\.net/robot\.php\?filename=\d+")
ROOM_RE = re.compile(r"^\s*([^\s|>\-│┌├└][^\-│\n]{0,20}?)\s+-\s*(?:[★☆]\s*)?(?:\[[^\]]*\]\s*)?$")
SPEECH_RE = re.compile(r"^\s*(chat|qq|rumou?r|say|tell|shout|reply|whisper|emote|party)\b", re.I)

PAID_TEXT = "存了100两银子"
WRONG_TEXT = "口令不对"
DONE_WRITE = ("终于抄完了", "已经抄了一本", "可以回去领工钱")
FOOD_LOW = 120
WATER_LOW = 120


def strip_ansi(text):
    return ANSI_RE.sub("", text or "")


def server_lines(text):
    """Drop command echoes and chat lines."""
    keep = []
    for line in strip_ansi(text).splitlines():
        s = line.strip()
        if s.startswith(">>>") or s.startswith("【"):
            continue
        if re.match(r"^[^:：]{1,30}\([^)]+\)\s*[:：]", s):
            continue
        keep.append(line)
    return "\n".join(keep)


def room_name(text):
    """Last room title in a look/move output, e.g. '石门寺 - ★' -> '石门寺'."""
    name = None
    for line in strip_ansi(text).splitlines():
        m = ROOM_RE.match(line)
        if m:
            cand = m.group(1).strip()
            if cand and not cand.startswith(">>>") and "【" not in cand:
                name = cand
    return name


def extract_job_url(text):
    m = URL_RE.search(text or "")
    return m.group(0) if m else None


def already_has_job(text):
    return "你已经领了任务" in server_lines(text)


def write_finished(text):
    t = server_lines(text)
    return any(k in t for k in DONE_WRITE)


def classify_report(text):
    t = server_lines(text)
    # 同一房间其他玩家交任务的回复也会出现在输出里；只看第一条结果。
    ip, iw = t.find(PAID_TEXT), t.find(WRONG_TEXT)
    if ip >= 0 and (iw < 0 or ip < iw):
        return "paid"
    if iw >= 0:
        return "wrong"
    if "报上你的口令" in t:
        return "need_report"
    return "other"


def is_fullme_challenge(text):
    """A real fullme check, as opposed to the job-number picture link."""
    t = server_lines(text)
    if "工号" in t:
        return False
    return "robot.php" in t or "怎么又是你" in t or "我看你是机器人吧" in t


CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
             "六": 6, "七": 7, "八": 8, "九": 9}


def _num(s):
    s = s.strip()
    if s.isdigit():
        return int(s)
    total, cur = 0, 0
    units = {"十": 10, "百": 100, "千": 1000}
    for ch in s:
        if ch in CN_DIGITS:
            cur = CN_DIGITS[ch]
        elif ch in units:
            total += (cur or 1) * units[ch]
            cur = 0
        elif ch == "万":
            total = (total + cur) * 10000
            cur = 0
    return total + cur


def parse_deposit(text):
    """Parse ``score 存款`` into silver taels (1 黄金 = 100 两, 1 金条 = 1000 两)."""
    t = strip_ansi(text)
    if "存款详情" not in t:
        return None
    total = 0.0
    for label, mult in (("金条", 1000), ("黄金", 100), ("白银", 1)):
        m = re.search(label + r"[：:]\s*([^\n锭两]*?)\s*(锭|两)", t)
        if m and m.group(1).strip() not in ("", "无"):
            total += _num(m.group(1)) * mult
    m = re.search(r"铜板[：:]\s*(\d+)", t)
    if m:
        total += int(m.group(1)) / 100.0
    return total


def parse_hp_food(text):
    t = strip_ansi(text)
    out = {}
    for key in ("食物", "饮水"):
        m = re.findall(r"【%s】\s*(\d+)" % key, t)
        if m:
            out[key] = int(m[-1])
    return out


def clean_password(text):
    groups = re.findall(r"[\u4e00-\u9fff]+", text or "")
    if not groups:
        return ""
    best = max(len(g) for g in groups)
    return [g for g in groups if len(g) == best][-1]


def recognize_password(images, data_dir=None, previous_wrong=None):
    """Ask Gemini to read the 工号 picture. Returns Chinese text or ''."""
    from common import fullme
    key = fullme.get_api_key(data_dir or DATA_DIR)
    if not key or not images:
        return ""
    prompt = ("这是北大侠客行曲阜石门寺抄经任务的「工号」图片，图中是两到四个汉字组成的口令，"
              "字可能有变形、旋转或干扰线。请只输出口令本身的汉字，不要解释、不要标点。")
    wrong = [w for w in (previous_wrong or []) if w]
    if wrong:
        prompt += " 以下答案已被判定错误，请重新辨认并给出不同答案：" + "、".join(wrong)
    parts = [{"text": prompt}]
    for img in images[:4]:
        mime = "image/png" if img[:4] == b"\x89PNG" else "image/jpeg"
        parts.append({"inline_data": {"mime_type": mime, "data": base64.b64encode(img).decode("ascii")}})
    body = {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": 0, "maxOutputTokens": 64}}
    models = [fullme.get_model(data_dir or DATA_DIR)]
    for m in getattr(fullme, "FALLBACK_MODELS", []) or []:
        if m not in models:
            models.append(m)
    for model in models:
        url = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent" % model
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={
            "Content-Type": "application/json", "x-goog-api-key": key})
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                data = json.loads(resp.read().decode())
            ans = clean_password(fullme.parse_gemini_response(data))
            if ans:
                return ans
        except Exception:
            continue
    return ""


# 长安京兆府侧厅 <-> 关中马车行（2026-12-30 12:05 实测）
SIDE_TO_CARRIAGE = ["e", "n", "w", "w", "n"]
CARRIAGE_TO_SIDE = ["s", "e", "e", "s", "w"]


class ChaojingError(Exception):
    pass


class ChaojingBot:
    def __init__(self, bot, data_dir=None, fullme_solver=None, password_reader=None,
                 image_fetcher=None, sleep=time.sleep, log=None):
        self.bot = bot
        self.data_dir = data_dir or DATA_DIR
        self.fullme_solver = fullme_solver
        self.password_reader = password_reader
        self.image_fetcher = image_fetcher
        self.sleep = sleep
        self._log = log
        self.sent = []
        self.room = None
        self.password = None

    def log(self, msg):
        if self._log:
            self._log(msg)
        try:
            os.makedirs(self.data_dir, exist_ok=True)
            with open(os.path.join(self.data_dir, "qufu_chaojing.log"), "a", encoding="utf-8") as f:
                f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
        except OSError:
            pass

    def send(self, cmd, wait=4.0):
        if SPEECH_RE.match(cmd):
            raise ChaojingError("禁止发言指令: %s" % cmd)
        self.sent.append(cmd)
        self.log(">>> " + cmd)
        out = self.bot.send(cmd, wait=wait) or ""
        if "系统喘气中" in out:
            self.sleep(2.0)
            out = self.bot.send(cmd, wait=wait) or ""
        name = room_name(out)
        if name:
            self.room = name
        # 集成到练功时，外层已逐条检查验证码，并区分抄经工号图片。
        if is_fullme_challenge(out):
            self.solve_fullme()
        return out

    def solve_fullme(self):
        solver = self.fullme_solver
        if solver is None:
            from common import fullme
            solver = fullme.solve_fullme
        self.log("fullme challenge; solving")
        return bool(solver(self.bot))

    def look(self):
        return self.send("look", wait=3.0)

    def where(self):
        self.look()
        return self.room

    # ---------------- supplies ----------------
    def ensure_supplies(self):
        hp = parse_hp_food(self.send("hp", wait=3.0))
        inv = ""
        if hp.get("食物", 999) < FOOD_LOW or hp.get("饮水", 999) < WATER_LOW:
            inv = self.send("i", wait=3.0)
        for _ in range(6):
            if hp.get("食物", 999) >= FOOD_LOW:
                break
            cmd = "eat jitui" if "Jitui" in inv else ("eat bone" if "Bone" in inv else None)
            if not cmd:
                break
            self.send(cmd, wait=2.5)
            hp = parse_hp_food(self.send("hp", wait=3.0))
        for _ in range(6):
            if hp.get("饮水", 999) >= WATER_LOW:
                break
            cmd = "drink jiudai" if "Jiudai" in inv else ("drink pot" if "Pot" in inv else None)
            if not cmd:
                break
            self.send(cmd, wait=2.5)
            hp = parse_hp_food(self.send("hp", wait=3.0))
        self.log("supplies: %s" % hp)
        return hp

    def deposit(self):
        for _ in range(3):
            val = parse_deposit(self.send("score 存款", wait=3.0))
            if val is not None:
                return val
            self.sleep(2.0)
        return None

    # ---------------- travel ----------------
    def walk(self, steps):
        for d in steps:
            self.send(d, wait=3.0)
        return self.room

    def carriage(self, dest):
        self.send("gu " + dest, wait=4.0)
        self.send("qu " + dest, wait=4.0)
        for _ in range(15):
            self.sleep(3.0)
            out = self.send("xia", wait=4.0)
            if self.room and self.room != "马车" and ("到达了目的地" in out or "走了下来" in out
                                                    or "马车行" in (self.room or "")):
                return True
            if self.room and "马车行" in self.room:
                return True
        raise ChaojingError("马车未能到达 " + dest)

    def node_walk(self, name, expect=None):
        out = self.send("node walk " + name, wait=25.0)
        if expect:
            for _ in range(8):
                if self.room == expect and "顺利到达" in out:
                    break
                if self.room == expect:
                    break
                self.sleep(3.0)
                out += self.look()
            if self.room != expect:
                raise ChaojingError("node walk %s 未到达 %s（当前 %s）" % (name, expect, self.room))
        return out

    def go_yangzhou_square_from_carriage(self):
        # 扬州 中原马车行 -e-> 春来茶馆 -e-> 南大街 -n-> ... 中央广场
        self.send("e", wait=3.0)
        self.send("e", wait=3.0)
        for _ in range(4):
            if self.room == "中央广场":
                return
            self.send("n", wait=3.0)
        self.where()
        if self.room != "中央广场":
            raise ChaojingError("未能到达扬州中央广场（当前 %s）" % self.room)

    def travel_to_temple(self):
        room = self.where()
        self.log("start room: %s" % room)
        if room == "石门寺":
            return
        if room == "经石峪":
            self.node_walk("sjy_sms", expect="石门寺")
            return
        if room == "京兆府侧厅":
            self.walk(SIDE_TO_CARRIAGE)
            self.where()
            if self.room != "关中马车行":
                raise ChaojingError("未能到达长安马车行（当前 %s）" % self.room)
        if self.room == "关中马车行":
            self.carriage("yangzhou")
        if self.room == "中原马车行":
            self.go_yangzhou_square_from_carriage()
        if self.room != "中央广场":
            raise ChaojingError("不在扬州中央广场，无法走 yz_cj（当前 %s）" % self.room)
        self.node_walk("yz_cj", expect="石门寺")

    def travel_back_to_side_hall(self):
        room = self.where()
        if room == "京兆府侧厅":
            return
        if room == "经石峪":
            self.node_walk("sjy_sms", expect="石门寺")
            room = self.room
        if room == "石门寺":
            self.node_walk("cj_yz", expect="中央广场")
            room = self.room
        if room == "中原马车行":
            self.carriage("changan")
            room = self.room
        if room == "中央广场":
            # 中央广场 -s-> 南大街(赌场) -s-> 南大街(春来茶馆) -w-> 春来茶馆 -w-> 中原马车行
            # 2026-12-30 12:25 实测：只向南一步时西边是赌场。
            self.send("s", wait=3.0)
            self.send("s", wait=3.0)
            self.send("w", wait=3.0)
            self.send("w", wait=3.0)
            if self.room != "中原马车行":
                self.where()
            if self.room != "中原马车行":
                raise ChaojingError("未能回到扬州马车行（当前 %s）" % self.room)
            self.carriage("changan")
        if self.room == "关中马车行":
            self.walk(CARRIAGE_TO_SIDE)
        self.where()
        if self.room != "京兆府侧厅":
            raise ChaojingError("未能回到京兆府侧厅（当前 %s）" % self.room)

    # ---------------- job ----------------
    def read_password(self, text, previous_wrong=None):
        url = extract_job_url(text)
        if not url:
            return None
        fetcher = self.image_fetcher
        if fetcher is None:
            from common import fullme
            fetcher = lambda u: fullme.fetch_captcha_frames(u, frames=3)
        try:
            images = fetcher(url)
        except Exception as e:
            self.log("fetch job image failed: %s" % type(e).__name__)
            return None
        try:
            d = os.path.join(self.data_dir, "captcha_debug")
            os.makedirs(d, exist_ok=True)
            for i, img in enumerate(images or []):
                with open(os.path.join(d, "qufu-job-%s-%d.jpg" % (time.strftime("%H%M%S"), i)), "wb") as f:
                    f.write(img)
        except OSError:
            pass
        reader = self.password_reader or (lambda imgs, prev: recognize_password(imgs, self.data_dir, prev))
        ans = reader(images, previous_wrong)
        self.log("job password recognized: %s" % (ans or "(none)"))
        return ans or None

    def accept_job(self, previous_wrong=None):
        out = self.send("ask sengren about job", wait=5.0)
        if not extract_job_url(out):
            out += self.send("ask sengren about 工号", wait=4.0)
        pw = self.read_password(out, previous_wrong)
        self.password = pw
        return pw, out

    def copy_sutra(self, max_wait=150.0):
        out = self.send("write jing", wait=4.0)
        start = time.time()
        while not write_finished(out) and time.time() - start < max_wait:
            self.sleep(6.0)
            out = self.send("write jing", wait=4.0)
        return write_finished(out)

    def report(self, password):
        out = self.send("ask sengren about done", wait=4.0)
        if classify_report(out) == "paid":
            return "paid", out
        out = self.send("report " + password, wait=4.0)
        return classify_report(out), out

    def run_round(self, max_attempts=3):
        self.ensure_supplies()
        wrong = []
        for attempt in range(max_attempts):
            if self.where() != "石门寺":
                raise ChaojingError("不在石门寺（当前 %s）" % self.room)
            pw, _ = self.accept_job(previous_wrong=wrong)
            if not pw:
                self.log("password not recognized; aborting attempt")
                return {"ok": False, "reason": "password_unrecognized"}
            self.node_walk("sms_sjy", expect="经石峪")
            if not self.copy_sutra():
                self.node_walk("sjy_sms", expect="石门寺")
                return {"ok": False, "reason": "copy_timeout"}
            self.node_walk("sjy_sms", expect="石门寺")
            st, out = self.report(pw)
            if st == "paid":
                dep = self.deposit()
                self.log("paid; deposit=%s" % dep)
                return {"ok": True, "password": pw, "deposit_silver": dep, "attempts": attempt + 1}
            self.log("report %s -> %s" % (pw, st))
            wrong.append(pw)
        return {"ok": False, "reason": "report_failed", "wrong": wrong}


def main(argv=None):
    """独立抄经与持续练功共用同一角色目录的锁。"""
    import argparse as _argparse
    pre = _argparse.ArgumentParser(add_help=False)
    pre.add_argument("action", nargs="?")
    known, _ = pre.parse_known_args(argv)
    if known.action not in ("run", "deposit"):
        return _main(argv)
    directory = os.path.realpath(os.environ.get("OPENXKX_DIR") or DATA_DIR)
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, "continuous_train.lock"), "a+") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("该角色已有持续练功或抄经进程，未启动抄经。请先停止现有进程。", file=sys.stderr)
            return 3
        return _main(argv)


def _main(argv=None):
    ap = argparse.ArgumentParser(description="曲阜石门寺抄经")
    sub = ap.add_subparsers(dest="cmd")
    rp = sub.add_parser("run")
    rp.add_argument("--rounds", type=int, default=1)
    rp.add_argument("--no-travel", action="store_true", help="假定已在石门寺")
    rp.add_argument("--no-return", action="store_true", help="完成后不回长安侧厅")
    rp.add_argument("--target-silver", type=float, default=0, help="存款达到该白银数即停止")
    sub.add_parser("deposit")
    args = ap.parse_args(argv)
    from base.bot import Bot
    cb = ChaojingBot(Bot())
    if args.cmd == "deposit":
        print(json.dumps({"deposit_silver": cb.deposit()}, ensure_ascii=False))
        return 0
    if args.cmd != "run":
        ap.print_help()
        return 1
    results = []
    try:
        if not args.no_travel:
            cb.travel_to_temple()
        for _ in range(max(1, args.rounds)):
            if args.target_silver:
                dep = cb.deposit()
                if dep is not None and dep >= args.target_silver:
                    break
            res = cb.run_round()
            results.append(res)
            if not res.get("ok"):
                break
        if not args.no_return:
            cb.travel_back_to_side_hall()
    except ChaojingError as e:
        results.append({"ok": False, "error": str(e), "room": cb.room})
    print(json.dumps({"results": results, "room": cb.room, "sent": len(cb.sent)}, ensure_ascii=False, indent=1))
    return 0 if results and all(r.get("ok") for r in results) else 2


if __name__ == "__main__":
    sys.exit(main())
