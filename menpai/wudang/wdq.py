#!/usr/bin/env python3
"""武当 novice quest runner (冲虚道长) on top of bot.py.

Usage: wdq.py loop [minutes]
Never speaks in public channels (bot.py blocks speech commands).
"""
import os, re, sys, time, json

# Sect bots live in menpai/wudang/, so the repository root is two levels up.
# Adding it to sys.path lets the script run both as "python3 -m menpai.wudang.wdq"
# and directly as "python3 menpai/wudang/wdq.py".
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from base.bot import Bot
from menpai.wudang import wudang_quests as wq

DIR = os.environ.get("OPENXKX_DIR") or REPO_ROOT
RAW = os.path.join(DIR, "session.raw.log")
QLOG = os.path.join(DIR, "quest.log")


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(QLOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def clean(text):
    return "\n".join(l for l in text.splitlines() if not l.strip().startswith(">>>"))


def raw_size():
    return os.path.getsize(RAW)


def raw_since(pos):
    with open(RAW, "rb") as f:
        f.seek(pos)
        data = f.read()
    t = data.decode("utf-8", "replace")
    try:
        t = t.encode("latin-1").decode("utf-8", "replace")
    except Exception:
        pass
    return t


ROOM_RE = re.compile(r"^\s*(\S+)\s+-\s*(.*)$")


def parse_room(text):
    """Return (room_name, exits_text, full_clean_text)."""
    text = clean(text)
    lines = text.splitlines()
    found = None
    for i, l in enumerate(lines):
        m = ROOM_RE.match(l)
        if m and "这里" in "\n".join(lines[i:i + 30]):
            tail = "\n".join(lines[i:i + 30])
            mm = re.search(r"这里(?:明显的|唯一的)?(?:出口|方向)有([^。]*)", tail.replace("\n", ""))
            found = (m.group(1), mm.group(1) if mm else "", tail)
    return found if found else (None, "", text)


class Q:
    def __init__(self):
        self.bot = Bot(min_gap=0.8, quiet=0.5)
        self.room = None
        self.stats = {"zhenfa": 0, "caiqi": 0, "liandan": 0, "songjing": 0, "cancel": 0}
        self.fullme_block = False

    # ---------- basics ----------
    def send(self, cmd, wait=3.0, quiet=0.5, until=None):
        out = self.bot.send(cmd, wait=wait, quiet=quiet, until=until)
        if "没有fullme" in out or "机器人吧" in out:
            self.fullme_block = True
        return out

    def look(self):
        for _ in range(3):
            out = self.send("look", wait=3.0)
            room, exits, tail = parse_room(out)
            if room:
                self.room = room
                self.tail = tail
                return room, exits, tail
            if not clean(out).strip():
                self.bot.ensure_online()
        return None, "", ""

    def mv(self, d, expect=None, retries=2):
        """Move one step; optionally require arriving room name to contain expect."""
        for t in range(retries + 1):
            out = self.send(d, wait=3.0)
            if "没有出路" in out or "没有掌门的同意" in out:
                log(f"move {d} blocked: {clean(out).strip()[:60]}")
                return False
            room, exits, tail = parse_room(out)
            if not room:
                room, exits, tail = self.look()
            if room:
                self.room = room
                self.tail = tail
            if expect is None or (room and expect in room):
                return True
            time.sleep(0.8)
        log(f"move {d}: expected {expect}, at {self.room}")
        return False

    def path(self, steps):
        for s in steps:
            if isinstance(s, tuple):
                ok = self.mv(s[0], s[1])
            else:
                ok = self.mv(s)
            if not ok:
                return False
        return True

    def where(self):
        room, exits, tail = self.look()
        if room == "客房":
            if "素宴" in tail:
                return "食物客房"
            if "大通铺" in tail:
                return "睡觉客房"
        return room

    # ---------- navigation to 十方堂 / 紫霄殿 from known areas ----------
    def to_shifang(self):
        for attempt in range(35):
            r = self.where()
            if r == "十方堂":
                return True
            if r == "紫霄殿":
                self.mv("s"); continue
            if r in ("左配殿",):
                self.mv("e"); continue
            if r in ("右配殿",):
                self.mv("w"); continue
            if r == "食物客房":
                self.mv("e"); continue
            if r == "睡觉客房":
                self.mv("w"); continue
            if r == "后堂":
                self.mv("s"); continue
            if r == "前院":
                self.mv("s"); continue
            if r == "后院":
                self.mv("s"); continue
            if r == "后门":
                self.mv("s"); continue
            if r == "龟泉":
                self.mv("w"); continue
            if r == "东厢走廊":
                self.mv("w"); continue
            if r == "俞岱岩住处":
                self.mv("w"); continue
            if r == "丹房":
                self.send("zhanqi", wait=2.0)
                self.mv("n"); continue
            if r == "龙虎殿":
                self.mv("nu"); continue
            if r == "石阶":
                # could be the 石阶 by 龙虎殿, or one near 复真观
                ex = self.look()[1]
                if "westup" in ex:
                    self.mv("wu"); continue
                if "northdown" in ex and "northeast" in ex:
                    self.path(["ne", "nd", "nw", "w", "su", "se"])  # -> 剑河桥
                    continue
                if "southup" in ex and "northeast" in ex:
                    self.mv("ne"); continue
                if "southeast" in ex and "northdown" in ex:
                    self.mv("se"); continue
                if "southeast" in ex:
                    self.mv("w"); continue
                if "southup" in ex and "east" in ex:
                    self.mv("su"); continue
                log(f"unknown 石阶 exits: {ex}")
                return False
            if r == "复真观":
                self.mv("sw"); continue
            if r in ("复真观二层",):
                self.mv("down"); continue
            if r in ("复真观三层",):
                self.mv("down"); continue
            if r in ("复真观四层",):
                self.mv("down"); continue
            if r == "九曲黄河墙":
                self.mv("nd"); continue
            if r == "狮子峰":
                self.mv("nd"); continue
            if r == "太子坡":
                self.mv("nw"); continue
            if r == "剑河桥":
                self.mv("w"); continue
            if r == "上十八盘":
                ex = self.look()[1]
                if "east" in ex and "northwestup" in ex:
                    self.mv("nwu")
                elif "southeastdown" in ex and "south" in ex and "enter" not in ex:
                    self.mv("s")
                elif "north" in ex and "northwestup" in ex:
                    self.mv("nwu")
                elif "enter" in ex:
                    self.mv("s")
                else:
                    log(f"unknown 上十八盘 exits: {ex}")
                    return False
                continue
            if r == "天柱峰下":
                self.mv("nd"); continue
            if r == "会仙桥":
                self.mv("n"); continue
            if r == "一天门":
                self.mv("e"); continue
            if r == "朝天宫":
                self.mv("nd"); continue
            if r == "山路":
                ex = self.look()[1]
                if "southup" in ex and "north" in ex:
                    self.mv("n")
                elif "southwestup" in ex and "northeastdown" in ex:
                    self.mv("ned")
                elif "northwest" in ex and "southeast" in ex:
                    self.mv("nw")
                else:
                    log(f"unknown 山路 exits: {ex}")
                    return False
                continue
            if r == "七星树":
                self.mv("neu"); continue
            if r == "乌鸦岭":
                self.mv("ned"); continue
            if r == "南天门":
                self.mv("se"); continue
            if r == "小校场":
                ex = self.look()[1]
                cand = [d for d in ["e", "w", "ne", "nw", "se", "sw", "n", "s"] if d in re.findall(r"[a-z]+", ex)]
                for d in cand or ["e", "w", "n", "s"]:
                    self.mv(d)
                    if self.where() == "十方堂":
                        return True
                continue
            log(f"to_shifang: don't know route from {r}")
            if not self.bot.ensure_online():
                return False
        return self.where() == "十方堂"

    def to_zixiao(self):
        if not self.to_shifang():
            return False
        return self.mv("n", "紫霄殿")

    # ---------- supplies ----------
    def supply(self, force=False):
        hp = self.bot.hp()
        if not hp:
            return
        food = hp.get("食物", 300)
        water = hp.get("饮水", 300)
        if food < 110 or force:
            log(f"food {food}: going to eat")
            if self.to_zixiao():
                self.mv("w"); self.mv("w")
                for item in ["zhou", "baicai", "shanyao"]:
                    self.send(f"get {item}", wait=2.0)
                    full = False
                    for _ in range(5):
                        out = self.send(f"eat {item}", wait=2.0)
                        if "太饱" in out or "吃不下" in out:
                            full = True
                            break
                        if "没有" in out:
                            break
                    if full:
                        break
                self.to_shifang()
        if water < 110:
            log(f"water {water}: going to drink")
            if self.to_zixiao():
                self.path(["n", "n", "e"])
                self.send("drink", wait=2.5)
                self.to_shifang()

    def maze_walk_to_library(self):
        """From 龙虎殿 walk to 复真观 using exit signatures (some steps occasionally do not move)."""
        dirs = {"north": "n", "south": "s", "east": "e", "west": "w", "northeast": "ne",
                "northwest": "nw", "southeast": "se", "southwest": "sw", "northup": "nu",
                "northdown": "nd", "southup": "su", "southdown": "sd", "eastup": "eu",
                "eastdown": "ed", "westup": "wu", "westdown": "wd", "northeastup": "neu",
                "northeastdown": "ned", "northwestup": "nwu", "northwestdown": "nwd",
                "southeastup": "seu", "southeastdown": "sed", "southwestup": "swu",
                "southwestdown": "swd", "up": "up", "down": "down", "enter": "enter"}
        for _ in range(40):
            room, ex, tail = self.look()
            if room == "复真观":
                return True
            es = set(dirs[x] for x in re.findall(r"[a-z]+", ex) if x in dirs)
            if room == "龙虎殿":
                d = "ed"
            elif room == "石阶":
                if es == {"wu", "swu", "n"} or ("wu" in es and "n" in es):
                    d = "n"
                elif "nd" in es and "se" in es:
                    d = "nd"
                elif "su" in es and "e" in es and "se" not in es:
                    d = "e"
                elif "se" in es and "w" in es:
                    d = "se"
                elif "su" in es and "ne" in es:
                    d = "su"
                else:
                    log(f"lib maze: unknown 石阶 exits {es}"); return False
            elif room == "上十八盘":
                if "enter" in es:
                    d = "sed"
                elif es == {"n", "nwu"}:
                    d = "n"
                elif es == {"s", "sed"} or ("sed" in es and "s" in es):
                    d = "sed"
                elif "e" in es and "nwu" in es:
                    d = "e"
                else:
                    log(f"lib maze: unknown 上十八盘 exits {es}"); return False
            elif room == "剑河桥":
                d = "nw"
            elif room == "太子坡":
                d = "su"
            elif room == "狮子峰":
                d = "sw"
            elif room == "九曲黄河墙":
                d = "ne"
            else:
                log(f"lib maze: unexpected room {room} exits {es}"); return False
            self.mv(d)
        return False

    # ---------- quest helpers ----------
    def ask_quest(self):
        out = ""
        for _ in range(3):
            out = self.send("ask chongxu about quest", wait=5.0, quiet=0.9)
            if "这里没有这个人" in out:
                self.to_shifang()
                continue
            if "说话太快" in out:
                time.sleep(2.5)
                continue
            marker = "你向冲虚道长打听有关『quest』的消息"
            idx = out.rfind(marker)
            if idx != -1:
                out = out[idx:]
            return out
        return out

    def cancel(self, why=""):
        # Always stand in 十方堂 first, otherwise 冲虚道长 answers nothing
        # ("这里没有这个人。") and the quest stays unfinished.
        if self.where() != "十方堂":
            self.to_shifang()
        out = ""
        for attempt in range(4):
            # to_shifang() can stop early (e.g. route back from 复真观 passes the
            # 上十八盘 maze); never send cancel unless we really stand in 十方堂.
            here = self.where()
            tries = 0
            while here != "十方堂" and tries < 3:
                self.to_shifang()
                here = self.where()
                tries += 1
            if here != "十方堂":
                log(f"cancel ({why}): cannot reach 十方堂, still at {here}")
                time.sleep(2.0)
                continue
            out = self.send("ask chongxu about cancel", wait=4.0, quiet=0.8)
            if "取消" not in out:
                out += self.bot.wait_output(3.0)
            if "这里没有这个人" in out:
                self.to_shifang()
                continue
            if "说话太快" in out and "取消" not in out:
                time.sleep(2.5)
                more = self.bot.wait_output(3.0)
                out += more
                if "取消" in more:
                    break
                continue
            break
        self.stats["cancel"] += 1
        log(f"cancel ({why}): {' '.join(clean(out).split())[-100:]}")
        time.sleep(2.2)
        return out

    def turnin(self):
        if self.where() != "十方堂":
            self.to_shifang()
        out = self.send("ask chongxu about success", wait=4.0, quiet=0.8)
        c = clean(out)
        m = re.search(r"(\S+?)点经验", c)
        log(f"turnin: {' '.join(c.split())[:160]}")
        return out

    def game_time(self):
        out = self.send("time", wait=3.0, until="时分")
        if "时分" not in out:
            out += self.bot.wait_output(4.0, until="时分")
        m = re.search(r"侠纪年☆\S*?日(\S+?)时分", out)
        if not m:
            lk = self.send("look", wait=3.0)
            m = re.search(r"现在是(\S+?)时分", lk)
        return m.group(1) if m else ""

    # ---------- 阵法 ----------
    def do_zhenfa(self):
        ok = wq.do_zhenfa(self.bot, turn_in=False)
        self.to_shifang()
        if ok:
            self.turnin()
            self.stats["zhenfa"] += 1
            return True
        # maybe finished but not detected; try turn in
        out = self.turnin()
        if "奖励" in out or "完成了阵法" in out:
            self.stats["zhenfa"] += 1
            return True
        self.cancel("zhenfa failed")
        return False

    # ---------- 采气 ----------
    TO_TIANZHU = ["n", "n", "n", "n", "n", "nw", "sed", "se", "swu", "swd", "s", "su", "w", "s", "su"]

    def do_caiqi(self):
        t = self.game_time()
        log(f"caiqi quest, game time label: {t}")
        if t and t not in ("午夜", "正午", "晌午", "深夜"):
            self.cancel(f"caiqi outside 子午 (time={t}) or too late in window")
            return False
        if not self.path(self.TO_TIANZHU):
            self.to_shifang()
            self.cancel("caiqi route failed")
            return False
        r = self.where()
        if r != "天柱峰下":
            log(f"caiqi: not at 天柱峰下 but {r}")
            self.to_shifang()
            self.cancel("caiqi route failed")
            return False
        out = self.send("caiqi", wait=5.0, quiet=1.0)
        log(f"caiqi: {' '.join(clean(out).split())[:200]}")
        if "仅子午" in out or "不懂" in out:
            self.to_shifang()
            self.cancel("caiqi refused")
            return False
        # wait for completion
        buf = out
        end = time.time() + 60
        while time.time() < end:
            chunk = self.bot.pull()
            if chunk:
                buf += chunk
                if re.search(r"采气完毕|完成|睁开|收功|站了起来|体会", chunk):
                    break
            time.sleep(0.5)
        time.sleep(1)
        log(f"caiqi end: {' '.join(clean(buf).split())[-200:]}")
        self.to_shifang()
        out = self.turnin()
        if "奖励" in out or "完成" in out:
            self.stats["caiqi"] += 1
            return True
        if "没有完成" in out or "还没" in out:
            self.cancel("caiqi not completed")
        return False

    # ---------- 炼丹 ----------
    COLOR_CMD = {"31": "change L", "35": "change M", "33": "change H"}

    def flame_color(self, raw):
        """Return colour code of the flame core (^ chars) in the last furnace drawing."""
        idx = raw.rfind("&")
        if idx < 0:
            return None
        seg = raw[max(0, idx - 2500):idx]
        cols = re.findall(r"\x1b\[1;(\d\d)m\^", seg)
        return cols[-1] if cols else None

    def do_liandan(self):
        if not self.to_zixiao():
            return False
        if not self.path(["n", "n", "n", ("e", "东厢走廊"), ("e", "俞岱岩")]):
            self.to_shifang(); self.cancel("liandan route failed"); return False
        out = self.send("ask yu about 炼丹", wait=4.0, quiet=0.8)
        log(f"yu: {' '.join(clean(out).split())[:160]}")
        if not self.mv("s", "丹房"):
            self.to_shifang(); self.cancel("liandan route failed"); return False
        self.send("zuo", wait=3.0)
        pos = raw_size()
        out = self.send("kan", wait=3.0)
        adjusts = 0
        result = None
        end = time.time() + 150
        handled_len = 0
        while time.time() < end:
            raw = raw_since(pos)
            plain = re.sub(r"\x1b\[[0-9;]*m", "", raw)
            if re.search(r"炼丹成功|炼好了|丹药炼成|成功炼|大功告成|炼成了|成丹了", plain):
                result = "ok"; break
            if "废了" in plain or "导致丹炉爆炸了" in plain or "没有看好" in plain or "炸" in plain.replace("导致丹炉爆炸！", ""):
                result = "fail"; break
            k = plain.count("减弱")
            if k > handled_len:
                # locate the k-th 减弱 and take drawing after it
                p = -1
                for _ in range(k):
                    p = plain.find("减弱", p + 1)
                col = self.flame_color(raw)
                # colour of drawing following this event: search raw after event text
                cmd = self.COLOR_CMD.get(col)
                log(f"liandan: flame weakened #{k}, core colour code={col} -> {cmd or 'none (cyan?)'}")
                if cmd:
                    self.bot._raw_send(cmd)
                    adjusts += 1
                handled_len = k
            time.sleep(0.3)
        raw = raw_since(pos)
        plain = re.sub(r"\x1b\[[0-9;]*m", "", raw)
        log(f"liandan result={result}: {' '.join(plain.split())[-220:]}")
        for _ in range(30):
            # Already in 俞岱岩住处 (e.g. the first "n" arrived but its reply was
            # lost during a reconnect, so mv() reported failure)? Then "n" would
            # only bump into the north wall; stop here instead of retrying.
            room = self.look()[0]
            if room and "俞岱岩" in room:
                break
            # Still in 丹房: stand up from the cushion (no-op if already standing),
            # then walk north into 俞岱岩住处.
            o = self.send("zhanqi", wait=2.5)
            if self.mv("n", "俞岱岩"):
                break
            room = self.look()[0]
            if room and "俞岱岩" in room:
                log("liandan: already at 俞岱岩住处 after move north")
                break
            time.sleep(2.0)
        out = self.send("ask yu about 炼丹", wait=4.0, quiet=0.8)
        log(f"yu: {' '.join(clean(out).split())[:160]}")
        self.to_shifang()
        if result == "ok" or "复命" in out or "不错" in out:
            o = self.turnin()
            if "奖励" in o or "完成" in o:
                self.stats["liandan"] += 1
                return True
        self.cancel("liandan failed/unknown")
        return False

    # ---------- library ----------
    LIB_TO = ["ed", "n", "sed", "n", "sed", "e", "nw", "nd", "e", "se", "su", "sw", "su", "ne"]

    def permit_xiashan(self):
        if not self.to_zixiao():
            return False
        self.send("ask song yuanqiao about 下山", wait=3.0)
        self.mv("s", "十方堂")
        return True

    def go_library(self):
        """Go to 复真观二层 (知客道长)."""
        if not self.permit_xiashan():
            return False
        if not self.mv("sd", "龙虎殿"):
            return False
        self.maze_walk_to_library()
        r = self.where()
        if r != "复真观":
            log(f"library route ended at {r}")
            return False
        return self.mv("up", "复真观二层")

    def find_loose_book(self, book):
        """Look on floors 2-4 for a loose copy of book; pick it up if present."""
        for floor in range(3):
            r, ex, tail = self.look()
            if book in tail:
                ids = re.findall(re.escape(book) + r"\(([^)]+)\)", tail)
                bid = ids[0].lower() if ids else "zhuang zi"
                got = False
                for k in range(1, 5):
                    out = self.send(f"get {k} {bid}" if k > 1 else f"get {bid}", wait=3.0)
                    if book in out:
                        got = True
                        break
                    if "捡起" in out:
                        # picked a different book with same id; put it back
                        self.send(f"drop {bid}", wait=2.0)
                        continue
                    break
                inv = self.send("i", wait=3.0)
                if got and book in inv:
                    log(f"picked up loose {book} on {r}")
                    return True
                # maybe id differs; check
                log(f"get attempt: {clean(out).strip()[:80]}")
            if "up" in ex and floor < 2:
                self.mv("up")
        return False

    # ---------- 诵经 / 还书 ----------
    # Routes from 十方堂 to safe, mapped temple rooms where chanting is allowed.
    # Each step is (direction, expected room name) and is verified by mv().
    SAFE_CHANT_PLACES = {
        "十方堂": [],
        "紫霄殿": [("n", "紫霄殿")],
        "左配殿": [("n", "紫霄殿"), ("w", "左配殿")],
        "右配殿": [("n", "紫霄殿"), ("e", "右配殿")],
        "后堂": [("n", "紫霄殿"), ("n", "后堂")],
        "膳房": [("n", "紫霄殿"), ("n", "后堂"), ("e", "膳房")],
        "前院": [("n", "紫霄殿"), ("n", "后堂"), ("n", "前院")],
        "龟泉": [("n", "紫霄殿"), ("n", "后堂"), ("n", "前院"), ("e", "龟泉")],
        "后院": [("n", "紫霄殿"), ("n", "后堂"), ("n", "前院"), ("n", "后院")],
        "西廊": [("n", "紫霄殿"), ("n", "后堂"), ("n", "前院"), ("n", "后院"), ("w", "西廊")],
        "东厢走廊": [("n", "紫霄殿"), ("n", "后堂"), ("n", "前院"), ("n", "后院"), ("e", "东厢走廊")],
        "武器室": [("n", "紫霄殿"), ("n", "后堂"), ("n", "前院"), ("n", "后院"), ("e", "东厢走廊"), ("n", "武器室")],
        "茶室": [("n", "紫霄殿"), ("n", "后堂"), ("n", "前院"), ("n", "后院"), ("e", "东厢走廊"), ("s", "茶室")],
        "俞岱岩住处": [("n", "紫霄殿"), ("n", "后堂"), ("n", "前院"), ("n", "后院"), ("e", "东厢走廊"), ("e", "俞岱岩")],
        "丹房": [("n", "紫霄殿"), ("n", "后堂"), ("n", "前院"), ("n", "后院"), ("e", "东厢走廊"), ("e", "俞岱岩"), ("s", "丹房")],
        "小校场": [("e", "小校场")],
    }
    BOOK_RE = re.compile(r"([^\s│()]+?)\((Zhuang zi|Jing|Dao de jing|Daojing)\)", re.I)

    @staticmethod
    def cn_num(s):
        digits = {"零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
                  "六": 6, "七": 7, "八": 8, "九": 9, "两": 2}
        if s.isdigit():
            return int(s)
        total, cur = 0, 0
        for ch in s:
            if ch in digits:
                cur = digits[ch]
            elif ch == "十":
                total += (cur or 1) * 10
                cur = 0
            elif ch == "百":
                total += (cur or 1) * 100
                cur = 0
        return total + cur

    def inventory(self):
        out = self.send("i", wait=3.0, quiet=0.8)
        if "携带" not in out:
            out += self.bot.wait_output(3.0)
        return clean(out)

    def held_books(self):
        """Return [(book name, id)] of scripture books currently carried."""
        inv = self.inventory()
        found = []
        for name, bid in self.BOOK_RE.findall(inv):
            if "宝典" in name:
                continue
            found.append((name.strip(), bid.lower()))
        return found

    def at_library(self):
        r, ex, tail = self.look()
        return r == "复真观二层" and "知客道长" in tail

    def ensure_library(self):
        if self.at_library():
            return True
        r = self.where()
        if r in ("复真观三层", "复真观四层"):
            while self.where() in ("复真观三层", "复真观四层"):
                self.mv("down")
            return self.at_library()
        if r == "复真观":
            self.mv("up", "复真观二层")
            return self.at_library()
        return self.go_library()

    def return_books(self):
        """Return every borrowed scripture book to 知客道长 (give <id> to zhike).

        Verified in game: 'give zhuang zi to zhike' -> '你归还了借走的道教典籍「…」。'
        Returns True when no scripture book is left in the inventory.
        """
        books = self.held_books()
        if not books:
            return True
        if not self.ensure_library():
            log(f"return_books: cannot reach 复真观二层 (at {self.room}); holding {books}")
            return False
        for attempt in range(3):
            books = self.held_books()
            if not books:
                return True
            for name, bid in books:
                out = self.send(f"give {bid} to zhike", wait=3.0, quiet=0.8)
                log(f"return {name}: {' '.join(clean(out).split())[:120]}")
                time.sleep(1.0)
        left = self.held_books()
        if left:
            log(f"return_books: still holding {left}")
        return not left

    def register_lost_book(self):
        """Ask 知客道长 to register a lost book ('ask zhike about 遗失').

        Returns 'ok' if the registration went through, 'contribution' if the NPC
        demands more sect contribution, otherwise 'unknown'.
        """
        if not self.ensure_library():
            return "unknown"
        out = self.send("ask zhike about 遗失", wait=3.5, quiet=0.8)
        c = " ".join(clean(out).split())
        log(f"lost-book registration: {c[:160]}")
        if "更多贡献" in c:
            return "contribution"
        if "这里没有这个人" in c:
            return "unknown"
        if re.search(r"登记了|已经登记|可以再借|注销|销了", c):
            return "ok"
        return "unknown"

    def read_page(self, n):
        """Run 'page N' and parse the page.

        Page layout (from session.log):
            庄子·杂篇·庚桑楚(4)
            ====...====
            ==      <text>      ==
            ====...====
            庄子·杂篇「上卷」            第四页/总一百八十五页
        Returns dict(chapter, section, page, total, text) or None.
        """
        for attempt in range(4):
            out = self.send(f"page {n}", wait=3.5, quiet=0.8, until="诵经\\(chanting\\)")
            if "诵经(chanting)" not in out:
                out += self.bot.wait_output(3.0, until="诵经\\(chanting\\)")
            c = clean(out)
            if "正忙" in c and "诵经(chanting)" not in c:
                time.sleep(2.0)
                continue
            lines = c.splitlines()
            start = None
            for i, l in enumerate(lines):
                if re.match(r"^\s*={10,}\s*$", l):
                    start = i
                    break
            if start is None or start == 0:
                if attempt < 3:
                    time.sleep(1.5)
                    continue
                return None
            head = None
            for j in range(start - 1, -1, -1):
                if lines[j].strip():
                    head = lines[j].strip()
                    break
            hm = re.match(r"^(.+?)\((\d+)\)\s*$", head or "")
            body = []
            end = None
            for k in range(start + 1, len(lines)):
                if re.match(r"^\s*={10,}\s*$", lines[k]):
                    end = k
                    break
                body.append(lines[k])
            if not hm or end is None:
                return None
            text = "".join(body).replace("=", "")
            text = re.sub(r"\s+", "", text)
            pm = re.search(r"第([零一二三四五六七八九十百两\d]+)页/总([零一二三四五六七八九十百两\d]+)页",
                           "\n".join(lines[end + 1:end + 3]))
            page = self.cn_num(pm.group(1)) if pm else n
            total = self.cn_num(pm.group(2)) if pm else None
            return {"chapter": hm.group(1), "section": int(hm.group(2)),
                    "page": page, "total": total, "text": text}
        return None

    def book_chapters(self):
        out = self.send("l zhuang zi", wait=3.0, quiet=0.8)
        m = re.search(r"包含[^的]*的([^。]+)。", clean(out))
        if not m:
            return []
        return [x.strip() for x in re.split(r"[、，,]", m.group(1)) if x.strip()]

    def find_section(self, chapter, section):
        """Locate the book page whose header is '<chapter>(<section>)' by binary search."""
        first = self.read_page(1)
        if not first or not first.get("total"):
            log("songjing: cannot read page 1 of the book")
            return None
        chapters = self.book_chapters()
        short = chapter.split("·")[-1]

        def key(info):
            ch = info["chapter"].split("·")[-1]
            if chapters and ch in chapters and short in chapters:
                ci, ti = chapters.index(ch), chapters.index(short)
            elif ch == short:
                ci = ti = 0
            else:
                # unknown order: fall back to name comparison only for equality
                return None
            return (ci, info["section"]), (ti, section)

        cache = {1: first}
        lo, hi = 1, first["total"]
        probes = 0
        while lo <= hi and probes < 16:
            mid = (lo + hi) // 2
            info = cache.get(mid) or self.read_page(mid)
            probes += 1
            if not info:
                log(f"songjing: page {mid} unreadable")
                return None
            cache[mid] = info
            if info["chapter"].split("·")[-1] == short and info["section"] == section:
                return info
            kk = key(info)
            if kk is None:
                break
            if kk[0] < kk[1]:
                lo = mid + 1
            else:
                hi = mid - 1
        # Fallback: linear scan (bounded) in case chapter order was unknown.
        for p in range(1, min(first["total"], 200) + 1):
            info = cache.get(p) or self.read_page(p)
            if info and info["chapter"].split("·")[-1] == short and info["section"] == section:
                return info
        log(f"songjing: section {chapter}({section}) not found in book")
        return None

    def go_chant_place(self, place):
        steps = self.SAFE_CHANT_PLACES.get(place)
        if steps is None:
            return False
        if not self.to_shifang():
            return False
        if self.where() != "十方堂":
            return False
        for d, exp in steps:
            if not self.mv(d, exp):
                return False
        r = self.where()
        return r == place or (place == "客房" and r in ("食物客房", "睡觉客房"))

    def chant(self, page, text):
        """Send 'chanting <page> <text>' and wait until chanting finishes."""
        pos_before = None
        out = self.send(f"chanting {page} {text}", wait=6.0, quiet=1.5)
        buf = out
        end = time.time() + max(60, len(text) * 2.0 + 30)
        while time.time() < end:
            chunk = self.bot.pull()
            if chunk:
                buf += chunk
            c = clean(buf)
            if re.search(r"诵经完毕|诵经完成|诵完|完成了诵经|诵读完毕|你站了起来|恍然|有所领悟|心领神会", c):
                break
            if re.search(r"什么？|没有这本书|不对|错误|不是这里|这里不是", c) and len(c) < 400:
                break
            # still chanting: busy replies arrive when probing; just wait
            time.sleep(1.0)
        time.sleep(2.0)
        buf += self.bot.pull()
        c = " ".join(clean(buf).split())
        log(f"chanting {page}: {c[:120]} ... {c[-160:]}")
        return buf

    def songjing_abort(self, why):
        """Return any borrowed book, go back to 十方堂 and cancel the quest."""
        self.return_books()
        self.to_shifang()
        self.cancel(why)
        return False

    def do_songjing(self, text):
        m = re.search(r"诵唱(\S+?)的(\S+?)\((\d+)\)", text)
        loc = re.search(r"要在(\S+?)熟读典籍", text)
        if not m:
            self.to_shifang()
            self.cancel("songjing parse failed")
            return False
        book, chapter, section = m.group(1), m.group(2), int(m.group(3))
        place = loc.group(1) if loc else "?"
        st = self.bot.hpbrief()
        exp = st.get("exp", 0) or 0
        log(f"songjing: book={book} chapter={chapter}({section}) place={place} exp={exp}")

        held = self.held_books()
        borrowed = any(name == book for name, _ in held)
        if exp < 2000 and not borrowed:
            if self.go_library() and self.find_loose_book(book):
                borrowed = True
            else:
                return self.songjing_abort("songjing: cannot borrow before exp 2000 and no loose copy")

        if not borrowed:
            # Holding a different scripture book blocks borrowing: return it first.
            if held:
                log(f"songjing: holding other books {held}; returning first")
                self.return_books()
            if not self.ensure_library():
                return self.songjing_abort("songjing: library route failed")
            out = self.send(f"jie {book}", wait=3.0, quiet=0.8)
            log(f"jie: {' '.join(clean(out).split())[:120]}")
            if "先还上图书" in out:
                if self.held_books():
                    self.return_books()
                    out = self.send(f"jie {book}", wait=3.0, quiet=0.8)
                    log(f"jie retry: {' '.join(clean(out).split())[:120]}")
                if "先还上图书" in out:
                    reg = self.register_lost_book()
                    if reg == "ok":
                        out = self.send(f"jie {book}", wait=3.0, quiet=0.8)
                        log(f"jie after registration: {' '.join(clean(out).split())[:120]}")
                    if "先还上图书" in out:
                        # Lost book not registered (needs more sect contribution):
                        # cancel so 炼丹/阵法 can earn contribution meanwhile.
                        return self.songjing_abort(f"songjing: lost book not registered ({reg})")
            if "2000" in out:
                return self.songjing_abort("songjing: borrow service locked")
            borrowed = any(name == book for name, _ in self.held_books())
            if not borrowed:
                return self.songjing_abort("songjing: borrow failed")

        if place not in self.SAFE_CHANT_PLACES:
            log(f"songjing: place {place} is not a verified safe temple room; skipping quest")
            return self.songjing_abort(f"songjing: unsafe/unmapped place {place}")

        info = self.find_section(chapter, section)
        if not info or not info.get("text"):
            return self.songjing_abort("songjing: target page not found")
        log(f"songjing: target {info['chapter']}({info['section']}) = book page {info['page']}, {len(info['text'])} chars")

        if not self.go_chant_place(place):
            return self.songjing_abort(f"songjing: route to {place} failed (at {self.room})")
        # Avoid chanting (busy, cannot flee) if a hostile NPC is present.
        r, ex, tail = self.look()
        if re.search(r"土匪|强盗|蒙面人|山贼", tail or ""):
            return self.songjing_abort(f"songjing: hostile NPC at {place}")
        self.chant(info["page"], info["text"])

        self.return_books()
        self.to_shifang()
        o = self.turnin()
        if "奖励" in o or "完成" in o:
            self.stats["songjing"] += 1
            return True
        log("songjing: turn-in not accepted; cancelling")
        self.cancel("songjing not completed")
        return False

    # ---------- main loop ----------
    def loop(self, minutes=50.0, learn_every=6):
        deadline = time.monotonic() + minutes * 60  # monotonic: host suspend/freeze must not eat the quest budget
        self.to_shifang()
        n = 0
        idle = 0
        while time.monotonic() < deadline:
            if self.fullme_block:
                log("fullme block detected; stopping quest loop")
                break
            if time.time() - getattr(self, "_last_supply", 0) > 90:
                self._last_supply = time.time()
                self.supply()
            out = self.ask_quest()
            c = clean(out)
            if not c.strip():
                c = clean(self.bot.wait_output(4.0))
            if "请稍等" in c:
                idle += 1
                time.sleep(4)
                continue
            if "任务在身" in c:
                log("have unfinished quest; cancelling")
                if self.held_books():
                    self.return_books()
                    self.to_shifang()
                self.cancel("unfinished")
                continue
            if "fullme" in c:
                log("冲虚 demands fullme: " + " ".join(c.split())[:100])
                self.fullme_block = True
                break
            if "阵法演练" in c or "五行阵" in c:
                log("quest: 阵法")
                self.do_zhenfa()
            elif "采气" in c:
                log("quest: 采气")
                self.do_caiqi()
            elif "炼丹" in c or "丹炉" in c:
                log("quest: 炼丹")
                self.do_liandan()
            elif "诵唱" in c or "诵经" in c:
                log("quest: 诵经")
                self.do_songjing(c)
            elif "侠客" in c or "崔老汉" in c or "下山一趟" in c:
                log("quest: 侠客 (combat) -> cancel: " + " ".join(c.split())[:120])
                self.cancel("xiake skipped")
            else:
                log("unknown quest reply: " + " ".join(c.split())[:200])
                time.sleep(5)
                continue
            n += 1
            st = self.bot.hpbrief()
            log(f"status: exp={st.get('exp')} pot={st.get('pot')} max_neili={st.get('max_neili')} stats={self.stats}")
            time.sleep(2)
        self.to_shifang()
        log(f"loop end: {self.stats}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "loop"
    q = Q()
    if cmd == "loop":
        mins = float(sys.argv[2]) if len(sys.argv) > 2 else 50.0
        q.loop(mins)
    elif cmd == "where":
        print(q.where())
    elif cmd == "shifang":
        print(q.to_shifang(), q.where())
    elif cmd == "lib":
        print(q.go_library(), q.where())
