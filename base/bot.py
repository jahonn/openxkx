#!/usr/bin/env python3
"""PKUXKX automation layer on top of the mud.py background daemon.

The daemon (mud.py start) owns the telnet connection and writes every byte of
interaction to session.log. This module tails that log, runs regex triggers,
sends commands through the daemon's control socket with throttling and a
speech guard, detects disconnects and logs back in (password never logged).

CLI:
  bot.py do "cmd1" "cmd2" ... [--wait S] [--allow-speech]   send commands, print replies
  bot.py learn TEACHER SKILL... [--target N] [--bed "cmds"] [--back "cmds"]
  bot.py status
  bot.py login          reconnect + login if disconnected

Can be imported as base.bot / run as python3 -m base.bot, or executed
directly (python3 base/bot.py). Runtime files (session.log, ctl.sock,
account.json, bot.log, ...) live in the repository root by default; set
OPENXKX_DIR to use another directory.
"""
import json, os, re, shlex, socket, sys, time, threading

# The base bot lives in base/, so the repository root is one level up.
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from base.triggers import TriggerEngine

DIR = os.environ.get("OPENXKX_DIR") or REPO_ROOT
BASE_DIR = DIR  # runtime data directory (repository root by default)
# The client is located relative to the code, not the (overridable) data directory.
MUD_PY = os.path.join(REPO_ROOT, "client", "mud.py")
LOG = os.path.join(DIR, "session.log")
SOCK = os.path.join(DIR, "ctl.sock")
ACC = os.path.join(DIR, "account.json")
BOTLOG = os.path.join(DIR, "bot.log")

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][A-Za-z0-9]")
SPEECH_RE = re.compile(r"^\s*(chat|qq|rumou?r|say|tell|shout|reply|whisper|emote|party|menpai|family)\b\s*\*?", re.I)
# Only daemon-level markers. Do NOT match in-game text such as "<断线一分钟>" shown
# next to other players, which previously caused false reconnects.
DISCONNECT_RE = re.compile(r"^===== \[.*\] (connection closed by server|daemon stopped) =====", re.M)


def strip(s):
    return ANSI_RE.sub("", s)


def ts():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def ctl(req, timeout=60):
    c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    c.settimeout(timeout)
    c.connect(SOCK)
    c.sendall(json.dumps(req).encode("utf-8") + b"\n")
    data = b""
    while True:
        chunk = c.recv(65536)
        if not chunk:
            break
        data += chunk
    c.close()
    return json.loads(data.decode("utf-8"))


class SpeechBlocked(Exception):
    pass


