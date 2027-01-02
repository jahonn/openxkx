#!/usr/bin/env python3
"""Wudang sustainable safe practice loop for 沈青岚 (qinglanxu).

Keeps training between hourly inspections instead of exiting when a skill caps:

  * in the east 客房 (bed): sleep to restore 精血, then 空手练太极拳
    (lian cuff) while it is not blocked, then 装备青锋剑练太极剑法
    (lian sword) while it is not blocked;
  * a skill is marked blocked on 「需要提高基本功」/「修为不够」/「不能提升」;
  * when both are blocked and there is potential, walk to 紫霄殿 and
    xue guxu for cuff (基本拳法, the verified bottleneck), then practise again;
  * when both are blocked and potential is insufficient, stay safe in the 客房,
    keep supplies up and re-check periodically;
  * food low: eat carried food, otherwise go to 膳房, take food and eat;
    water low: drink carried water, otherwise drink at 龟泉 and restock
    清水葫芦 in 膳房 (龟泉 cannot fill containers);
  * always re-wield 青锋剑 when idle/stopping;
  * when offline, reconnects and logs in through the existing mud.py daemon
    (never restarts that daemon); gives up after bounded failed attempts;
  * when both martial skills reach the talent cap, continues free reading of
    the carried 华山剑谱 and stops safely when that no longer progresses;
  * never sends quest commands; backs off instead of spinning on errors or
    no progress.

Stop file: sustain.stop in the data dir. Single instance via sustain.lock.
"""
import fcntl
import json
import signal
import os
import re
import sys
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

BASE_DIR = os.environ.get("OPENXKX_DIR") or REPO_ROOT
STOP_PATH = os.path.join(BASE_DIR, "sustain.stop")
LOCK_PATH = os.path.join(BASE_DIR, "sustain.lock")

FOOD_LOW = 120
WATER_LOW = 120
SUPPLY_TARGET = 240        # once resupply starts, refill beyond the low-water/food trigger
SUPPLY_RETRIES = 2
SUPPLY_RETRY_WAIT = 120     # seconds to wait in 客房 if 膳房 is temporarily empty
POT_MIN_LEARN = 30          # below this, do not try to learn
LEARN_BATCHES = 6           # xue ... 10 per batch, per learning visit
STUDY_SWORD_BATCHES = 15    # du sword book for 12 per batch (zero potential)
DODGE_BATCHES = 10          # lian dodge 15 per batch (zero potential)
TUNA_BATCHES = 6            # tuna 100 per batch (zero potential)
IDLE_RECHECK = 15 * 60      # both blocked & no potential: recheck interval
CAIQI_COOLDOWN_OK = 10 * 60 # wait before next free 子午采气 after success
CAIQI_COOLDOWN_RETRY = 5 * 60 # backoff after refused/failed free 采气
IDLE_SLEEP = 60             # check supplies/time every minute so 2-min 子/午 window is not missed
CHA_GAP = 12.0              # cha/skills share a throttle (「你不是刚查看过吗？」) of up to ~11 s
CHA_TRIES = 4
SHORT_RETRY = 60            # unconfirmed learning outcome: retry soon, not after IDLE_RECHECK
UNKNOWN_LIMIT = 3           # consecutive unconfirmed outcomes before the long backoff
LEARN_FAIL_LIMIT = 2        # consecutive confirmed no-progress learnings before the long backoff
OFFLINE_WAIT = 20
HP_GAP = 7.0

FOOD_ITEMS = ("shanhu baicai", "furong huagu", "basi shanyao", "nuomi zhou")
DRINK_ITEMS = ("qingshui hulu", "pot")

BLOCK_TEXTS = ("需要提高基本功", "不能提升", "修为不够", "火候不够", "不能练习", "无法再提高")
# 「受限于天资，你的「太极拳」不能再提升了。」 does not contain 「不能提升」.
CAP_TEXTS = ("受限于天资", "不能再提升")
TIRED_TEXTS = ("精血不足", "体力不够", "气血不够", "太累")
NO_NEILI_TEXTS = ("内力不够", "真气不够", "内力已经枯竭", "内力不足")
OFFLINE_TEXTS = ("英文名字", "请输入密码", "connection closed", "重新连线", "Input 1 for GBK",
                 "not connected", "send failed")

ROOM_TITLES = {
    "youpeidian": "右配殿",
    "zixiaodian": "紫霄殿",
    "zuopeidian": "左配殿",
    "houtang": "后堂",
    "shanfang": "膳房",
    "qianyuan": "前院",
    "guiquan": "龟泉",
    "shifangtang": "十方堂",
    "houyuan": "后院",
    "houmen": "后门",
    "nantian": "南天门",
    "wuya": "乌鸦岭",
}

# Directed edges (verified in game logs).
EDGES = {
    ("kefang_sleep", "youpeidian"): "w",
    ("youpeidian", "kefang_sleep"): "e",
    ("youpeidian", "zixiaodian"): "w",
    ("zixiaodian", "youpeidian"): "e",
    ("zixiaodian", "zuopeidian"): "w",
    ("zuopeidian", "zixiaodian"): "e",
    ("zuopeidian", "kefang_food"): "w",
    ("kefang_food", "zuopeidian"): "e",
    ("zixiaodian", "houtang"): "n",
    ("houtang", "zixiaodian"): "s",
    ("houtang", "shanfang"): "e",
    ("shanfang", "houtang"): "w",
    ("houtang", "qianyuan"): "n",
    ("qianyuan", "houtang"): "s",
    ("qianyuan", "guiquan"): "e",
    ("guiquan", "qianyuan"): "w",
    ("zixiaodian", "shifangtang"): "s",
    ("shifangtang", "zixiaodian"): "n",
    # 乌鸦岭樟树: cuff tree raises 基本拳法 from 80 without spending 潜能.
    # Walked live 2026-12-28 21:05-21:06.
    ("qianyuan", "houyuan"): "n",
    ("houyuan", "qianyuan"): "s",
    ("houyuan", "houmen"): "n",
    ("houmen", "houyuan"): "s",
    ("houmen", "nantian"): "nw",
    ("nantian", "houmen"): "se",
    ("nantian", "shanlu_n"): "sed",
    ("shanlu_n", "nantian"): "nwu",
    ("shanlu_n", "shanlu_s"): "se",
    ("shanlu_s", "shanlu_n"): "nw",
    ("shanlu_s", "wuya"): "swu",
    ("wuya", "shanlu_s"): "ned",
}


def log(msg):
    print("[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg), flush=True)


# ---------------------------------------------------------------- parsing
def is_offline(text):
    return any(k in (text or "") for k in OFFLINE_TEXTS)


ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][A-Za-z0-9]")


def strip_ansi(text):
    return ANSI_RE.sub("", text or "")


def _last_int(pattern, text):
    m = re.findall(pattern, strip_ansi(text))
    return int(m[-1]) if m else None


def parse_hp(text):
    plain = strip_ansi(text)
    return {
        "jing": _last_int(r"【精神】\s*(\d+)", plain),
        "food": _last_int(r"【食物】\s*(\d+)", plain),
        "water": _last_int(r"【饮水】\s*(\d+)", plain),
        "pot": _last_int(r"【潜能】\s*(\d+)", plain),
        "qi": _last_int(r"【气血】\s*(\d+)", plain),
        "neili": _last_int(r"【内力】\s*(\d+)", plain),
        "max_jingli": _last_int(r"【精力】\s*\d+\s*/\s*(\d+)", plain),
        "max_neili": _last_int(r"【内力】\s*\d+\s*/\s*(\d+)", plain),
        "max_qi": _last_int(r"【气血】\s*\d+\s*/\s*(\d+)", plain),
    }


