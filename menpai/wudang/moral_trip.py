#!/usr/bin/env python3
"""岳王墓 morality trip: 武当 -> 临安府 -> 岳飞墓, pingdiao for positive 道德, back to 紫霄殿.

Usage:
  moral_trip.py run [--target 2500] [--max-minutes 75] [--dry-run]
  moral_trip.py plan                    print the route, never touches the game

Why: learning 太极神功 from 谷虚道长 is refused while 道德 is 0
("依你目前的能力，没有办法学习这种技能。").  pingdiao at 岳飞墓 gives +100 道德
each time (source snapshot d/yuewangmu/yuefeimu.c, wiki newbie/daode).

Safety model (every step is verified, any surprise stops the trip):
  * outbound walking route inside 临安府 / 西湖 / 岳王墓 was walked live on
    2026-12-24, and each step checks the room name
    AND the exits printed by look; on any mismatch, block, fight or death the
    script walks the exact reverse of the steps it verified, then takes the
    carriage to 襄阳 and the live-recorded mountain path back to 紫霄殿.
  * return path 襄阳客店 -> 紫霄殿 was walked live on 2026-12-23 19:02-19:05.
  * uses the west gate 钱塘门 and 西湖 孤山路 (verified live 2026-12-24); never goes
    east from the second 墓前小道 (亭前小道 / 碎石路 / 风波亭: 盗墓高手, 大内高手, 秦桧).
  * never speaks in public channels (bot.py blocks speech commands).
  * single instance through train.lock (shared with train_wudang.py).

Exit codes: 0 = back in 紫霄殿 (trip done or aborted safely),
            2 = never left 紫霄殿 (safe to continue other Wudang bots),
            3 = NOT confirmed back in 紫霄殿 (do not start Wudang bots),
            4 = another bot holds train.lock.
"""
import fcntl
import os
import re
import sys
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from base.bot import Bot, strip  # noqa: E402
from common.gps import norm_dir, norm_exits  # noqa: E402

try:
    from menpai.wudang import train_wudang as tw  # fullme hook + lock path
except Exception:  # pragma: no cover
    tw = None

BASE_DIR = os.environ.get("OPENXKX_DIR") or REPO_ROOT
LOCK_PATH = os.path.join(BASE_DIR, "train.lock")
LOG_PATH = os.path.join(BASE_DIR, "moral_trip.log")

EXIT_OK, EXIT_NOT_LEFT, EXIT_STRANDED, EXIT_LOCKED = 0, 2, 3, 4

OPPOSITE = {
    "n": "s", "s": "n", "e": "w", "w": "e", "ne": "sw", "sw": "ne", "nw": "se", "se": "nw",
    "nu": "sd", "sd": "nu", "su": "nd", "nd": "su", "eu": "wd", "wd": "eu", "wu": "ed", "ed": "wu",
    "neu": "swd", "swd": "neu", "nwu": "sed", "sed": "nwu", "seu": "nwd", "nwd": "seu",
    "swu": "ned", "ned": "swu", "up": "down", "down": "up",
}

# (command, expected room name, expected exits or None).  exits are checked as a set.
# 临安府 leg: live travel 临安府 arrives at 客店 (d/hangzhou/kedian.c).
# The old east route out of 东青门 no longer exists live: on 2026-12-24 04:00 the 山路
# east of 青石官道 had only west/southwest (southwest -> 山路 -> 钱塘北渡口), and
# 青石官道 northeast leads to 盐官镇/嘉兴.  The live 临安 localmaps shows [岳王墓]
# north of 孤山路 in 西湖, west of 钱塘门.
# 客店 -> 钱塘门 -> 西湖 -> 岳飞墓 walked live 2026-12-24 04:08-04:10, reverse
# walked 04:10 (room name + exits recorded).  Public path; never enters 亭前小道 /
# 碎石路 / 风波亭 (east of the second 墓前小道).
LINAN_TO_TOMB = [
    ("n", "明庆寺", {"w", "e", "s", "n"}),
    ("w", "御街", {"n", "s", "w", "e"}),
    ("s", "大理寺", {"w", "e", "se", "n"}),
    ("w", "西大街", {"w", "s", "n", "e"}),
    ("w", "钱塘门", {"sw", "e", "w", "nw"}),
    ("w", "段家桥", {"e", "n", "sw", "s"}),
    ("sw", "孤山路", {"ne", "nu", "sw", "se"}),
    ("sw", "孤山路", {"ne", "nu", "s", "se", "w"}),
    ("nu", "小道", {"n", "sd"}),
    ("n", "小道", {"s", "n", "e"}),
    ("e", "墓前小道", {"w", "s", "ne"}),
    ("ne", "墓前小道", {"e", "n", "sw"}),
    ("n", "墓前广场", {"s", "n"}),
    ("n", "岳飞墓", {"s", "nw"}),
]
LINAN_ARRIVAL = "客店"