class Bot:
    def __init__(self, min_gap=1.2, quiet=1.2, auto_reconnect=True, allow_speech=False):
        self.min_gap = min_gap
        self.quiet = quiet
        self.auto_reconnect = auto_reconnect
        self.allow_speech = allow_speech
        self.last_send = 0.0
        self.offset = os.path.getsize(LOG) if os.path.exists(LOG) else 0
        self.engine = TriggerEngine(self)
        self.queue = []
        self.paused = False          # set while sleeping / during prompts
        self.disconnected = False
        self.asleep = False
        self.install_default_triggers()

    # ---------- logging ----------
    def note(self, msg):
        with open(BOTLOG, "a", encoding="utf-8") as f:
            f.write(f"[{ts()}] {msg}\n")

    # ---------- log tail ----------
    def pull(self):
        """Read new bytes from session.log, feed triggers, return stripped text."""
        with open(LOG, "rb") as f:
            f.seek(self.offset)
            data = f.read()
        self.offset += len(data)
        text = strip(data.decode("utf-8", "replace"))
        if text:
            if DISCONNECT_RE.search(text):
                self.disconnected = True
            # Track sleep: while asleep the server ignores every command, so an empty
            # reply must not be mistaken for a dead link.
            for line in text.splitlines():
                if "进入了梦乡" in line or "开始睡觉" in line:
                    self.asleep = True
                elif "一觉醒来" in line or "醒来" in line:
                    self.asleep = False
            self.engine.feed(text)
        return text

    @staticmethod
    def _reply_complete(buf):
        lines = [l for l in buf.splitlines() if l.strip()]
        if not lines:
            return False
        if not lines[-1].lstrip().startswith(">"):
            return False
        # A lone ">" is usually the tail of the previous reply arriving late;
        # treat it as incomplete unless some content precedes it.
        content = [l for l in lines if not l.lstrip().startswith(">")]
        return bool(content)

    def _settle_late_reply(self, maxwait=2.5):
        """Before sending, absorb a previous reply that is still arriving late.

        If output arrived recently and does not yet end with the '>' prompt, the
        previous reply is probably incomplete; wait for the rest so it is not
        mistaken for the reply to the command we are about to send.
        """
        try:
            age = time.time() - os.path.getmtime(LOG)
            with open(LOG, "rb") as f:
                f.seek(max(0, os.path.getsize(LOG) - 400))
                tail = strip(f.read().decode("utf-8", "replace"))
        except OSError:
            return
        if age > 4.0 or self._reply_complete(tail):
            return
        end = time.time() + maxwait
        while time.time() < end:
            time.sleep(0.15)
            self.pull()
            try:
                with open(LOG, "rb") as f:
                    f.seek(max(0, os.path.getsize(LOG) - 400))
                    tail = strip(f.read().decode("utf-8", "replace"))
            except OSError:
                return
            if self._reply_complete(tail):
                return

    def wait_output(self, maxwait=6.0, until=None, quiet=None):
        quiet = self.quiet if quiet is None else quiet
        end = time.time() + maxwait
        buf = ""
        last = time.time()
        while time.time() < end:
            new = self.pull()
            if new:
                buf += new
                if self._server_text(new):
                    last = time.time()
                if until and re.search(until, buf):
                    # small grace to catch trailing lines
                    time.sleep(0.3)
                    buf += self.pull()
                    return buf
            elif self._server_text(buf) and time.time() - last >= quiet:
                # Server replies can arrive in chunks separated by >quiet seconds on a
                # slow link.  Every reply ends with the ">" prompt; if we have not seen it
                # yet, keep waiting (bounded by maxwait) instead of returning a partial or
                # stale reply that then shifts onto the next command.
                if self._reply_complete(buf) or time.time() - last >= max(quiet * 3, 2.0):
                    return buf
            time.sleep(0.15)
        return buf

    # ---------- sending ----------
    def _raw_send(self, line, secret=False):
        return ctl({"op": "send", "lines": [line], "secret": secret, "gap": 0})

    @staticmethod
    def _server_text(out):
        return "".join(l for l in out.splitlines() if not l.strip().startswith(">>> ") and not l.strip().startswith("=====")).strip()

    def check_stall(self):
        """Detect a wall-clock jump (host suspended / process frozen). The TCP link is
        almost certainly dead afterwards even if the daemon has not noticed yet."""
        now = time.time()
        last = getattr(self, "_last_tick", now)
        self._last_tick = now
        if now - last > 180:
            self.note("wall-clock jump of %ds detected (suspend/freeze); forcing reconnect" % int(now - last))
            self.disconnected = True
            self._force_next_reconnect = True
        return self.disconnected

    def _since_last_connect(self):
        """Text written to session.log since the latest daemon connect marker."""
        try:
            with open(LOG, "rb") as f:
                data = f.read().decode("utf-8", "replace")
        except OSError:
            return ""
        i = data.rfind("connected mud.pkuxkx.net")
        return data[i:] if i >= 0 else data[-6000:]

    def _at_login_prompt(self, text):
        """True only if the latest login prompt has not been followed by a successful login."""
        i = max(text.rfind("英文名字"), text.rfind("请输入密码"))
        if i < 0:
            return False
        after = text[i:]
        return not re.search(r"重新连线完毕|连线进入|上次连线|明显的出口", after)

    @staticmethod
    def _extract_late_reply(probe_out):
        """Extract a delayed reply to the previous command if it arrived before
        probe_alive()'s own `look` room output."""
        lines = [l for l in (probe_out or "").splitlines()
                 if not l.strip().startswith(">>> ") and not l.strip().startswith("=====")]
        text = "\n".join(lines).strip()
        if not text:
            return ""
        m = re.search(r"(?:^|\n)>[^\n]*", text)
        if not m:
            return ""
        same_line_after = m.group(0).lstrip("\n>").strip()
        after = text[m.end():].strip()
        if not (same_line_after or after):
            return ""
        before = text[:m.start()].strip()
        if not before:
            return ""
        # Never mistake `look`'s own room description (followed by stray chat) for a late reply.
        if re.search(r"这里(?:明显的|唯一的)?(?:出口|方向)有|这里没有任何明显的出路", before):
            return ""
        return before + "\n>"

    UNCONSCIOUS_RE = re.compile(r"眼前一黑|濒临昏迷|送入「太极真意阁」|昏倒在地|陷入昏迷|你现在正昏迷")
    AWAKE_RE = re.compile(
        r"内力缓缓聚拢|伤势已大为好转|慢慢醒了过来|清醒了过来|苏醒过来|睁开眼睛|你慢慢睁开双眼"
        r"|太极真意阁 -|这里(?:明显的|唯一的)?(?:出口|方向)有"
    )

    def is_unconscious(self, text=None):
        """True if recent log text shows unconsciousness/rescue with no subsequent wake-up."""
        src = self._since_last_connect() if text is None else (text or "")
        last_ko = None
        for m in self.UNCONSCIOUS_RE.finditer(src):
            last_ko = m
        if not last_ko:
            return False
        after = src[last_ko.end():]
        return not bool(self.AWAKE_RE.search(after))

    def wait_until_awake(self, maxwait=120.0):
        """Wait for an unconscious/rescued character to wake up without restarting mud.py.

        Stops immediately if the server actually closed the TCP connection so reconnect
        is not delayed by the full unconscious wait.
        """
        self.note("character unconscious/rescued; waiting to wake instead of restarting daemon")
        deadline = time.monotonic() + maxwait
        last_probe = time.monotonic()
        while time.monotonic() < deadline:
            if not self.daemon_alive() or not self.connected():
                self.note("connection closed while unconscious; reconnecting")
                return False
            self.pull()
            if not self.is_unconscious():
                if self.probe_alive():
                    self.note("character woke up; link alive")
                    self._last_tick = time.time()
                    return True
            elif time.monotonic() - last_probe >= 10.0:
                last_probe = time.monotonic()
                if self.probe_alive():
                    self.note("character responsive during unconscious wait; link alive")
                    self._last_tick = time.time()
                    return True
            time.sleep(3.0)
        return self.probe_alive()

    def probe_alive(self):
        self._last_probe_out = ""
        try:
            if not self.daemon_alive() or not self.connected():
                return False
            self._raw_send("look")  # look has no cooldown; time output can be delayed
        except OSError:
            return False
        out = self.wait_output(4.0, quiet=0.6)
        self._last_probe_out = out
        return bool(self._server_text(out))

    def send(self, cmd, wait=6.0, until=None, allow_speech=None, secret=False, quiet=None):
        allow = self.allow_speech if allow_speech is None else allow_speech
        if SPEECH_RE.match(cmd) and not allow:
            self.note(f"BLOCKED speech command: {cmd.split()[0]}")
            raise SpeechBlocked(cmd)
        gap = time.time() - self.last_send
        if gap < self.min_gap:
            time.sleep(self.min_gap - gap)
        self.pull()  # discard unrelated output? no: keep it, but return only reply
        self._settle_late_reply()
        try:
            resp = self._raw_send(cmd, secret)
            if isinstance(resp, dict) and not resp.get("ok", True):
                self.disconnected = True
        except OSError:
            self.disconnected = True
        self.last_send = time.time()
        out = self.wait_output(wait, until, quiet)
        self.check_stall()
        if (self.auto_reconnect and not secret and not self.disconnected
                and not getattr(self, "asleep", False)
                and not self._server_text(out) and not SPEECH_RE.match(cmd)):
            # Unconscious / sect-rescued characters get silent replies to look/hpbrief
            # for ~60s; wait for wake-up instead of declaring link dead and restarting mud.py.
            if self.is_unconscious():
                if self.wait_until_awake():
                    self.disconnected = False
                else:
                    self.note("no reply to %r after unconscious wait; link dead" % cmd)
                    self.disconnected = True
            # Link may be half-open (daemon still thinks it is connected, e.g. after
            # the host was suspended): probe with a harmless command.
            elif not self.probe_alive():
                self.note("no reply to %r and probe failed; link dead" % cmd)
                self.disconnected = True
            else:
                late = self._extract_late_reply(getattr(self, "_last_probe_out", ""))
                if late:
                    out = (out + "\n" + late) if out else late
        if "你说话太快" in out:
            time.sleep(2.0)
            self._raw_send(cmd, secret)
            self.last_send = time.time()
            out += self.wait_output(wait, until, quiet)
        if self.disconnected and self.auto_reconnect:
            force = getattr(self, "_force_next_reconnect", False)
            self._force_next_reconnect = False
            if self.reconnect(force=force):
                self._raw_send(cmd, secret)
                self.last_send = time.time()
                out += self.wait_output(wait, until, quiet)
        return out

    def do(self, cmds, **kw):
        res = []
        for c in cmds:
            res.append((c, self.send(c, **kw)))
        return res

    def enqueue(self, *cmds):
        self.queue.extend(cmds)

    def run_queue(self, **kw):
        out = []
        while self.queue:
            c = self.queue.pop(0)
            out.append((c, self.send(c, **kw)))
        return out

    # ---------- reconnect ----------
    def daemon_alive(self):
        try:
            return ctl({"op": "status"}, 5).get("ok", False)
        except OSError:
            return False

    def connected(self):
        try:
            st = ctl({"op": "status"}, 5)
            return st.get("connected", True)
        except OSError:
            return False

    def reconnect(self, force=False):
        """Reconnect the telnet link if needed and log in again."""
        acc = json.load(open(ACC))
        if not force:
            try:
                st = ctl({"op": "status"}, 5)
                if st.get("ok") and st.get("last_rx_age", 0) > 120:
                    self.note(f"reconnect: stale socket (last_rx_age={st.get('last_rx_age', 0):.0f}s); forcing restart")
                    force = True
            except OSError:
                pass
        self.note(f"reconnect: start (force={force})")
        if force or not self.daemon_alive():
            os.system(f"cd {shlex.quote(DIR)} && {shlex.quote(sys.executable)} {shlex.quote(MUD_PY)} stop >/dev/null 2>&1; sleep 1; {shlex.quote(sys.executable)} {shlex.quote(MUD_PY)} start {acc.get('host','mud.pkuxkx.net')} {acc.get('port',8081)} >/dev/null 2>&1")
            time.sleep(3)
            self.offset = max(0, os.path.getsize(LOG) - 4096)
        elif not self.connected():
            ctl({"op": "reconnect"})
            time.sleep(2)
        self.disconnected = False
        banner = self.wait_output(8, until="英文名字|UTF8")
        if "UTF8" in banner and "英文名字" not in banner:
            self._raw_send("2"); time.sleep(1.5)
            banner += self.wait_output(5)
        pre = banner + self._since_last_connect()
        at_login = self._at_login_prompt(pre)
        if not at_login:
            # No login prompt: we are (or were) in game. Never send credentials as
            # commands. Probe; if asleep, wait for the wake-up message.
            if self.probe_alive():
                self.note("reconnect: already in game, link alive; skip login")
                self.pull(); self.disconnected = False; self._last_tick = time.time()
                return True
            if getattr(self, "asleep", False):
                w = self.wait_output(40.0, until="醒来", quiet=5.0)
                if self._server_text(w) or self.probe_alive():
                    self.note("reconnect: was asleep, link alive; skip login")
                    self.pull(); self.disconnected = False; self._last_tick = time.time()
                    return True
            if self.is_unconscious():
                if self.wait_until_awake():
                    self.note("reconnect: was unconscious, link alive; skip restart")
                    self.pull(); self.disconnected = False; self._last_tick = time.time()
                    return True
            if not force:
                # link unresponsive and no login prompt: restart daemon fully and log in
                self.note("reconnect: link unresponsive without login prompt; restarting daemon")
                return self.reconnect(force=True)
            self.note("reconnect: FAILED (no login prompt after daemon restart)")
            self.disconnected = True
            return False
        self._raw_send(acc["id"]); time.sleep(1.5)
        out = self.wait_output(5)
        self._raw_send(acc["password"], secret=True); time.sleep(2.5)
        out += self.wait_output(8)
        # possible "already online / reconnect" prompts: answer y
        for _ in range(3):
            if re.search(r"\(y/n\)|y/n|是否|赶出去", out) and not re.search(r"【经验】|连线完毕|连线进入", out):
                self._raw_send("y"); time.sleep(1.5)
                out += self.wait_output(6)
            else:
                break
        # dismiss MXP check if present
        if "<SUPPORT>" in out or "MXP" in out:
            self._raw_send(""); time.sleep(1.0)
            out += self.wait_output(3)
        logged = bool(re.search(r"重新连线完毕|连线进入|上次连线", out)) and "密码错误" not in out
        # Verify with a real in-game response instead of trusting a bare prompt.
        verified = False
        for _ in range(2):
            try:
                self._raw_send("look")
            except OSError:
                break
            v = self.wait_output(5.0, until="出口|这里", quiet=0.8)
            if re.search(r"明显的出口|这里", v):
                verified = True
                break
            if "英文名字" in v or "输入密码" in v:
                break
        ok = verified and "密码错误" not in out
        self.note(f"reconnect: {'ok' if ok else 'FAILED'} (login_msg={logged}, verified={verified})")
        # The daemon-stop marker written by our own restart must not trigger yet another reconnect.
        self.pull()
        if not ok and not force and "密码错误" not in out:
            self.note("reconnect: retrying with force=True after failed login on existing socket")
            return self.reconnect(force=True)
        self.disconnected = not ok
        self._last_tick = time.time()
        return ok

    def hpbrief(self):
        """Query compact hpbrief (avoids hp throttle). Returns dict or {}."""
        out = self.send("hpbrief", wait=4.0, until=r"#\d+,\d+,\d+", quiet=0.6)
        lines = re.findall(r"#(-?\d+),(-?\d+),(-?\d+),(-?\d+),(-?\d+),(-?\d+)", out)
        if len(lines) >= 2:
            exp, pot, max_nl, nl, max_jl, jl = map(int, lines[-2])
            max_qi, eff_qi, qi, max_jing, eff_jing, jing = map(int, lines[-1])
            return {
                "exp": exp, "pot": pot,
                "max_neili": max_nl, "neili": nl,
                "max_jingli": max_jl, "jingli": jl,
                "max_qi": max_qi, "eff_qi": eff_qi, "qi": qi,
                "max_jing": max_jing, "eff_jing": eff_jing, "jing": jing,
            }
        return {}

    def ensure_online(self):
        """Verify live response via time command (no cooldown); force reconnect if socket hung."""
        if self.daemon_alive() and self.connected():
            out = self.send("look", wait=5.0, quiet=0.6)  # time replies can lag; look is immediate
            reply = " ".join(l for l in out.splitlines() if not l.strip().startswith(">>>")).strip()
            if reply:
                return True
        return self.reconnect(force=True)

    # ---------- parsing helpers ----------
    @staticmethod
    def parse_hp(text):
        d = {}
        for key in ["精神", "气血", "食物", "饮水", "精力", "内力", "潜能", "经验"]:
            m = re.findall(rf"【{key}】\s*(\d+)\s*(?:/\s*(\d+))?", text)
            if m:
                cur, mx = m[-1]
                d[key] = int(cur)
                if mx:
                    d[key + "上限"] = int(mx)
        return d

    @staticmethod
    def parse_skills(text):
        d = {}
        for m in re.finditer(r"\(([a-z][a-z\-]+)\)\s*│[^│]*│\s*([0-9.]+)\s*/\s*([0-9-]+)", text):
            d[m.group(1)] = float(m.group(2))
        return d

    def hp(self):
        return self.parse_hp(self.send("hp", until="【状态】"))

    def skills(self, tries=4):
        for i in range(tries):
            out = self.send("skills", until="技能槽位|刚查看过")
            d = self.parse_skills(out)
            if d:
                self.last_skills = d
                return d
            time.sleep(3 + 2 * i)
        return getattr(self, "last_skills", {})

    # ---------- default triggers ----------
    def install_default_triggers(self):
        e = self.engine
        e.add("too_fast", r"你说话太快", None, cooldown=0.5, group="system")
        e.add("disconnect", DISCONNECT_RE.pattern, None, cooldown=5, group="system")
        e.add("tired", r"太累了|精神不济|没有精神", None, cooldown=1, group="learn")
        e.add("hungry", r"你饿|肚子.*饿|饥", None, cooldown=30, group="supply")
        e.add("thirsty", r"你渴|口渴", None, cooldown=30, group="supply")
        e.add("low_hp", r"你(似乎|已经)?(受伤|快不行)|气血.*不足|奄奄一息", None, cooldown=10, group="combat")
        e.add("verify", r"验证码|请输入.*验证|图片验证", lambda b, m, l: b.note("VERIFY prompt seen: " + l.strip()),
              cooldown=10, group="system")

    # ---------- state machines ----------
    def sleep_recover(self, to_bed, back, maxwait=90):
        """Walk to bed, sleep, wait for wake-up, walk back."""
        for c in to_bed:
            self.send(c, wait=4)
        out = self.send("sleep", wait=4)
        if "这里不是你能睡的地方" in out:
            self.note("sleep aborted: wrong room")
            return False
        if "刚睡过" in out or "睡不着" in out:
            time.sleep(15)
            out = self.send("sleep", wait=4)
        if not re.search(r"睡觉|梦乡|睡", out):
            self.note("sleep may have failed: " + out.strip()[-200:])
        end = time.time() + maxwait
        woke = False
        buf = out
        while time.time() < end:
            time.sleep(1)
            new = self.pull()
            buf += new
            if "醒来" in buf:
                woke = True
                break
        if not woke:
            self.note("sleep: no wake message within timeout")
        time.sleep(1)
        for c in back:
            self.send(c, wait=4)
        return woke

    def supply_check(self, hp=None, food_cmds=("eat ye guo",), drink_cmds=("drink",)):
        """Eat/drink when food or water is low. Returns actions taken."""
        hp = hp or self.hp()
        acts = []
        if hp.get("食物", 999) < hp.get("食物上限", 300) * 0.4:
            for c in food_cmds:
                self.send(c); acts.append(c)
        if hp.get("饮水", 999) < hp.get("饮水上限", 300) * 0.4:
            for c in drink_cmds:
                self.send(c); acts.append(c)
        return acts

    def learn_loop(self, teacher, skills, target=5, to_bed=("s", "e"), back=("w", "n"),
                   per_cmd=5, max_rounds=200, food_cmds=("get ye guo", "eat ye guo"),
                   drink_cmds=("drink",)):
        """Learn each skill up to target. Sleeps when tired, returns when awake."""
        history = []
        levels = self.skills()
        capped = set()
        fails = {}
        for rnd in range(max_rounds):
            pending = [s for s in skills if levels.get(s, 0) < target and s not in capped]
            if not pending:
                break
            s = pending[0]
            out = self.send(f"xue {teacher} for {s} {per_cmd}", wait=5)
            history.append((s, out.strip()))
            if re.search(r"太累了|精神不济|精神不够", out):
                self.note(f"tired while learning {s}; going to sleep")
                self.sleep_recover(to_bed, back)
                hp = self.hp()
                self.supply_check(hp, food_cmds, drink_cmds)
                continue
            if re.search(r"只能学到|不能再学|无法再|缺乏实战经验|无法领会|火候不够|正气不够|道德", out):
                capped.add(s)
                self.note(f"{s} capped by teacher: {out.strip()[-80:]}")
                continue
            if "进步" in out:
                fails[s] = 0
                levels[s] = levels.get(s, 0) + 1  # estimate; verified by skills below
            else:
                fails[s] = fails.get(s, 0) + 1
                if fails[s] >= 4:
                    self.note(f"{s}: no progress 4 times, stopping loop. last: {out.strip()[-120:]}")
                    break
            if levels.get(s, 0) >= target - 1 or rnd % 4 == 3:
                fresh = self.skills()
                if fresh:
                    levels.update(fresh)
        levels = self.skills()
        return levels, history


