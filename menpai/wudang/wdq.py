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
        for attempt in range(6):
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
        out = self.send("ask chongxu about cancel", wait=4.0, quiet=0.8)
        self.stats["cancel"] += 1
        log(f"cancel ({why}): {clean(out).strip()[-80:]}")
        time.sleep(2.2)
        return out

    def turnin(self):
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

    def do_songjing(self, text):
        m = re.search(r"诵唱(\S+?)的(\S+?)\((\d+)\)", text)
        loc = re.search(r"要在(\S+?)熟读典籍", text)
        if not m:
            self.cancel("songjing parse failed")
            return False
        book, chapter, page = m.group(1), m.group(2), m.group(3)
        place = loc.group(1) if loc else "?"
        st = self.bot.hpbrief()
        exp = st.get("exp", 0)
        log(f"songjing: book={book} chapter={chapter}({page}) place={place} exp={exp}")
        if exp < 2000:
            # check for a loose copy in the library
            if self.go_library() and self.find_loose_book(book):
                log("have book but chanting automation not ready; keeping quest")
                self.to_shifang()
                return False
            self.to_shifang()
            self.cancel("songjing: cannot borrow before exp 2000 and no loose copy")
            return False
        if not self.go_library():
            self.to_shifang()
            return False
        out = self.send(f"jie {book}", wait=3.0)
        log(f"jie: {clean(out).strip()[:120]}")
        inv = self.send("i", wait=3.0)
        if book not in inv:
            self.to_shifang()
            self.cancel("songjing: borrow failed")
            return False
        self.pending_songjing = (book, chapter, int(page), place)
        log("songjing: borrowed book; chanting not automated yet")
        self.to_shifang()
        return False

    # ---------- main loop ----------
    def loop(self, minutes=50.0, learn_every=6):
        deadline = time.time() + minutes * 60
        self.to_shifang()
        n = 0
        idle = 0
        while time.time() < deadline:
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