# 襄阳客店 -> 紫霄殿, recorded live 2026-12-23 19:02-19:05 (room name + exits).
XIANGYANG_TO_ZIXIAO = [
    ("w", "南街", {"e", "s", "w", "n"}),
    ("n", "城中心", {"e", "s", "n", "w"}),
    ("w", "西街", {"s", "w", "e", "n"}),
    ("w", "西街", {"w", "s", "n", "e"}),
    ("w", "西街", {"w", "e"}),
    ("w", "襄阳西门", {"w", "e"}),
    ("w", "乡间土路", {"e", "w"}),
    ("w", "乡间土路", {"w", "n", "swu", "e"}),
    ("w", "乡间土路", {"n", "w", "seu", "e"}),
    ("w", "乡间土路", {"w", "e", "s"}),
    ("w", "雪峰脚下", {"nwu", "e", "up"}),
    ("nwu", "茅草坡", {"sed", "n"}),
    ("n", "庙滩镇", {"s", "nwu"}),
    ("nwu", "老君山", {"sed", "nwd"}),
    ("nwd", "谷城县", {"e", "seu"}),
    ("e", "渡口", {"nw", "w"}),
    ("nw", "青石大道", {"se", "nw"}),
    ("nw", "青石大道", {"n", "e", "nw", "se"}),
    ("nw", "青石大道", {"se", "w"}),
    ("w", "草店", {"sw", "w", "e", "n"}),
    ("sw", "遇真宫", {"ne", "w"}),
    ("w", "石阶", {"e", "swu"}),
    ("swu", "进山门", {"sw", "ned"}),
    ("sw", "元和观", {"ne", "sw", "wu"}),
    ("sw", "石阶", {"ne", "su"}),
    ("su", "好汉坡", {"se", "nd"}),
    ("se", "回龙观", {"seu", "nw", "swu"}),
    ("swu", "石阶", {"sw", "ned"}),
    ("sw", "磨针井", {"ne", "swu"}),
    ("swu", "太子坡", {"ned", "nw", "su"}),
    ("nw", "石阶", {"w", "se"}),
    ("w", "石阶", {"su", "e"}),
    ("su", "石阶", {"nd", "w", "se"}),
    ("se", "剑河桥", {"w", "nw"}),
    ("w", "上十八盘", {"e", "nwu"}),
    ("nwu", "上十八盘", {"sed", "s"}),
    ("s", "上十八盘", {"n", "nwu"}),
    ("nwu", "上十八盘", {"s", "enter", "sed"}),
    ("s", "石阶", {"swu", "wu", "n"}),
    ("wu", "龙虎殿", {"nu", "ed", "up"}),
    ("nu", "十方堂", None),
    ("n", "紫霄殿", {"e", "n", "w", "s"}),
]

FIGHT_RE = re.compile(r"看起来想杀死你|正在与你战斗|对你喝道|挡住了你的去路|拦住你|你死了|你已经死了|眼前一黑|你的眼前一黑|攻击你|向你发动攻击")
BLOCK_RE = re.compile(r"没有出路|不能移动|被挡住|无法通过|拦住")
BUSY_RE = re.compile(r"压根快不起来|你上一个动作还没有完成|你正忙着呢|稍微等一下|忙着呢")
ROOM_LINE_RE = re.compile(r"^\s*(\S.*?)\s+-\s*(.*)$")
EXIT_RE = re.compile(r"这里(?:明显的|唯一的)?(?:出口|方向)有([^。]*)。")


def log(msg):
    line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def norm_name(name):
    return re.sub(r"\s+", "", name or "")


def parse_room(text):
    """Return (room_name, exits_set) of the LAST room block in text; spaces in names kept."""
    text = strip(text or "")
    lines = [l for l in text.splitlines()
             if not l.strip().startswith(">>> ") and not l.strip().startswith("===== ")]
    found = (None, None)
    for i, l in enumerate(lines):
        m = ROOM_LINE_RE.match(l)
        if not m:
            continue
        block = re.sub(r"\s+", "", "\n".join(lines[i:i + 30]))
        mm = EXIT_RE.search(block)
        if not mm:
            continue
        found = (norm_name(m.group(1)), set(norm_exits(mm.group(1))))
    return found