def main():
    a = sys.argv[1:]
    if not a:
        print(__doc__); return
    op = a[0]
    allow = "--allow-speech" in a
    a = [x for x in a if x != "--allow-speech"]
    wait = 6.0
    if "--wait" in a:
        i = a.index("--wait"); wait = float(a[i + 1]); del a[i:i + 2]
    b = Bot(allow_speech=allow)
    if op == "do":
        for c, out in b.do(a[1:], wait=wait):
            print(out, end="" if out.endswith("\n") else "\n")
    elif op == "status":
        print(json.dumps({"daemon": b.daemon_alive(), "connected": b.connected()}))
    elif op == "login":
        print("reconnected" if b.reconnect() else "reconnect failed")
    elif op == "learn":
        teacher = a[1]; skills = []
        target = 5; bed = ["s", "e"]; back = ["w", "n"]
        i = 2
        while i < len(a):
            if a[i] == "--target": target = int(a[i + 1]); i += 2; continue
            if a[i] == "--bed": bed = re.split(r"[;,]+", a[i + 1]); i += 2; continue
            if a[i] == "--back": back = re.split(r"[;,]+", a[i + 1]); i += 2; continue
            skills.append(a[i]); i += 1
        lv, hist = b.learn_loop(teacher, skills, target, bed, back)
        print(json.dumps(lv, ensure_ascii=False))
        for s, o in hist:
            print(f"--- {s}: {o[-160:]}")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