def parse_skill(text, skill_id):
    plain = strip_ansi(text)
    m = re.findall(re.escape("(" + skill_id + ")") + r"\s*│[^│]*│\s*(\d+\.\d+)/", plain)
    return float(m[-1]) if m else None


def room_of(look_text, prev=None):
    """Identify the current room from a look reply. Returns room id or None."""
    text = strip_ansi(look_text)
    titles = re.findall(r"^\s*(\S+) -(?:\s.*)?$", text, flags=re.M)
    if not titles:
        return None
    title = titles[-1]
    m = re.findall(r"这里(?:明显的|唯一的)?(?:出口|方向)有([^。]*)。", text)
    ex = m[-1] if m else ""
    if title == "客房":
        if "大通铺" in text or ("west" in ex and "east" not in ex):
            return "kefang_sleep"
        if "east" in ex and "west" not in ex:
            return "kefang_food"
        return prev if prev in ("kefang_sleep", "kefang_food") else None
    if title == "山路":
        if "southwestup" in ex:
            return "shanlu_s"
        if "northwestup" in ex and "southeast" in ex:
            return "shanlu_n"
        return None
    for rid, t in ROOM_TITLES.items():
        if t == title:
            return rid
    return None


def find_route(src, dst):
    """BFS over EDGES. Returns list of (cmd, next_room) or None."""
    if src == dst:
        return []
    queue = [(src, [])]
    seen = {src}
    while queue:
        cur, path = queue.pop(0)
        for (a, b), cmd in EDGES.items():
            if a == cur and b not in seen:
                np = path + [(cmd, b)]
                if b == dst:
                    return np
                seen.add(b)
                queue.append((b, np))
    return None


def in_game(text):
    """True if the reply ends with a normal game prompt after any login text."""
    lines = [l for l in (text or "").splitlines() if l.strip()]
    for l in reversed(lines):
        if "英文名字" in l or "请输入密码" in l or "Input 1 for GBK" in l:
            return False
        if l.strip().startswith(">"):
            return True
    return False


def cha_throttled(text):
    return "刚查看过" in (text or "")


def learn_outcome(before, after, pot_before, pot_after, last_cuff=None):
    """Classify one 基本拳法 learning visit.

    Returns "progress", "none" (confirmed no progress) or "unknown" (skill
    check throttled/unreadable and no potential evidence either way).
    A throttled `cha` (before/after None) must not be read as "no progress":
    fall back to the last known 基本拳法 level and to the potential spent.
    """
    if before is None:
        before = last_cuff
    if before is not None and after is not None:
        if after > before:
            return "progress"
        if pot_before is not None and pot_after is not None and pot_after < pot_before:
            # potential spent but level not higher: still learning happened
            return "progress"
        return "none"
    if pot_before is not None and pot_after is not None:
        return "progress" if pot_after < pot_before else "none"
    if after is not None and last_cuff is not None:
        return "progress" if after > last_cuff else "unknown"
    return "unknown"


def practice_capped(text):
    return any(k in (text or "") for k in CAP_TEXTS)


def practice_blocked(text):
    text = text or ""
    return practice_capped(text) or any(k in text for k in BLOCK_TEXTS)


def practice_tired(text):
    return any(k in (text or "") for k in TIRED_TEXTS)


def choose_practice(cuff_blocked, sword_blocked):
    """Order: 太极拳 first (空手), then 太极剑法 (持剑)."""
    if not cuff_blocked:
        return "cuff"
    if not sword_blocked:
        return "sword"
    return None


# ---------------------------------------------------------------- runtime
class Offline(Exception):
    pass


class Lost(Exception):
    pass


class SafeStop(Exception):
    pass


class Reconnect:
    """Recover login through the existing daemon only; never restart it."""

    def __init__(self, bot, control=None, account_path=None, sleep=time.sleep):
        if control is None:
            from base.bot import ctl
            control = ctl
        self.bot = bot
        self.ctl = control
        self.account_path = account_path or os.path.join(BASE_DIR, "account.json")
        self.sleep = sleep
        self.pending = False
        self.failures = 0

    def send(self, line, secret=False):
        r = self.ctl({"op": "send", "lines": [line], "secret": secret, "gap": 0})
        if not r or not r.get("ok"):
            raise Offline("reconnect send failed")

    def attempt(self):
        """Return 'ok', 'retry' or 'fatal'."""
        try:
            if not self.bot.daemon_alive():
                log("reconnect: existing mud.py daemon is not running; stopping")
                return "fatal"
            st = self.ctl({"op": "status"}, 5)
            if st.get("connected") and not self.pending:
                return "ok"
            with open(self.account_path, encoding="utf-8") as f:
                acc = json.load(f)
            self.pending = True
            self.bot.pull()
            r = self.ctl({"op": "reconnect"})
            if not r or not r.get("ok"):
                log("reconnect: daemon could not connect")
                return self.failed()
            banner = self.bot.wait_output(10, until="您的英文名字")
            if "您的英文名字" not in banner:
                log("reconnect: no login name prompt")
                return self.failed()
            self.send(acc["id"])
            out = self.bot.wait_output(8, until="输入密码")
            if "输入密码" not in out:
                log("reconnect: no password prompt; credentials not sent")
                return self.failed()
            self.send(acc["password"], secret=True)
            out = self.bot.wait_output(10, until="重新连线完毕|连线进入|密码错误|MXP|\\(y/n\\)|是否")
            if "密码错误" in out:
                log("reconnect: password rejected; stopping")
                return "fatal"
            if re.search(r"\(y/n\)", out) and not re.search("连线完毕|连线进入", out):
                if re.search("已经连线|已连线|赶出去|重新连线|重新连接", out):
                    self.send("y")
                    out = self.bot.wait_output(6, until="连线完毕|连线进入|MXP")
                else:
                    log("reconnect: unknown confirmation prompt; stopping")
                    return "fatal"
            if "MXP" in out or "<SUPPORT>" in out:
                self.send("")
                out += self.bot.wait_output(4)
            for _ in range(3):
                self.send("look")
                v = self.bot.wait_output(5, until="出口|这里|英文名字|输入密码")
                if room_of(v):
                    self.pending = False
                    self.failures = 0
                    self.bot.disconnected = False
                    log("reconnect: login verified in game")
                    return "ok"
                if "密码错误" in v:
                    return "fatal"
                if "您的英文名字" in v or "请输入密码" in v:
                    break
                if "睡" in v or "昏迷" in v or getattr(self.bot, "asleep", False):
                    self.bot.wait_output(40, until="醒来")
                self.sleep(2)
            # The character may have reconnected into an unknown room. A fresh
            # hp response still verifies login; the normal loop then stops if lost.
            if self.bot.connected():
                self.send("hp")
                v = self.bot.wait_output(5, until="【状态】")
                if parse_hp(v)["pot"] is not None and "英文名字" not in v:
                    self.pending = False
                    self.failures = 0
                    self.bot.disconnected = False
                    log("reconnect: login verified by hp")
                    return "ok"
            return self.failed()
        except SafeStop:
            raise
        except Exception as e:
            # Do not print exception contents: never risk exposing credentials.
            log("reconnect: error %s" % type(e).__name__)
            return self.failed()

    def failed(self):
        self.failures += 1
        log("reconnect: failed attempt %d/3" % self.failures)
        return "fatal" if self.failures >= 3 else "retry"