def parse_score(text):
    text = strip(text or "")
    d = {}
    for key in ("道德", "门忠", "声望"):
        m = re.findall(r"%s：\s*(-?\d+)" % key, text)
        if m:
            d[key] = int(m[-1])
    return d


def reverse_steps(steps):
    """Reverse of verified forward steps [(cmd, from_room, from_exits), ...] -> [(cmd, room, exits)]."""
    out = []
    for cmd, frm, fex in reversed(steps):
        opp = OPPOSITE.get(norm_dir(cmd))
        if not opp:
            raise ValueError("no opposite for %s" % cmd)
        out.append((opp, frm, fex))
    return out


class TripAbort(Exception):
    pass


class Trip:
    def __init__(self, bot, target=2500, max_minutes=75, dry_run=False):
        self.bot = bot
        self.target = target
        self.deadline = time.time() + max_minutes * 60
        self.dry_run = dry_run
        self.room = None
        self.exits = None
        self.left_wudang = False
        self.trail = []          # verified forward steps on the 临安 leg: (cmd, from_room, from_exits)

    # ---------- primitives ----------
    def look(self):
        for _ in range(3):
            out = self.bot.send("look", wait=4.0, quiet=0.8)
            name, exits = parse_room(out)
            if name:
                self.room, self.exits = name, exits
                return name, exits, out
        return None, None, ""

    def check_danger(self, out):
        t = strip(out or "")
        m = FIGHT_RE.search(t)
        if m:
            log("danger marker %r in output" % m.group(0))
            return True
        return False

    def fullme(self):
        if tw is not None:
            try:
                tw.maybe_fullme(self.bot)
            except Exception as e:  # never let captcha handling kill the trip
                log("fullme hook error %s" % type(e).__name__)

    def move(self, cmd, want_name, want_exits=None, record=False):
        """One verified step. Returns True on success; False on mismatch/block (position = wherever we are)."""
        before = (self.room, self.exits)
        self._step_start = before
        self.last_fail_moved = False
        out = ""
        for attempt in range(5):
            out = self.bot.send(cmd, wait=4.0, quiet=0.8)
            if self.check_danger(out):
                self.look()
                raise TripAbort("danger after %r" % cmd)
            if BUSY_RE.search(strip(out)):
                log("move %s busy/slow (attempt %d/5), waiting before retry" % (cmd, attempt + 1))
                time.sleep(2.5)
                continue
            break
        if BLOCK_RE.search(strip(out)):
            log("move %s blocked: %s" % (cmd, strip(out).strip()[:80]))
            self.look()
            return False
        name, exits = parse_room(out)
        if not name:
            name, exits, _ = self.look()
        else:
            self.room, self.exits = name, exits
        ok = name is not None and norm_name(name) == norm_name(want_name)
        if ok and want_exits is not None and exits is not None and set(exits) != set(want_exits):
            log("move %s: room %s exits %s != expected %s" % (cmd, name, sorted(exits), sorted(want_exits)))
            ok = False
        if not ok:
            self.last_fail_moved = not (name == before[0] and (exits is None or before[1] is None or set(exits) == set(before[1])))
            log("move %s: expected %s, got %s exits %s" % (cmd, want_name, name, sorted(exits or [])))
            return False
        if record:
            self.trail.append((cmd, before[0], before[1], name))
        log("move %s -> %s ok" % (cmd, name))
        return True

    def undo_unexpected(self, cmd):
        """The failed step moved us into an unexpected room: try the opposite move once and
        accept it only if we are back in the room the step started from."""
        opp = OPPOSITE.get(norm_dir(cmd))
        start = getattr(self, "_step_start", None)
        if not opp or not start or not start[0]:
            return False
        log("undoing unexpected move %s with %s, expecting %s" % (cmd, opp, start[0]))
        out = self.bot.send(opp, wait=4.0, quiet=0.8)
        name, exits = parse_room(out)
        if not name:
            name, exits, _ = self.look()
        self.room, self.exits = name, exits
        ok = norm_name(name) == norm_name(start[0])
        log("undo -> %s (%s)" % (name, "ok" if ok else "failed"))
        return ok

    def walk(self, route, record=False, label=""):
        for cmd, name, exits in route:
            if time.time() > self.deadline:
                log("%s: time budget exhausted" % label)
                return False
            self.fullme()
            if not self.move(cmd, name, exits, record=record):
                if record and self.last_fail_moved:
                    self.undo_unexpected(cmd)
                return False
        return True

    def travel(self, dest, want_rooms, wait=25.0):
        out = self.bot.send("travel " + dest, wait=wait, until=r"到了目的地|从大车上下来|马车上下来", quiet=1.5)
        time.sleep(2.0)
        out += self.bot.wait_output(6.0, quiet=1.5)
        name, exits = parse_room(out)
        if not name:
            name, exits, _ = self.look()
        else:
            self.room, self.exits = name, exits
        log("travel %s -> %s" % (dest, name))
        if name and norm_name(name) in {norm_name(x) for x in want_rooms}:
            return True
        log("travel %s: unexpected arrival %s; output tail: %s" % (dest, name, strip(out).strip()[-200:]))
        return False

    def score(self):
        return parse_score(self.bot.send("score", wait=5.0, until="道德", quiet=0.8))

    # ---------- phases ----------
    def preflight(self):
        if not self.bot.ensure_online():
            log("not online")
            return False
        name, _, _ = self.look()
        if norm_name(name) != "紫霄殿":
            log("start room is %s, not 紫霄殿; refusing to start" % name)
            return False
        sc = self.score()
        hp = self.bot.hp()
        log("preflight score=%s hp=%s" % (sc, hp))
        learn = self.bot.send("sk -learn guxu", wait=5.0, quiet=1.0)
        log("sk -learn guxu:\n" + strip(learn).strip()[:1500])
        inv = strip(self.bot.send("i", wait=4.0, quiet=0.8))
        if "路引" not in inv:
            log("no 路引 in inventory; cannot take carriage")
            return False
        if sc.get("门忠", 0) < 500:
            out = strip(self.bot.send("ask song yuanqiao about 下山", wait=4.0, quiet=0.8))
            log("ask song about 下山 -> %s" % out.strip()[:120])
        self.moral_before = sc.get("道德")
        return True

    def recover_jing(self):
        hp = self.bot.hpbrief() or {}
        if hp and hp.get("jing", 999) < 60:
            log("jing low (%s); trying recover" % hp.get("jing"))
            self.bot.send("yun regenerate", wait=3.0)
        return hp

    def pingdiao_loop(self):
        reps = 0
        last_moral = None
        no_gain = 0
        while True:
            if time.time() > self.deadline:
                log("pingdiao: time budget exhausted after %d reps" % reps)
                return "timeout"
            if norm_name(self.room) != "岳飞墓":
                raise TripAbort("not at 岳飞墓 (%s)" % self.room)
            self.fullme()
            sc = self.score()
            moral = sc.get("道德")
            log("pingdiao check: score=%s reps=%d" % (sc, reps))
            if moral is None:
                log("cannot read 道德; stopping pingdiao")
                return "no-score"
            if moral >= self.target:
                return "target"
            if last_moral is not None and moral <= last_moral:
                no_gain += 1
                if no_gain >= 2:
                    log("道德 did not increase over 2 checks; stopping")
                    return "no-gain"
            else:
                no_gain = 0
            last_moral = moral
            hp = self.recover_jing()
            for _ in range(3):
                out = self.bot.send("pingdiao", wait=8.0, quiet=1.0)
                t = strip(out)
                if self.check_danger(out):
                    raise TripAbort("danger during pingdiao")
                if "精不够" in t:
                    log("pingdiao refused: 精不够; waiting to recover")
                    time.sleep(30)
                    continue
                if "什么？" in t or "你要凭吊什么" in t:
                    log("pingdiao not understood here: %s" % t.strip()[:100])
                    return "no-command"
                # wait for completion (busy ~30 s in the source)
                end = time.time() + 45
                done = "凭吊完毕" in t or "正气" in t
                while not done and time.time() < end:
                    more = strip(self.bot.wait_output(10.0, until=r"凭吊完毕|正气", quiet=3.0))
                    if "凭吊完毕" in more or "正气" in more:
                        done = True
                if "不是正在凭吊" in t or "正忙" in t:
                    time.sleep(5)
                    continue
                reps += 1
                break
            self.look()

    def back_to_linan_start(self):
        if self.trail:
            expected_here = self.trail[-1][3]
        else:
            expected_here = LINAN_ARRIVAL
        if norm_name(self.room) != norm_name(expected_here):
            log("not on the verified trail (here %s, expected %s); not walking back blindly" % (self.room, expected_here))
            return False
        rev = reverse_steps([t[:3] for t in self.trail])
        log("walking back %d verified steps: %s" % (len(rev), " ".join(c for c, _, _ in rev)))
        for cmd, name, exits in rev:
            if not self.move(cmd, name, exits):
                log("reverse step %s failed at %s" % (cmd, self.room))
                return False
        return norm_name(self.room) == norm_name(LINAN_ARRIVAL)

    def return_home_from_xiangyang(self):
        name, _, _ = self.look()
        if norm_name(name) != "客店":
            log("expected 襄阳 客店, got %s" % name)
            return False
        return self.walk(XIANGYANG_TO_ZIXIAO, label="xiangyang->zixiao")

    def go_home(self):
        """Best-effort safe return. Returns True only if confirmed in 紫霄殿."""
        name, _, _ = self.look()
        if norm_name(name) == "紫霄殿":
            return True
        if not self.left_wudang:
            return False
        if norm_name(self.room) != norm_name(LINAN_ARRIVAL):
            if not self.back_to_linan_start():
                # maybe we are already elsewhere; try carriage anyway only from a known-safe spot
                if norm_name(self.room) not in ("客店",):
                    return False
        if norm_name(self.room) == norm_name(LINAN_ARRIVAL):
            if not self.travel("襄阳", ["客店"]):
                return False
        return self.return_home_from_xiangyang()

    def finish_checks(self):
        sc = self.score()
        log("final score=%s (before=%s)" % (sc, getattr(self, "moral_before", None)))
        learn = self.bot.send("sk -learn guxu", wait=5.0, quiet=1.0)
        log("sk -learn guxu:\n" + strip(learn).strip()[:1500])
        out = strip(self.bot.send("xue guxu for taiji-shengong 1", wait=5.0, quiet=1.0))
        log("xue guxu for taiji-shengong 1 -> %s" % out.strip()[:300])
        sk = self.bot.skills()
        log("skills=%s" % sk)

    def run(self):
        if not self.preflight():
            return EXIT_NOT_LEFT
        self.fullme()
        if not self.travel("临安府", [LINAN_ARRIVAL]):
            # if the carriage moved us somewhere else, we are outside Wudang
            if norm_name(self.room) != "紫霄殿":
                self.left_wudang = True
                self.trail = []
                if self.travel("襄阳", ["客店"]) and self.return_home_from_xiangyang():
                    return EXIT_OK
                return EXIT_STRANDED
            return EXIT_NOT_LEFT
        self.left_wudang = True
        result = "not-reached"
        try:
            if self.walk(LINAN_TO_TOMB, record=True, label="linan->tomb"):
                result = self.pingdiao_loop()
            else:
                result = "route-mismatch"
        except TripAbort as e:
            result = "abort: %s" % e
            try:
                self.bot.send("flee", wait=4.0)
            except Exception:
                pass
        log("tomb phase result: %s" % result)
        try:
            home = self.go_home()
        except TripAbort as e:
            log("abort while returning: %s" % e)
            home = False
        if not home:
            name, _, _ = self.look()
            home = norm_name(name) == "紫霄殿"
        if not home:
            log("NOT confirmed back in 紫霄殿; last room %s" % self.room)
            return EXIT_STRANDED
        self.finish_checks()
        return EXIT_OK