def conflicting_bots(proc_root="/proc"):
    """Find other trainers controlling the same data directory."""
    from common.chain_watch import running_bots
    found = running_bots(proc_root=proc_root, exclude_pid=os.getpid())
    conflicts = []
    for kind, pids in found.items():
        for pid in pids:
            try:
                with open(os.path.join(proc_root, str(pid), "environ"), "rb") as f:
                    env = f.read().split(b"\0")
                other = next((e.split(b"=", 1)[1].decode() for e in env
                              if e.startswith(b"OPENXKX_DIR=")), None)
                if other is None:
                    other = os.readlink(os.path.join(proc_root, str(pid), "cwd"))
            except OSError:
                if not os.path.exists(os.path.join(proc_root, str(pid))):
                    continue
                other = BASE_DIR
            if os.path.realpath(other) == os.path.realpath(BASE_DIR):
                conflicts.append((kind, pid))
    return conflicts


class Sustain:
    def __init__(self, bot, clock=time.time, sleep=time.sleep, fullme_fn=None):
        self.bot = bot
        self.clock = clock
        self.sleep = sleep
        self.fullme_fn = fullme_fn
        self.room = None
        self.cuff_blocked = False
        self.sword_blocked = False
        self.cuff_capped = False
        self.sword_capped = False
        self.last_capped = False
        self.cap_recheck = False
        self.last_levels = {}
        self.stall = 0
        self.cycles = 0
        self.idle_until = 0.0
        self.verify_supply = False
        self.switch_logged = None
        self.last_skills = {}
        self.last_cha_ok = 0.0
        self.learn_unknown = 0
        self.learn_fail = 0
        self.guarded = False
        self.fallback_failures = 0
        self.next_cap_check = 0.0
        self.sword_book_capped = False
        self.dodge_blocked = False
        self.tuna_capped = False
        self.caiqi_cooldown_until = 0.0

    # ---- io
    def send(self, cmd, wait=3.0, quiet=0.5):
        if self.guarded:
            conflicts = conflicting_bots()
            if conflicts:
                self.conflict = True
                raise SafeStop("another trainer is controlling this account: %s" % conflicts)
        out = self.bot.send(cmd, wait=wait, quiet=quiet) or ""
        if not online(self.bot):
            raise Offline(cmd)
        # Bot.disconnected is sticky when auto_reconnect is off (e.g. the daemon
        # was restarted by the existing reconnect while we slept). The link is
        # connected again, so only treat it as offline if the reply itself shows
        # a login prompt / closed link.
        if is_offline(out) and not in_game(out):
            raise Offline(cmd)
        if getattr(self.bot, "disconnected", False):
            self.bot.disconnected = False
        return out

    def look(self):
        """Identify the current room.

        A look reply can arrive after the wait and leave only the command
        marker (seen 2026-12-28 14:45: the marker was logged as an unknown
        room and the following move was treated as lost). Retry instead of
        giving up on the first unrecognized reply. A later look discards the
        late text and asks again.
        """
        last = ""
        for _ in range(3):
            out = self.send("look", wait=3.0, quiet=0.6)
            rid = room_of(out, self.room)
            if rid:
                self.room = rid
                return rid
            last = out or ""
            self.sleep(1)
        if last.strip():
            self.room = None
            log("look: unknown room: %s" % last.strip().replace("\n", " | ")[:160])
        return None

    def hp(self):
        """hp is throttled by the game (「你用HP太频繁了」): keep >= HP_GAP between calls."""
        for _ in range(4):
            gap = self.clock() - getattr(self, "last_hp", 0.0)
            if gap < HP_GAP:
                self.sleep(HP_GAP - gap)
            self.last_hp = self.clock()
            out = self.send("hp", wait=3.0, quiet=0.5)
            st = parse_hp(out)
            if st["food"] is not None and st["water"] is not None:
                self.last_hp_state = st
                return st
            if "频繁" in out:
                self.sleep(HP_GAP)
            else:
                self.sleep(2)
        if self.guarded:
            return None
        return getattr(self, "last_hp_state", None)

    def skills(self):
        """Read skill levels via cha, retrying when the game throttles it.

        cha and skills share a throttle (「你不是刚查看过吗？」, up to ~11 s).
        Returns fresh levels, or all-None values if still unreadable (never a
        stale cache, so callers can tell fresh from unreadable).
        """
        keys = ("cuff", "sword", "taiji-quan", "taiji-jian", "dodge", "tiyunzong", "force")
        for attempt in range(CHA_TRIES):
            gap = self.clock() - self.last_cha_ok
            if self.last_cha_ok and gap < CHA_GAP:
                self.sleep(CHA_GAP - gap)
            out = self.send("cha", wait=3.0, quiet=0.5)
            lv = {k: parse_skill(out, k) for k in keys}
            if any(v is not None for v in lv.values()):
                self.last_cha_ok = self.clock()
                self.last_skills = dict(lv)
                return lv
            if cha_throttled(out):
                log("cha throttled (attempt %d); waiting" % (attempt + 1))
                # Another viewer (or an unknown last read) may hold the throttle.
                if not self.last_cha_ok or self.clock() - self.last_cha_ok >= CHA_GAP:
                    self.sleep(CHA_GAP)
            else:
                self.sleep(2)
        log("cha unreadable after %d tries" % CHA_TRIES)
        return {k: None for k in keys}

    # ---- movement
    def goto(self, dst, depth=0):
        cur = self.look()
        if cur is None:
            raise Lost("unknown room")
        if cur == dst:
            return True
        route = find_route(cur, dst)
        if route is None:
            raise Lost("no route %s -> %s" % (cur, dst))
        for cmd, nxt in route:
            self.send(cmd, wait=2.5, quiet=0.5)
            here = self.look()
            if here != nxt:
                log("move %s from %s: expected %s got %s" % (cmd, cur, nxt, here))
                if here is None or depth >= 3:
                    raise Lost("move %s failed" % cmd)
                return self.goto(dst, depth + 1)
            cur = here
        log("arrived %s" % dst)
        return True

    # ---- weapons
    def unwield(self):
        return self.send("unwield qingfeng sword", wait=2.0, quiet=0.4)

    def wield(self):
        out = self.send("wield qingfeng sword", wait=2.0, quiet=0.4)
        if "没有这样东西" in out:
            log("wield: qingfeng sword not found")
        return out

    # ---- supplies
    def eat_carried(self):
        for item in FOOD_ITEMS:
            for _ in range(6):
                out = self.send("eat " + item, wait=2.0, quiet=0.4)
                if "太饱" in out or "再也塞不下" in out:
                    return True
                if "没有" in out or "什么" in out:
                    break
                if "吃" in out or "喝" in out:
                    log("ate carried %s" % item)
        return False

    def drink_carried(self):
        for item in DRINK_ITEMS:
            for _ in range(8):
                out = self.send("drink " + item, wait=2.0, quiet=0.4)
                if "喝太多" in out or "再也灌不下" in out:
                    return True
                if "没有" in out or "一滴也不剩" in out or "什么" in out:
                    break
                if "喝" in out:
                    log("drank carried %s" % item)
        return False

    def shanfang_food(self):
        self.goto("shanfang")
        got = []
        for item in ("shanhu baicai", "furong huagu", "nuomi zhou", "basi shanyao"):
            out = self.send("get " + item, wait=2.0, quiet=0.4)
            if "捡起" in out:
                got.append(item)
        log("膳房取食物: %s" % (got or "none"))
        for _ in range(3):
            self.eat_carried()
            st = self.hp()
            if st and st["food"] >= 280:
                break
        for item in ("shanhu baicai", "nuomi zhou"):
            self.send("get " + item, wait=2.0, quiet=0.4)
        st = self.hp()
        log("膳房补给后 food=%s water=%s" % (st and st["food"], st and st["water"]))
        return st

    def shanfang_hulu(self):
        self.goto("shanfang")
        got = 0
        for _ in range(3):
            out = self.send("get qingshui hulu", wait=2.0, quiet=0.4)
            if "捡起" in out:
                got += 1
        log("膳房取清水葫芦: %d" % got)
        return got

    def guiquan_drink(self):
        self.goto("guiquan")
        for _ in range(4):
            out = self.send("drink", wait=2.5, quiet=0.5)
            if "喝太多" in out or "再也灌不下" in out:
                break
        st = self.hp()
        log("龟泉喝水后 water=%s" % (st and st["water"]))
        return st

    def supply(self, force=False):
        st = self.hp()
        if not st:
            log("supply: hp unreadable")
            return None
        need_food = force or st["food"] < FOOD_LOW
        need_water = force or st["water"] < WATER_LOW
        if not need_food and not need_water:
            return st
        log("supply needed: food=%s water=%s force=%s" % (st["food"], st["water"], force))
        # A small amount of carried food/water may only lift the value just above
        # the trigger. Finish the resupply using the safe refill locations.
        food_goal = SUPPLY_TARGET if need_food else FOOD_LOW
        water_goal = SUPPLY_TARGET if need_water else WATER_LOW

        def complete():
            return st["food"] >= food_goal and st["water"] >= water_goal

        if need_food and not force:
            self.eat_carried()
            st = self.hp() or st
        drank_full = False
        if need_water and not force:
            drank_full = bool(self.drink_carried())
            st = self.hp() or st
        if force or st["food"] < food_goal:
            st = self.shanfang_food() or st
        if force or st["water"] < water_goal:
            st = self.guiquan_drink() or st
            drank_full = False
        if need_water and (force or not drank_full):
            # restock carried drinking water only when carried water ran out (龟泉 cannot fill containers)
            got = self.shanfang_hulu()
            if got and st["water"] < water_goal and not os.path.exists(STOP_PATH):
                drank_full = bool(self.drink_carried())
                st = self.hp() or st
        for attempt in range(SUPPLY_RETRIES + 1):
            if complete():
                break
            if self.fullme_fn is not None and (st["food"] < FOOD_LOW or st["water"] < WATER_LOW):
                try:
                    if self.fullme_fn():
                        st = self.hp() or st
                        if complete():
                            log("supply recovered via fullme: food=%s water=%s" % (st["food"], st["water"]))
                            break
                except Exception as e:
                    log("supply fullme fallback error %s" % type(e).__name__)
            if attempt >= SUPPLY_RETRIES or os.path.exists(STOP_PATH):
                break
            if self.room != "kefang_sleep":
                self.goto("kefang_sleep")
            log("supply retry %d/%d: food=%s water=%s; waiting %ds for 膳房 respawn or fullme" % (
                attempt + 1, SUPPLY_RETRIES, st["food"], st["water"], SUPPLY_RETRY_WAIT))
            self.sleep(SUPPLY_RETRY_WAIT)
            if os.path.exists(STOP_PATH):
                break
            if st["food"] < food_goal:
                st = self.shanfang_food() or st
            if st["water"] < water_goal:
                st = self.guiquan_drink() or st
                self.shanfang_hulu()
        if self.room != "kefang_sleep":
            self.goto("kefang_sleep")
        st = self.hp() or st
        # Handle the other stat ticking below threshold during a supply walk.
        if not os.path.exists(STOP_PATH):
            extra = False
            if st["food"] < FOOD_LOW:
                extra = True
                self.eat_carried()
                st = self.hp() or st
                if st["food"] < SUPPLY_TARGET:
                    st = self.shanfang_food() or st
            if st["water"] < WATER_LOW:
                extra = True
                self.drink_carried()
                st = self.hp() or st
                if st["water"] < SUPPLY_TARGET:
                    st = self.guiquan_drink() or st
                    self.shanfang_hulu()
            if extra:
                if self.room != "kefang_sleep":
                    self.goto("kefang_sleep")
                st = self.hp() or st
        log("supply done: food=%s water=%s room=%s" % (st["food"], st["water"], self.room))
        return st


    # ---- sleeping
    def do_sleep(self):
        if self.room != "kefang_sleep":
            self.goto("kefang_sleep")
        out = self.send("sleep", wait=4.0, quiet=0.6)
        if "刚刚睡过" in out or "睡不着" in out:
            self.sleep(30)
            out = self.send("sleep", wait=4.0, quiet=0.6)
        if "不是你能睡" in out:
            self.room = None
            self.goto("kefang_sleep")
            return False
        end = self.clock() + 60
        buf = out
        while "醒来" not in buf and self.clock() < end:
            self.sleep(2)
            chunk = self.bot.pull() if hasattr(self.bot, "pull") else ""
            if chunk:
                buf += chunk
                if is_offline(chunk):
                    raise Offline("sleep")
        return "醒来" in buf

    # ---- practice
    def practice(self, kind):
        """kind: cuff (太极拳, empty hands) or sword (太极剑法, wield sword)."""
        if kind == "cuff":
            out = self.unwield()
            log("unwield for 太极拳: %s" % out.strip().splitlines()[-1][:40] if out.strip() else "?")
            cmd, sid = "lian cuff 15", "taiji-quan"
        else:
            out = self.wield()
            log("wield for 太极剑法: %s" % out.strip().splitlines()[-1][:40] if out.strip() else "?")
            cmd, sid = "lian sword 15", "taiji-jian"
        blocked = False
        self.last_capped = False
        for _ in range(6):
            out = self.send(cmd, wait=3.0, quiet=0.5)
            if "必须空手" in out:
                self.unwield()
                continue
            if kind == "sword" and (("装备" in out and "武器" in out) or "没有拿" in out):
                self.wield()
                continue
            if practice_blocked(out):
                lines = [l.strip() for l in out.splitlines() if practice_blocked(l)]
                log("BLOCK %s: %s" % (sid, lines[-1:]))
                blocked = True
                self.last_capped = practice_capped(out)
                break
            if practice_tired(out):
                break
        lv = self.skills().get(sid)
        return blocked, lv

    # ---- learning
    def learn_cuff(self, st):
        if self.guarded:
            log("learn cuff disabled: automatic potential spending is not allowed")
            return "none"
        pot = st.get("pot") if st else None
        if pot is None or pot < POT_MIN_LEARN:
            return "none"
        pot_before = pot
        before = self.skills().get("cuff")
        last_cuff = self.last_skills.get("cuff")
        failed_learn = False
        self.goto("zixiaodian")
        for i in range(LEARN_BATCHES):
            out = self.send("xue guxu for cuff 10", wait=3.0, quiet=0.5)
            if "潜能已经发挥到极限" in out or "没有办法再成长" in out:
                log("learn: potential exhausted")
                break
            if "附近没有" in out or "没有这个人" in out:
                log("learn: guxu not here")
                break
            if "什么也没有学到" in out or "太累了" in out:
                # 2026-12-28 20:53+: every xue said 什么也没有学到 but 切磋 still
                # spent potential, and yun regenerate did not restore learning.
                log("learn: stopped after 没有学到/太累了; not spending more potential this visit")
                failed_learn = True
                break
            hp = self.hp()
            if hp and hp["pot"] is not None and hp["pot"] < POT_MIN_LEARN:
                log("learn: potential low (%s)" % hp["pot"])
                break
        after = self.skills().get("cuff")
        hp = self.hp()
        pot_after = hp.get("pot") if hp else None
        outcome = learn_outcome(before, after, pot_before, pot_after, last_cuff)
        if failed_learn and not (before is not None and after is not None and after > before + 0.005):
            # Potential spent by failed 切磋 is not progress.
            outcome = "none"
        log("learn cuff: %s -> %s pot=%s->%s outcome=%s" % (
            before if before is not None else last_cuff, after, pot_before, pot_after, outcome))
        if after is not None:
            self.last_skills["cuff"] = after
        self.goto("kefang_sleep")
        return outcome


    def tree_cuff(self):
        """Raise 基本拳法 at the 乌鸦岭樟树 with cuff tree. No potential cost.

        Stops after a bounded session, when qi cannot be restored, or when
        food/water is low. Returns to the guest room and rewields 青锋剑.
        """
        self.goto("wuya")
        self.unwield()
        hits = 0
        progressed = 0
        for _ in range(36):
            st = self.hp() or {}
            food, water = st.get("food"), st.get("water")
            if (food is not None and food < FOOD_LOW) or (water is not None and water < WATER_LOW):
                log("tree: supply low food=%s water=%s" % (food, water))
                break
            qi = st.get("qi")
            neili = st.get("neili")
            if qi is not None and qi < 180:
                self.send("yun recover", wait=2.0, quiet=0.4)
                st = self.hp() or {}
                qi = st.get("qi")
                neili = st.get("neili")
                if qi is not None and qi < 180:
                    log("tree: qi still low (%s); stopping hits" % qi)
                    break
            if neili is not None and neili < 220:
                self.send("dazuo 80", wait=12.0, quiet=1.0)
                self.sleep(8)
                st = self.hp() or {}
                neili = st.get("neili")
                if neili is not None and neili < 80:
                    log("tree: neili still low (%s); stopping hits" % neili)
                    break
            out = self.send("cuff tree", wait=2.5, quiet=0.4)
            hits += 1
            if "进步" in out:
                progressed += 1
            if "不能" in out and "树" in out:
                log("tree: cuff tree refused: %s" % out.strip().splitlines()[-1][:80])
                break
            if "没有" in out and "樟树" not in out and "树" in out and "进步" not in out:
                log("tree: no tree here")
                break
        lv = self.skills().get("cuff")
        log("tree cuff: hits=%d progress_msgs=%d cuff=%s" % (hits, progressed, lv))
        if lv is not None:
            self.last_skills["cuff"] = lv
        self.goto("kefang_sleep")
        self.wield()
        return lv

    def probe_cuff(self):
        """After learning, check whether 太极拳 is unlocked (one practice).

        Returns True if 太极拳 is no longer blocked. If still blocked, both
        flags stay set so the next cycle learns again instead of bouncing
        through blocked 太极拳 / 太极剑法 practices.
        """
        if self.look() != "kefang_sleep":
            if self.room is None:
                raise Lost("not in known safe room")
            self.goto("kefang_sleep")
        self.do_sleep()
        blocked, lv = self.practice("cuff")
        log("probe 太极拳 after learn: lv=%s blocked=%s" % (lv, blocked))
        if blocked:
            self.cuff_blocked = True
            self.sword_blocked = True
            return False
        self.cuff_blocked = False
        self.sword_blocked = False
        if lv is not None:
            self.last_levels["taiji-quan"] = lv
        self.switch_logged = "cuff"
        return True

    def learn_sword(self, st):
        """Raise 基本剑法 from 谷虚道长 when 太极剑法 needs a higher basic sword."""
        if self.guarded:
            log("learn sword disabled: automatic potential spending is not allowed")
            return "none"
        pot = st.get("pot") if st else None
        if pot is None or pot < POT_MIN_LEARN:
            return "none"
        pot_before = pot
        before = self.skills().get("sword")
        self.goto("zixiaodian")
        for i in range(LEARN_BATCHES):
            out = self.send("xue guxu for sword 10", wait=3.0, quiet=0.5)
            if "潜能已经发挥到极限" in out or "没有办法再成长" in out:
                log("learn sword: potential exhausted")
                break
            if "附近没有" in out or "没有这个人" in out:
                log("learn sword: guxu not here")
                break
            if "什么也没有学到" in out or "太累了" in out:
                log("learn sword: stopped after 没有学到/太累了; sleep before more learning")
                break
            hp = self.hp()
            if hp and hp["pot"] is not None and hp["pot"] < POT_MIN_LEARN:
                log("learn sword: potential low (%s)" % hp["pot"])
                break
        after = self.skills().get("sword")
        hp = self.hp()
        pot_after = hp.get("pot") if hp else None
        outcome = "progress" if (before is not None and after is not None and after > before + 0.005) else "none"
        log("learn sword: %s -> %s pot=%s->%s outcome=%s" % (before, after, pot_before, pot_after, outcome))
        if after is not None:
            self.last_skills["sword"] = after
        self.goto("kefang_sleep")
        self.wield()
        return outcome

    def study_sword_book(self):
        """Raise 基本剑法 using carried 华山剑谱 (sword book) without spending potential."""
        if self.room != "kefang_sleep":
            if self.look() != "kefang_sleep":
                if self.room is None:
                    raise Lost("not in known safe room")
                self.goto("kefang_sleep")
        before = (self.skills() or {}).get("sword")
        if before is None:
            before = self.last_skills.get("sword")
        missing_texts = ("你要读什么", "没有这本书", "找不到", "没有这样东西")
        cap_texts = (
            "受限于天资", "受制于经验", "不能再提升", "无法再行提升", "实战经验不足", "已经太浅了",
            "对你来说太深了", "无法再提高", "不再有任何收获", "无法领悟", "不能读",
        )
        saw_level_up = False
        saw_study_ok = False
        for index in range(STUDY_SWORD_BATCHES):
            if os.path.exists(STOP_PATH):
                break
            if getattr(self, "fallback_active", False) and index > 0 and index % 5 == 0:
                self.require_supplies(self.supply())
                if self.room != "kefang_sleep":
                    self.goto("kefang_sleep")
            regen = self.send("yun regenerate", wait=1.5, quiet=0.3)
            if any(k in regen for k in NO_NEILI_TEXTS):
                self.do_sleep()
                self.send("yun regenerate", wait=1.5, quiet=0.3)
            out = self.send("du sword book for 12", wait=2.0, quiet=0.3)
            if any(t in out for t in missing_texts):
                log("study sword book: book missing")
                return "missing"
            if any(t in out for t in cap_texts):
                log("study sword book: capped/unreadable (%s)" % (out.strip().splitlines()[-1][:60] if out.strip() else ""))
                return "capped"
            if "基本剑法」进步了" in out:
                saw_level_up = True
            if "似乎有点心得" in out:
                saw_study_ok = True
            if "过于疲倦" in out or "精神不够" in out:
                self.do_sleep()
        after = (self.skills() or {}).get("sword")
        if after is not None:
            self.last_skills["sword"] = after
        if saw_level_up or (before is not None and after is not None and int(after) > int(before)):
            log("study sword book: %s -> %s (level up)" % (before, after))
            return "level_up"
        if before is not None and after is not None and after > before + 0.005:
            log("study sword book: %s -> %s (progress)" % (before, after))
            return "progress"
        if saw_study_ok and (before is None or after is None):
            log("study sword book: %s -> %s (progress via text)" % (before, after))
            return "progress"
        log("study sword book: %s -> %s (none)" % (before, after))
        return "none"

    def require_supplies(self, st):
        if not st or st.get("food") is None or st.get("water") is None:
            raise SafeStop("cannot verify food/water")
        if st["food"] < FOOD_LOW or st["water"] < WATER_LOW:
            raise SafeStop("food/water still low after resupply (food=%s water=%s)" % (
                st["food"], st["water"]))

    def practice_dodge(self):
        """Practice 梯云纵 (lian dodge) in 客房 without spending potential."""
        if self.room != "kefang_sleep":
            if self.look() != "kefang_sleep":
                if self.room is None:
                    raise Lost("not in known safe room")
                self.goto("kefang_sleep")
        before = (self.skills() or {}).get("tiyunzong")
        if before is None:
            before = self.last_skills.get("tiyunzong")
        saw_ok = False
        for index in range(DODGE_BATCHES):
            if os.path.exists(STOP_PATH):
                break
            if getattr(self, "fallback_active", False) and index > 0 and index % 5 == 0:
                self.require_supplies(self.supply())
                if self.room != "kefang_sleep":
                    self.goto("kefang_sleep")
            rec = self.send("yun recover", wait=1.5, quiet=0.3)
            if any(k in rec for k in NO_NEILI_TEXTS):
                self.do_sleep()
                self.send("yun recover", wait=1.5, quiet=0.3)
            out = self.send("lian dodge 15", wait=2.5, quiet=0.4)
            if practice_blocked(out) or practice_capped(out):
                log("practice dodge: blocked/capped (%s)" % (out.strip().splitlines()[-1][:60] if out.strip() else ""))
                return "blocked"
            if "获得了不少进步" in out or "梯云纵」进步了" in out:
                saw_ok = True
            if practice_tired(out) or any(k in out for k in NO_NEILI_TEXTS):
                self.do_sleep()
        after = (self.skills() or {}).get("tiyunzong")
        if after is not None:
            self.last_skills["tiyunzong"] = after
        if before is not None and after is not None and after > before + 0.005:
            log("practice dodge: tiyunzong %s -> %s (progress)" % (before, after))
            return "progress"
        if saw_ok and (before is None or after is None):
            log("practice dodge: tiyunzong %s -> %s (progress via text)" % (before, after))
            return "progress"
        log("practice dodge: tiyunzong %s -> %s (none)" % (before, after))
        return "none"

    def tuna_jingli(self):
        """Raise max 精力 via 吐纳 (tuna) in 客房 without spending potential."""
        if self.room != "kefang_sleep":
            if self.look() != "kefang_sleep":
                if self.room is None:
                    raise Lost("not in known safe room")
                self.goto("kefang_sleep")
        hp_before = self.hp() or {}
        before = hp_before.get("max_jingli")
        cap_texts = (
            "精力修为似乎已经达到了瓶颈", "精力修为已经达到了瓶颈",
            "精力上限已经达到", "不能再增加",
            "受限于天资", "受制于经验", "已经达到上限",
        )
        batches = TUNA_BATCHES
        if before is not None and before >= 500:
            batches = max(TUNA_BATCHES, min(20, (before // 100) + 3))
        saw_gain = False
        for index in range(batches):
            if index >= TUNA_BATCHES and saw_gain:
                break
            if os.path.exists(STOP_PATH):
                break
            if getattr(self, "fallback_active", False) and index > 0 and index % 3 == 0:
                self.require_supplies(self.supply())
                if self.room != "kefang_sleep":
                    self.goto("kefang_sleep")
            rec = self.send("yun recover", wait=1.5, quiet=0.3)
            reg = self.send("yun regenerate", wait=1.5, quiet=0.3)
            if any(k in (rec + reg) for k in NO_NEILI_TEXTS):
                self.do_sleep()
                self.send("yun recover", wait=1.5, quiet=0.3)
                self.send("yun regenerate", wait=1.5, quiet=0.3)
            out = self.send("tuna 100", wait=10.0, quiet=1.2)
            done_texts = ("吐纳完毕", "睁开双眼", "精力上限增加") + cap_texts
            if "开始吐纳炼精" in out and not any(k in out for k in done_texts):
                end = self.clock() + 20
                while not any(k in out for k in done_texts) and self.clock() < end:
                    self.sleep(1.5)
                    chunk = self.bot.pull() if hasattr(self.bot, "pull") else ""
                    if chunk:
                        out += chunk
                        if is_offline(chunk):
                            raise Offline("tuna")
            if any(t in out for t in cap_texts):
                log("tuna jingli: capped (%s)" % (out.strip().splitlines()[-1][:60] if out.strip() else ""))
                return "capped"
            if "你的精力上限增加了" in out:
                saw_gain = True
            if any(k in out for k in ("身体状况太差", "精神不足", "精力不够", "太累")) or any(k in out for k in NO_NEILI_TEXTS):
                self.do_sleep()
        hp_after = self.hp() or {}
        after = hp_after.get("max_jingli")
        if saw_gain or (before is not None and after is not None and after > before):
            log("tuna jingli: max_jingli %s -> %s (progress)" % (before, after))
            return "progress"
        log("tuna jingli: max_jingli %s -> %s (none)" % (before, after))
        return "none"

    def fallback_study(self, st):
        """Free progress after both special skills hit their experience/talent cap."""
        self.require_supplies(st)
        if not self.next_cap_check:
            self.next_cap_check = self.clock() + IDLE_RECHECK
        self.fallback_active = True
        try:
            if not self.sword_book_capped:
                log("both capped by 天资; continue free 华山剑谱 study (pot=%s)" % st.get("pot"))
                outcome = self.study_sword_book()
                if outcome in ("progress", "level_up"):
                    self.fallback_failures = 0
                    after = self.supply()
                    self.require_supplies(after)
                    log("free study fallback: %s; pot=%s -> %s" % (outcome, st.get("pot"), after.get("pot")))
                    return
                if outcome in ("capped", "missing"):
                    self.sword_book_capped = True
                    log("free study fallback ended (%s); checking free dodge/tuna fallbacks" % outcome)
                else:
                    self.fallback_failures += 1
                    log("free study fallback: no verified progress (%d/2)" % self.fallback_failures)
                    if self.fallback_failures >= 2:
                        raise SafeStop("free study fallback: consecutive no progress")
                    return

            if not self.dodge_blocked:
                outcome = self.practice_dodge()
                if outcome == "progress":
                    self.fallback_failures = 0
                    after = self.supply()
                    self.require_supplies(after)
                    log("free dodge fallback: progress; pot=%s -> %s" % (st.get("pot"), after.get("pot")))
                    return
                self.dodge_blocked = True
                log("free dodge fallback ended (%s); checking free tuna fallback" % outcome)

            if not self.tuna_capped:
                outcome = self.tuna_jingli()
                if outcome == "progress":
                    self.fallback_failures = 0
                    after = self.supply()
                    self.require_supplies(after)
                    log("free tuna fallback: progress; max_jingli=%s pot=%s -> %s" % (
                        after.get("max_jingli"), st.get("pot"), after.get("pot")))
                    return
                self.tuna_capped = True
                log("free tuna fallback ended (%s); entering safe idle" % outcome)

            log("all free fallbacks ended; safe idle to maintain supplies and fullme (pot=%s)" % st.get("pot"))
            self.idle_until = self.clock() + IDLE_RECHECK
            self.cap_recheck = True
            self.next_cap_check = 0.0
        finally:
            self.fallback_active = False
            self.wield()
        if os.path.exists(STOP_PATH):
            raise SafeStop("stop file requested")

    def after_both_blocked(self, st):
        """Both skills blocked: learn the basic skill that is actually limiting."""
        if self.cap_recheck:
            self.cap_recheck = False
            self.cuff_blocked = False
            self.sword_blocked = False
            self.cuff_capped = False
            self.sword_capped = False
            self.sword_book_capped = False
            self.dodge_blocked = False
            self.tuna_capped = False
            log("recheck after talent cap; retrying practice")
            return
        if self.cuff_capped and self.sword_capped:
            if self.guarded:
                self.fallback_study(st)
                return
            log("both capped by 天资; safe idle, not spending potential (pot=%s)" % (st.get("pot") if st else None))
            self.idle_until = self.clock() + IDLE_RECHECK
            self.cap_recheck = True
            self.wield()
            return
        if self.sword_blocked and not self.sword_capped and self.cuff_capped:
            pot = st.get("pot") if st else None
            outcome = self.study_sword_book()
            if outcome == "level_up":
                self.sword_blocked = False
                self.stall = 0
                log("华山剑谱提升了基本剑法等级; retry 太极剑法")
                self.wield()
                return
            if outcome == "progress":
                self.stall = 0
                log("华山剑谱研读有进展; 继续免费研读基本剑法 (pot=%s)" % pot)
                self.wield()
                return
            log("太极剑法 needs 基本剑法; 剑谱研读=%s; safe idle without spending potential (pot=%s)" % (outcome, pot))
            self.idle_until = self.clock() + IDLE_RECHECK
            self.cap_recheck = True
            self.wield()
            return
        self.wield()
        pot = st.get("pot")
        cuff_lv = self.last_skills.get("cuff")
        if cuff_lv is None:
            cuff_lv = (self.skills() or {}).get("cuff")
        if cuff_lv is not None and cuff_lv >= 80:
            log("both blocked; cuff=%s >= 80; cuff tree instead of spending potential (pot=%s)" % (cuff_lv, pot))
            self.tree_cuff()
            if self.probe_cuff():
                return
            log("tree practice has not yet unlocked 太极拳; cuff=%s" % self.last_skills.get("cuff"))
            return
        if pot is None or pot < POT_MIN_LEARN:
            log("both blocked; potential=%s insufficient; safe idle with supplies" % pot)
            self.idle_until = self.clock() + IDLE_RECHECK
            self.wield()
            return
        if self.guarded:
            log("both blocked; safe idle without spending potential (pot=%s)" % pot)
            self.idle_until = self.clock() + IDLE_RECHECK
            self.cap_recheck = True
            self.wield()
            return
        log("both blocked; potential=%s -> learn 基本拳法" % pot)
        outcome = self.learn_cuff(st)
        if outcome == "progress":
            self.learn_unknown = 0
            self.learn_fail = 0
            self.stall = 0
            if self.probe_cuff():
                return
            hp = self.hp() or {}
            pot = hp.get("pot")
            if pot is None or pot >= POT_MIN_LEARN:
                log("基本拳法 still not enough to unlock 太极拳; potential=%s -> learn again promptly" % pot)
                return
            log("基本拳法 still not enough and potential=%s insufficient; safe idle" % pot)
            self.idle_until = self.clock() + IDLE_RECHECK
            return
        if outcome == "unknown":
            self.learn_unknown += 1
            if self.learn_unknown < UNKNOWN_LIMIT:
                log("learning outcome unconfirmed (%d/%d); retrying in %ds" % (
                    self.learn_unknown, UNKNOWN_LIMIT, SHORT_RETRY))
                self.idle_until = self.clock() + SHORT_RETRY
                return
            log("learning outcome unconfirmed %d times; backing off %ds" % (
                self.learn_unknown, IDLE_RECHECK))
            self.learn_unknown = 0
            self.idle_until = self.clock() + IDLE_RECHECK
            return
        # confirmed no progress
        self.learn_fail += 1
        if self.learn_fail < LEARN_FAIL_LIMIT:
            log("learning made no progress (%d/%d); retrying in %ds" % (
                self.learn_fail, LEARN_FAIL_LIMIT, SHORT_RETRY))
            self.idle_until = self.clock() + SHORT_RETRY
            return
        log("learning made no progress %d times; backing off %ds" % (self.learn_fail, IDLE_RECHECK))
        self.learn_fail = 0
        self.idle_until = self.clock() + IDLE_RECHECK

    # ---- one cycle
    def cycle(self):
        self.cycles += 1
        if self.look() != "kefang_sleep":
            if self.room is None:
                raise Lost("not in known safe room")
            self.goto("kefang_sleep")
        st = self.supply()
        if st is None:
            raise Lost("hp unreadable")
        if self.verify_supply:
            self.verify_supply = False
            log("verify: running supply route once")
            st = self.supply(force=True)
        if self.guarded:
            self.require_supplies(st)
            if self.cuff_capped and self.sword_capped and self.next_cap_check:
                if self.clock() >= self.next_cap_check:
                    self.next_cap_check = 0.0
                    self.cuff_blocked = self.sword_blocked = False
                    self.cuff_capped = self.sword_capped = False
                    self.sword_book_capped = self.dodge_blocked = self.tuna_capped = False
                    log("recheck after talent cap; retrying practice")

        kind = choose_practice(self.cuff_blocked, self.sword_blocked)
        if kind is None:
            self.after_both_blocked(st)
            return

        if self.switch_logged != kind:
            if self.switch_logged is not None:
                log("SWITCH %s -> %s" % (self.switch_logged, kind))
            self.switch_logged = kind
        self.do_sleep()
        blocked, lv = self.practice(kind)
        sid = "taiji-quan" if kind == "cuff" else "taiji-jian"
        if blocked:
            if kind == "cuff":
                self.cuff_blocked = True
                self.cuff_capped = self.last_capped
            else:
                self.sword_blocked = True
                self.sword_capped = self.last_capped
        prev = self.last_levels.get(sid)
        if lv is not None:
            if prev is not None and lv <= prev and not blocked:
                self.stall += 1
            else:
                self.stall = 0
            self.last_levels[sid] = lv
        st = self.hp() or {}
        log("cycle %d %s lv=%s blocked=%s food=%s water=%s pot=%s stall=%d" % (
            self.cycles, sid, lv, blocked, st.get("food"), st.get("water"), st.get("pot"), self.stall))
        self.wield()

    def maybe_free_caiqi(self, st):
        """During idle, perform free timed 采气 at 天柱峰下 when in 子/午时辰."""
        if self.clock() < self.caiqi_cooldown_until:
            return False
        food = st.get("food") if st else None
        water = st.get("water") if st else None
        if food is None or water is None or food < FOOD_LOW or water < WATER_LOW:
            return False
        from menpai.wudang import free_caiqi as fc
        period = fc.game_period(self.send("time", wait=2.5, quiet=0.5))
        if not fc.is_open(period):
            return False
        if self.fullme_fn is not None:
            try:
                self.fullme_fn()
            except Exception as e:
                log("free caiqi pre-fullme error %s" % type(e).__name__)
        log("free caiqi: open period (%s); starting timed gather at 天柱峰下" % period)
        result = {}
        try:
            job = fc.FreeCaiqi(self.bot, BASE_DIR, clock=self.clock, sleep=self.sleep, max_minutes=8)
            result = job.run(wait_minutes=0)
        except fc.Stop as e:
            result = {"ok": False, "reason": str(e)}
            log("free caiqi: stopped (%s)" % e)
        finally:
            self.room = None
        if result.get("ok"):
            self.caiqi_cooldown_until = self.clock() + CAIQI_COOLDOWN_OK
            before = result.get("before") or {}
            after = result.get("after") or {}
            log("free caiqi: ok taoism=%s->%s max_neili=%s->%s max_jingli=%s->%s pot=%s->%s" % (
                before.get("taoism"), after.get("taoism"),
                before.get("max_neili"), after.get("max_neili"),
                before.get("max_jingli"), after.get("max_jingli"),
                before.get("pot"), after.get("pot"),
            ))
        else:
            self.caiqi_cooldown_until = self.clock() + CAIQI_COOLDOWN_RETRY
            reason = str(result.get("reason") or "not_completed")
            log("free caiqi: not completed (reason=%s)" % reason)
            if "验证" in reason and self.fullme_fn is not None:
                try:
                    self.fullme_fn()
                except Exception as e:
                    log("free caiqi post-verify fullme error %s" % type(e).__name__)
        if not result.get("home") and self.look() != "kefang_sleep":
            try:
                fc.FreeCaiqi(self.bot, BASE_DIR, clock=self.clock, sleep=self.sleep, max_minutes=5).home()
            except fc.Stop as e:
                log("free caiqi: return home failed (%s)" % e)
            self.room = None
        if self.look() != "kefang_sleep":
            self.goto("kefang_sleep")
        self.wield()
        return bool(result.get("ok"))

    def idle_tick(self):
        if self.look() != "kefang_sleep":
            self.goto("kefang_sleep")
        supplied = self.supply()
        self.wield()
        if self.guarded:
            self.require_supplies(supplied)
        st = self.hp() or {}
        log("idle: food=%s water=%s pot=%s" % (st.get("food"), st.get("water"), st.get("pot")))
        if self.guarded:
            self.maybe_free_caiqi(st)
        # Do not clear idle_until here: if learning failed while potential looked
        # sufficient, retrying every cycle would spin. Wait for the recheck time.
        self.sleep(IDLE_SLEEP)

def online(bot):
    try:
        return bool(bot.daemon_alive() and bot.connected())
    except Exception:
        return False


def main():
    from base.bot import Bot
    try:
        from menpai.wudang import train_wudang as tw
    except Exception:
        tw = None
    lock_fh = open(LOCK_PATH, "a+")
    try:
        fcntl.flock(lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("another sustain loop is running; exiting", flush=True)
        sys.exit(3)
    lock_fh.seek(0); lock_fh.truncate(); lock_fh.write(str(os.getpid())); lock_fh.flush()

    bot = Bot(min_gap=0.8, quiet=0.5, auto_reconnect=False)
    s = Sustain(bot, fullme_fn=(lambda: tw.maybe_fullme(bot)) if tw is not None else None)
    s.guarded = True
    recovery = Reconnect(bot)
    s.verify_supply = "--verify-supply" in sys.argv
    log("=== SUSTAIN START pid=%d verify_supply=%s ===" % (os.getpid(), s.verify_supply))

    def _term(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, _term)
    was_offline = False
    errors = 0
    try:
        while not os.path.exists(STOP_PATH):
            if not online(bot) or recovery.pending:
                was_offline = True
                conflicts = conflicting_bots()
                if conflicts:
                    s.conflict = True
                    raise SafeStop("another trainer is controlling this account: %s" % conflicts)
                log("offline: reconnecting through existing mud.py daemon")
                result = recovery.attempt()
                if result == "fatal":
                    raise SafeStop("automatic reconnect failed")
                if result != "ok":
                    time.sleep(OFFLINE_WAIT * max(1, recovery.failures))
                continue
            if was_offline:
                log("back online")
                was_offline = False
                s.room = None
                time.sleep(5)
            try:
                if tw is not None:
                    try:
                        tw.maybe_fullme(bot)
                    except Exception as e:
                        log("fullme check error %s" % type(e).__name__)
                if s.idle_until and s.clock() < s.idle_until and s.cuff_blocked and s.sword_blocked:
                    s.idle_tick()
                else:
                    s.idle_until = 0.0
                    s.cycle()
                errors = 0
                if s.stall >= 6:
                    raise SafeStop("no progress for %d practices" % s.stall)
            except SafeStop as e:
                log("safe stop: %s" % e)
                break
            except Offline:
                if not was_offline:
                    log("offline during command: waiting for existing reconnect")
                was_offline = True
                time.sleep(OFFLINE_WAIT)
            except Lost as e:
                errors += 1
                log("lost: %s (errors=%d)" % (e, errors))
                if errors >= 3:
                    log("safe stop: repeated lost/unreadable state")
                    break
                time.sleep(min(600, 30 * errors))
            except Exception as e:
                errors += 1
                log("error %s: %s (errors=%d)" % (type(e).__name__, str(e)[:120], errors))
                if errors >= 3:
                    log("safe stop: repeated errors")
                    break
                time.sleep(min(600, 30 * errors))
    except KeyboardInterrupt:
        log("signal received; stopping")
    finally:
        try:
            if online(bot) and not recovery.pending and not getattr(s, "conflict", False):
                # Restore supplies/rest if the character fell asleep or the game
                # ignores commands; always attempt to leave 青锋剑 equipped.
                out = s.wield()
                if not any(t in out for t in ("装备", "装备著", "拿起", "握住")):
                    log("final wield reply: %s" % out.strip().replace("\n", " | ")[-160:])
                log("final: rewield qingfeng sword")
        except Exception:
            pass
        log("=== SUSTAIN STOP ===")


if __name__ == "__main__":
    main()