def acquire_lock():
    fh = open(LOCK_PATH, "a+")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    fh.seek(0)
    fh.truncate()
    fh.write(str(os.getpid()))
    fh.flush()
    return fh


def print_plan():
    print("临安府 arrival:", LINAN_ARRIVAL)
    for s in LINAN_TO_TOMB:
        print("  ", s)
        frm = [LINAN_ARRIVAL] + [n for _, n, _ in LINAN_TO_TOMB[:-1]]
    print("back:", " ".join(c for c, _, _ in reverse_steps([(c, f, None) for (c, _, _), f in zip(LINAN_TO_TOMB, frm)])),
          "->", " <- ".join(reversed(frm)))
    print("襄阳 -> 紫霄殿:")
    for s in XIANGYANG_TO_ZIXIAO:
        print("  ", s)


def main(argv):
    if not argv or argv[0] == "plan":
        print_plan()
        return 0
    if argv[0] != "run":
        print(__doc__)
        return 1
    target = int(argv[argv.index("--target") + 1]) if "--target" in argv else 2500
    max_minutes = float(argv[argv.index("--max-minutes") + 1]) if "--max-minutes" in argv else 75
    lock = acquire_lock()
    if lock is None:
        log("another bot holds train.lock; exiting")
        return EXIT_LOCKED
    log("=== moral trip start target=%d max_minutes=%s ===" % (target, max_minutes))
    bot = Bot()
    rc = Trip(bot, target=target, max_minutes=max_minutes).run()
    log("=== moral trip end rc=%d ===" % rc)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
