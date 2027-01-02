#!/usr/bin/env python3
"""武当 novice quest runner (冲虚道长) on top of bot.py.

Usage: wdq.py loop [minutes]
Never speaks in public channels (bot.py blocks speech commands).
"""
import fcntl, os, re, sys, time, json

# Sect bots live in menpai/wudang/, so the repository root is two levels up.
# Adding it to sys.path lets the script run both as "python3 -m menpai.wudang.wdq"
# and directly as "python3 menpai/wudang/wdq.py".
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from base.bot import Bot, ANSI_RE
from common.combat import (
    CombatEngine,
    OUTCOME_MISSING_TARGET,
    OUTCOME_MULTI_AGGRO,
    OUTCOME_RETREAT,
    OUTCOME_UNCONSCIOUS,
    OUTCOME_VICTORY,
    count_aggro_lines,
    has_wielded_weapon,
    wudang_sword_config,
)
from menpai.wudang import wudang_quests as wq
from common import fullme

DIR = os.environ.get("OPENXKX_DIR") or REPO_ROOT

# ---------------------------------------------------------------- periodic fullme
# The quest loop used to solve fullme only when 冲虚 refused a quest, so while
# questing the character went an hour or more without fullme (07:43 -> 08:55 on
# 2026-12-24, with 「活跃度已经偏低」 at 08:28 and 08:43). Reuse the trainer's
# watcher (same state file fullme_train.state, same session.log scan, same
# 15.5 min period and failure/cooldown backoff) at the safe point between quests,
# just before asking 冲虚 for the next one.
try:
    from menpai.wudang import train_wudang as _tw
except Exception:  # pragma: no cover - keep questing if the trainer cannot load
    _tw = None


def periodic_fullme(bot, solver=None):
    """Between-quest hook: solve fullme when due or when a notice was seen.

    Never raises. Returns True only if a fullme was solved.
    """
    if _tw is None:
        return False
    old_log = _tw.log
    _tw.log = log  # trainer log goes to stdout only; route it into quest.log
    try:
        return bool(_tw.maybe_fullme(bot, solver=solver))
    except Exception as e:
        log(f"periodic fullme: check error {type(e).__name__}; questing continues")
        return False
    finally:
        _tw.log = old_log
RAW = os.path.join(DIR, "session.raw.log")
QLOG = os.path.join(DIR, "quest.log")


def _under_unittest():
    # "python3 -m unittest discover -s tests" imports unittest before the tests
    # import wdq, so offline tests never append to the live quest.log.
    main = sys.modules.get("__main__")
    return "unittest" in sys.modules or "pytest" in sys.modules or \
        os.path.basename(getattr(main, "__file__", "") or "").startswith("unittest")


def quest_log_path():
    override = os.environ.get("OPENXKX_QUEST_LOG")
    if override:
        return override
    if _under_unittest():
        import tempfile
        return os.path.join(tempfile.gettempdir(), "openxkx-unittest-quest.log")
    return QLOG


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(quest_log_path(), "a", encoding="utf-8") as f:
        f.write(line + "\n")


def clean(text):
    return "\n".join(l for l in text.splitlines() if not l.strip().startswith(">>>"))


def songjing_text_from_held_desc(desc):
    """Turn 冲虚's held-诵经 description into the assignment wording do_songjing parses.

    「你的诵经任务需要你在十方堂诵唱庄子·杂篇「下卷」的庄子·杂篇·让王(29)。」
    -> 「今天全派弟子要在十方堂熟读典籍，据说要诵唱庄子·杂篇「下卷」的庄子·杂篇·让王(29)。」
    """
    if not desc:
        return None
    flat = "".join(desc.split())
    m = re.search(r"需要你在(\S+?)诵唱(\S+)", flat)
    if not m:
        return None
    place, rest = m.group(1), m.group(2)
    return f"今天全派弟子要在{place}熟读典籍，据说要诵唱{rest}"


def classify_quest_reply(text):
    """Identify the quest type in a cleaned ask-quest reply, or None."""
    if not text:
        return None
    if "阵法演练" in text or "五行阵" in text:
        return "zhenfa"
    if "采气" in text:
        return "caiqi"
    if "炼丹" in text or "丹炉" in text:
        return "liandan"
    if "诵唱" in text or "诵经" in text:
        return "songjing"
    if "侠客" in text or "崔老汉" in text or "下山一趟" in text:
        return "xiake"
    return None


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


# 道德经 page header: '第二十六章' or '第二十章(1)' (verified 2026-12-23 on 道德经「上卷」).
DAODE_HEAD_RE = re.compile(r"^第([零一二三四五六七八九十百\d]+)章(?:\((\d+)\))?\s*$")
# 诵经 quest wording for 道德经: '据说要诵唱道德经「上卷」的第二十六章。'
DAODE_QUEST_RE = re.compile(r"诵唱(道德经「[上下]卷」)的第([零一二三四五六七八九十百\d]+)章")

PAGE_FOOT_RE = re.compile(
    r"^\s*(\S+?)\s+第([零一二三四五六七八九十百两\d]+)页/总([零一二三四五六七八九十百两\d]+)页")


def parse_page(text, n=None, cn_num=None):
    """Parse the output of 'page N'.

    Layout:
        庄子·杂篇·让王(19)
        ====...====
        ==   <text>   ==
        ====...====
        庄子·杂篇「下卷」          第十九页/总二百零八页
    Returns dict(book, chapter, section, page, total, text) or None.
    'book' is the volume title printed in the footer, which tells which of
    several carried books with the same English id was actually opened.
    """
    cn_num = cn_num or Q.cn_num
    c = clean(text)
    lines = c.splitlines()
    start = None
    for i, l in enumerate(lines):
        if re.match(r"^\s*={10,}\s*$", l):
            start = i
            break
    if start is None or start == 0:
        return None
    head = None
    for j in range(start - 1, -1, -1):
        if lines[j].strip():
            head = lines[j].strip()
            break
    # 道德经 first: '第二十章(1)' would otherwise match the 庄子 '<chapter>(<n>)' form.
    dm = DAODE_HEAD_RE.match(head or "")
    hm = None if dm else re.match(r"^(.+?)\((\d+)\)\s*$", head or "")
    body, end = [], None
    for k in range(start + 1, len(lines)):
        if re.match(r"^\s*={10,}\s*$", lines[k]):
            end = k
            break
        body.append(lines[k])
    if not (hm or dm) or end is None:
        return None
    ptext = re.sub(r"\s+", "", "".join(body).replace("=", ""))
    page, total, book = n, None, None
    for l in lines[end + 1:end + 4]:
        fm = PAGE_FOOT_RE.match(l)
        if fm:
            book = fm.group(1)
            page = cn_num(fm.group(2))
            total = cn_num(fm.group(3))
            break
    if dm:
        # 道德经 pages: header '第二十六章' or, when a chapter spans several
        # pages, '第二十章(1)'. Model it as chapter '道德经', section = chapter
        # number, part = page index inside the chapter.
        return {"book": book, "chapter": "道德经", "section": Q.cn_num(dm.group(1)),
                "part": int(dm.group(2) or 1),
                "page": page, "total": total, "text": ptext}
    return {"book": book, "chapter": hm.group(1), "section": int(hm.group(2)),
            "page": page, "total": total, "text": ptext}


# Known PKUXKX typos between book cover TOC / headers and quest wording
# (seen 2026-12-24 23:19: 'l zhuang zi' lists '养身主' while quest asks '养生主').
CHAPTER_ALIASES = {
    "养身主": "养生主",
}


def canon_chapter(name):
    short = name.split("·")[-1].strip()
    return CHAPTER_ALIASES.get(short, short)


def estimate_page(info, chapters, short, section):
    """Guess the page holding '<short>(<section>)' from a page already read.

    Each page carries exactly one section and sections are numbered from 1
    inside each chapter, so inside the target chapter
        target_page = page + (section - info.section).
    Returns None when the guess cannot be made (different chapter).
    """
    if canon_chapter(info["chapter"]) != canon_chapter(short):
        return None
    est = info["page"] + (section - info["section"])
    if info.get("total"):
        est = max(1, min(info["total"], est))
    return max(1, est)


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


HOSTILE_NPC_RE = re.compile(r"土匪|强盗|蒙面人|山贼")
EXITS_LINE_RE = re.compile(r"这里(?:明显的|唯一的)?(?:出口|方向)有[^。]*。|这里没有任何明显的出路。")


def has_hostile_npc(look_text):
    """Return True if a hostile NPC appears in the room's occupant list.

    Only inspects lines after the exits line (and ignores channel lines
    starting with '【') so room flavor prose like 茶室's "免受土匪的骚乱"
    is never misclassified as a hostile NPC.
    """
    text = clean(look_text or "")
    m = EXITS_LINE_RE.search(text)
    if m:
        body = text[m.end():]
        for line in body.splitlines():
            s = line.strip()
            if not s or s.startswith("【") or "尸体" in s or "(Corpse)" in s:
                continue
            if HOSTILE_NPC_RE.search(s):
                return True
        return False
    # Fallback when exits line is missing: require an entity ID in parens.
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("【") or "尸体" in s or "(Corpse)" in s:
            continue
        if "(" in s and ")" in s and HOSTILE_NPC_RE.search(s):
            return True
    return False


class Q:
    def __init__(self):
        self.bot = Bot(min_gap=0.8, quiet=0.5)
        self.room = None
        self.stats = {"zhenfa": 0, "caiqi": 0, "liandan": 0, "songjing": 0, "xiake": 0, "cancel": 0}
        self._identity = None
        self.fullme_block = False

    # ---------- basics ----------
    def send(self, cmd, wait=3.0, quiet=0.5, until=None):
        return self.bot.send(cmd, wait=wait, quiet=quiet, until=until)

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

    BUSY_MOVE_RE = re.compile(r"压根快不起来|你现在正忙|正忙着|动弹不得|不能移动|喘不过气|身形未稳")

    def mv(self, d, expect=None, retries=2):
        """Move one step; optionally require arriving room name to contain expect."""
        busy_waits = 0
        t = 0
        while t <= retries:
            out = self.send(d, wait=3.0)
            if "没有出路" in out or "没有掌门的同意" in out:
                log(f"move {d} blocked: {clean(out).strip()[:60]}")
                return False
            room, exits, tail = parse_room(out)
            if not room and self.BUSY_MOVE_RE.search(out) and busy_waits < 6:
                busy_waits += 1
                time.sleep(1.5)
                continue
            if not room:
                room, exits, tail = self.look()
            if room:
                self.room = room
                self.tail = tail
            if expect is None or (room and expect in room):
                return True
            t += 1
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
            back = self.TEMPLE_RETURN.get(r)
            if back:
                self.mv(back); continue
            if r == "展旗峰":
                # westup from the 山路 below 石阶/龙虎殿 (verified 2026-12-23)
                self.mv("ed"); continue
            if r == "太极真意阁":
                # sect rescue room above 龙虎殿
                self.mv("down"); continue
            if r == "东厢走廊":
                self.mv("w"); continue
            if r == "俞岱岩住处":
                self.mv("w"); continue
            if r == "丹房":
                self.send("zhanqi", wait=2.0)
                self.mv("n"); continue
            if r == "龙虎殿":
                self.mv("nu"); continue
            if r == "桃园木门":
                self.mv("n"); continue
            if r == "桃园篱笆":
                self.mv("s"); continue
            if r == "桃园小路":
                ex = set(re.findall(r"[a-z]+", self.look()[1]))
                if ex == {"east", "northwest"}:
                    self.mv("nw")
                elif "westup" in ex:
                    self.mv("wu")
                elif "west" in ex:
                    self.mv("w")
                elif ex == {"south"}:
                    self.mv("s")  # north dead-end branch
                elif ex == {"north"}:
                    self.mv("n")  # south dead-end branch
                else:
                    log(f"unknown 桃园小路 exits: {sorted(ex)}")
                    return False
                continue
            if r == "崎岖山路":
                # back up toward the 石阶: alternate northup / westup (verified 2026-12-24)
                ex = set(re.findall(r"[a-z]+", self.look()[1]))
                if "northup" in ex:
                    self.mv("nu")
                elif "westup" in ex:
                    self.mv("wu")
                else:
                    log(f"unknown 崎岖山路 exits: {sorted(ex)}")
                    return False
                continue
            if r == "谷口":
                self.mv("nwd"); continue
            # 琼台 route (walked back 2026-12-24 14:04:32-14:04:44)
            if r == "琼台":
                self.mv("nd"); continue
            if r == "大阳坡":
                self.mv("ned"); continue
            if r == "八仙观":
                self.mv("n"); continue
            if r == "回龙观":
                self.mv("swu"); continue
            if r == "磨针井":
                self.mv("swu"); continue
            if r == "石阶":
                # could be the 石阶 by 龙虎殿, one near 复真观, or the 桃园 approach
                ex = self.look()[1]
                exs = set(re.findall(r"[a-z]+", ex))
                if exs == {"eastdown", "southwest"}:
                    self.mv("sw"); continue
                if exs == {"northeast", "northwest"}:
                    self.mv("nw"); continue
                if exs == {"southwest", "northeastdown"}:
                    self.mv("sw"); continue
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
            if r == "龙泉观":
                self.mv("e"); continue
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
                sh = set(re.findall(r"[a-z]+", ex))
                if sh == {"east", "southup", "northwestdown"} or sh == {"east", "northeast"}:
                    if self._return_from_xiake_area():
                        return True
                    continue
                if sh == {"northwestdown", "southeastup"}:
                    self.mv("nwd")  # 谷口 -> 回龙观 山路 (verified 2026-12-24)
                elif sh == {"northeast", "southup"}:
                    self.mv("ne")  # 琼台北麓山路 -> 大阳坡 (verified 2026-12-24)
                elif sh == {"southwestup", "north"}:
                    self.mv("n")  # 八仙观南侧山路 -> 八仙观 (verified 2026-12-24)
                elif "southup" in sh and "north" in sh:
                    self.mv("n")
                elif "southwestup" in sh and "northeastdown" in sh:
                    self.mv("ned")
                elif "northwest" in sh and "southeast" in sh:
                    self.mv("nw")
                else:
                    log(f"unknown 山路 exits: {ex}")
                    return False
                continue
            if r == "七星树":
                self.mv("neu"); continue
            if r == "乌鸦岭":
                self.mv("ned"); continue
            if r == "飞升岩":
                self.mv("seu"); continue
            if r == "南天门":
                self.mv("se"); continue
            if r in ("监狱", "林中小路", "竹楼", "山寨", "小树林", "草屋", "小路", "村口", "华阳岩", "隐仙岩", "蒿口", "土路", "草店", "遇真宫", "进山门", "元和观", "好汉坡", "回龙观", "磨针井"):
                if self._return_from_xiake_area():
                    return True
                if r == "监狱":
                    # Never spin here: a failed jail escape used to be retried 35 times
                    # (and again on every loop restart), re-bribing 狱卒 every few seconds.
                    log("to_shifang: still in 监狱 after escape attempts; stopping route")
                    return False
                continue
            if r == "小校场":
                if self.leave_xiaochang():
                    return True
                continue
            log(f"to_shifang: don't know route from {r}")
            if not self.bot.ensure_online():
                return False
        return self.where() == "十方堂"

    # 小校场 is a 2x2 square of rooms that all share the name 小校场; the exits
    # tell the corner apart.  Verified from session.log walks (2026-12-24):
    #   {e,n,s}      --e--> 十方堂            (west side, entered by `w`)
    #   {e,n,ne}     --ne-> 十方堂, --n--> {e,n,s}
    #   {n,w,nw}     --w--> {e,n,ne}
    XIAOCH_EXIT = {
        frozenset({"east", "north", "south"}): "e",
        frozenset({"east", "north", "northeast"}): "ne",
        frozenset({"north", "west", "northwest"}): "w",
    }
    LONG_DIR = {"north": "n", "south": "s", "east": "e", "west": "w", "northeast": "ne",
                "northwest": "nw", "southeast": "se", "southwest": "sw"}

    def leave_xiaochang(self):
        """Walk from any 小校场 corner back to 十方堂 without wandering.

        Never walks around while a drill is still running ("你正在演习阵法"): that
        used to move us onto a wrong spot and break the 五行阵 (2026-12-24 15:01).
        """
        for _ in range(8):
            room, ex, tail = self.look()
            if room == "十方堂":
                return True
            if room and room != "小校场":
                return False
            words = frozenset(re.findall(r"[a-z]+", ex or ""))
            d = self.XIAOCH_EXIT.get(words)
            if d is None:
                # Unknown corner: head for any exit that is not a dead end, prefer diagonals
                shorts = [self.LONG_DIR[w] for w in words if w in self.LONG_DIR]
                d = next((x for x in ["ne", "e", "w", "nw", "se", "sw", "n", "s"] if x in shorts), None)
                log(f"xiaochang: unknown exits {sorted(words)}; trying {d}")
                if d is None:
                    return False
            out = self.send(d, wait=3.0)
            if "正在演习阵法" in out:
                log("xiaochang: drill still running; waiting for it to end before leaving")
                if not self.wait_drill_end():
                    return False
                continue
            r2, _, _ = parse_room(out)
            if not r2:
                r2 = self.look()[0]
            if r2 == "十方堂":
                self.room = r2
                return True
        log("xiaochang: could not find the way back to 十方堂")
        return self.where() == "十方堂"

    def wait_drill_end(self, maxwait=120):
        """Listen (without moving) until the 五行阵 drill ends or fails."""
        end = time.time() + maxwait
        buf = ""
        last = time.time()
        while time.time() < end:
            chunk = self.bot.pull()
            if chunk:
                buf += chunk
                if wq.ZHENFA_DONE_RE.search(chunk) or wq.ZHENFA_FAIL_RE.search(chunk):
                    if wq.ZHENFA_INJURY_RE.search(chunk):
                        self.bot.zhenfa_injured = True
                    log("xiaochang: drill ended: " + " ".join(clean(chunk).split())[:120])
                    return True
                if clean(chunk).strip():
                    last = time.time()
            elif time.time() - last > 30:
                return True
            time.sleep(0.2)
        return True

    def heal_if_injured(self):
        """After a 阵法 collision (or any injury) recover with `yun heal`."""
        hp = self.bot.hp()
        raw = ""
        try:
            raw = self.send("hp", wait=3.0, until="【状态】")
        except Exception:
            raw = ""
        injured = bool(getattr(self.bot, "zhenfa_injured", False)) or ("受伤" in raw) or \
            (hp.get("气血上限") and hp.get("气血") and hp["气血"] < hp["气血上限"] * 0.9)
        if not injured:
            return False
        for _ in range(3):
            out = self.send("yun heal", wait=6.0, quiet=1.5)
            log("heal: " + " ".join(clean(out).split())[:120])
            if "完全恢复" in out or "伤势已" in out:
                break
            if "没有" in out and "疗伤" in out:
                break
            time.sleep(3)
        self.bot.zhenfa_injured = False
        return True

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
            elif room == "龙泉观":
                d = "e"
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
    def handle_fullme_block(self):
        """冲虚 refuses quests until fullme. Try the Gemini auto-solver.

        Returns True if fullme succeeded (caller should ask again). After a failure,
        wait before trying again so a cooldown or missing key is not hammered.
        """
        now = time.time()
        if now < getattr(self, "_fullme_next_try", 0):
            return False
        log("trying automatic fullme (Gemini)")
        try:
            ok = fullme.solve_fullme(self.bot)
        except Exception as e:
            ok = False
            log(f"automatic fullme error: {type(e).__name__}")
        status = getattr(fullme.solve_fullme, "last_status", None)
        if ok:
            log("automatic fullme succeeded")
            self.fullme_block = False
            self._fullme_next_try = 0
            return True
        wait = 15 * 60 if status == "cooldown" else 5 * 60
        self._fullme_next_try = time.time() + wait
        log(f"automatic fullme failed (status={status}); retry allowed in {wait // 60} min")
        return False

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
                # Drop trailing output triggered by another player talking to 冲虚道长
                m_other = re.search(r"\n[^\n]*?(?<!你)向冲虚道长打听", out)
                if m_other:
                    out = out[:m_other.start()]
            else:
                # Without our own ask marker, drop any other player's conversation with 冲虚道长
                m_other = re.search(r"(?:^|\n)[^\n]*?(?<!你)向冲虚道长打听", out)
                if m_other:
                    out = out[:m_other.start()]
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
        status = getattr(self.bot, "zhenfa_status", None)
        injured = bool(getattr(self.bot, "zhenfa_injured", False))
        if status == "FAIL" or injured:
            log(f"zhenfa: drill failed (status={status}, injured={injured}); healing if needed, then clearing quest")
            self.heal_if_injured()
            if self.where() != "十方堂":
                self.to_shifang()
            # If the quest is already gone 冲虚 just answers 「你没有领任何新手任务。」
            out = self.cancel("zhenfa failed" + (" (collision/injury)" if injured else ""))
            if "没有领任何" in (out or ""):
                self.stats["cancel"] -= 1
                log("zhenfa: quest already gone; continuing with next quest")
            return False
        self.heal_if_injured()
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

    # One step from each inner-temple side room toward 十方堂. These rooms are
    # chanting places, but to_shifang() used to answer "don't know route" for
    # them, which would strand the character after chanting there.
    TEMPLE_RETURN = {
        "膳房": "w", "香积厨": "w",
        "小道": "e", "静修阁": "e", "静修阁二楼": "down",
        "西侧门": "e", "林前": "e",
        "西廊": "e", "北侧门": "e",
        "武器室": "s", "茶室": "n",
    }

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
        "龙虎殿": [("sd", "龙虎殿")],
        "小道": [("n", "紫霄殿"), ("n", "后堂"), ("w", "小道")],
        "西侧门": [("n", "紫霄殿"), ("n", "后堂"), ("n", "前院"), ("w", "西侧门")],
        "后门": [("n", "紫霄殿"), ("n", "后堂"), ("n", "前院"), ("n", "后院"), ("n", "后门")],
        # 左配殿 west is the guest room with the vegetarian meal.
        "客房": [("n", "紫霄殿"), ("w", "左配殿"), ("w", "客房")],
        "香积厨": [("n", "紫霄殿"), ("n", "后堂"), ("e", "膳房"), ("e", "香积厨")],
        "静修阁": [("n", "紫霄殿"), ("n", "后堂"), ("w", "小道"), ("w", "静修阁")],
        "静修阁二楼": [("n", "紫霄殿"), ("n", "后堂"), ("w", "小道"), ("w", "静修阁"), ("up", "静修阁二楼")],
        "林前": [("n", "紫霄殿"), ("n", "后堂"), ("n", "前院"), ("w", "西侧门"), ("w", "林前")],
        # 北侧门 itself is reachable; going west past it is blocked by 小道童.
        "北侧门": [("n", "紫霄殿"), ("n", "后堂"), ("n", "前院"), ("n", "后院"), ("w", "西廊"), ("w", "北侧门")],
        # Outside the north gate, reached via 后门 -> 南天门 -> 山路 (no 下山 permit
        # needed). Verified 2026-12-23 13:58-14:05 from 十方堂 and from 藏经阁
        # (复真观二层): only 游人/乌鸦/知客道人/players, no hostile NPCs, no climb check.
        # 飞升岩: 1 step northwestdown from 南天门 (seu back). Walked live 2026-12-23 12:29:55:
        # no NPCs, two 山路 rooms away from 华阳岩 (土匪 area), no 下山 permit needed.
        "飞升岩": [("n", "紫霄殿"), ("n", "后堂"), ("n", "前院"), ("n", "后院"), ("n", "后门"), ("nw", "南天门"), ("nwd", "飞升岩")],
        "展旗峰": [("n", "紫霄殿"), ("n", "后堂"), ("n", "前院"), ("n", "后院"), ("n", "后门"), ("nw", "南天门"), ("sed", "山路"), ("se", "山路"), ("wu", "展旗峰")],
        "一天门": [("n", "紫霄殿"), ("n", "后堂"), ("n", "前院"), ("n", "后院"), ("n", "后门"), ("nw", "南天门"), ("sed", "山路"), ("se", "山路"),
                   ("swu", "乌鸦岭"), ("swd", "七星树"), ("s", "山路"), ("su", "朝天宫"), ("w", "一天门")],
        "天柱峰下": [("n", "紫霄殿"), ("n", "后堂"), ("n", "前院"), ("n", "后院"), ("n", "后门"), ("nw", "南天门"), ("sed", "山路"), ("se", "山路"),
                     ("swu", "乌鸦岭"), ("swd", "七星树"), ("s", "山路"), ("su", "朝天宫"), ("w", "一天门"),
                     ("s", "会仙桥"), ("su", "天柱峰下")],
        # 琼台: 太子坡 -> 磨针井 -> 回龙观 -> 谷口 -> 八仙观 -> 山路 -> 大阳坡 ->
        # 山路 -> 琼台.  Walked live 2026-12-24 14:02:34-14:04:21 from 十方堂 and
        # back 14:04:32-14:05:33 (room names + exits).  Only 李道士 (八仙观),
        # 武玄 (山路 south of 八仙观) and a player at 琼台; no hostile NPCs, no
        # cliff climb.  Needs the 下山 permit.
        "琼台": [("sd", "龙虎殿"), ("ed", "石阶"), ("n", "上十八盘"), ("sed", "上十八盘"),
                 ("n", "上十八盘"), ("sed", "上十八盘"), ("e", "剑河桥"), ("nw", "石阶"),
                 ("nd", "石阶"), ("e", "石阶"), ("se", "太子坡"), ("ned", "磨针井"),
                 ("ne", "石阶"), ("ned", "回龙观"), ("seu", "山路"), ("seu", "谷口"),
                 ("s", "八仙观"), ("s", "山路"), ("swu", "大阳坡"), ("sw", "山路"),
                 ("su", "琼台")],
        # 大阳坡: same route as 琼台 up to 大阳坡 (walked live 2026-12-24 14:04).
        "大阳坡": [("sd", "龙虎殿"), ("ed", "石阶"), ("n", "上十八盘"), ("sed", "上十八盘"),
                   ("n", "上十八盘"), ("sed", "上十八盘"), ("e", "剑河桥"), ("nw", "石阶"),
                   ("nd", "石阶"), ("e", "石阶"), ("se", "太子坡"), ("ned", "磨针井"),
                   ("ne", "石阶"), ("ned", "回龙观"), ("seu", "山路"), ("seu", "谷口"),
                   ("s", "八仙观"), ("s", "山路"), ("swu", "大阳坡")],
        # 桃园木门: south of 紫霄宫, down 十八盘 to 剑河桥, via 太子坡/磨针井/回龙观 to
        # 谷口, then 石阶 -> 崎岖山路 -> 桃园小路.  Walked live 2026-12-24 04:17-04:20 and
        # back 04:20-04:22 (room names + exits).  Needs the 下山 permit (sd from 十方堂).
        # One 小喽罗 stood on a 崎岖山路 and did not attack while passing.
        "桃园木门": [("sd", "龙虎殿"), ("ed", "石阶"), ("n", "上十八盘"), ("sed", "上十八盘"),
                     ("n", "上十八盘"), ("sed", "上十八盘"), ("e", "剑河桥"), ("nw", "石阶"),
                     ("nd", "石阶"), ("e", "石阶"), ("se", "太子坡"), ("ned", "磨针井"),
                     ("ne", "石阶"), ("ned", "回龙观"), ("seu", "山路"), ("seu", "谷口"),
                     ("ed", "石阶"), ("se", "石阶"), ("ne", "石阶"), ("ed", "崎岖山路"),
                     ("sd", "崎岖山路"), ("ed", "崎岖山路"), ("sd", "崎岖山路"), ("ed", "桃园小路"),
                     ("se", "桃园小路"), ("e", "桃园小路"), ("s", "桃园木门")],
        # 桃园篱笆: same route as 桃园木门 up to the 桃园小路 junction, then north
        # one step instead of south (observed on 2026-12-24 04:20 live walk and
        # localmaps: 桃园篱笆 only connects south to 桃园小路).  Needs 下山 permit.
        "桃园篱笆": [("sd", "龙虎殿"), ("ed", "石阶"), ("n", "上十八盘"), ("sed", "上十八盘"),
                     ("n", "上十八盘"), ("sed", "上十八盘"), ("e", "剑河桥"), ("nw", "石阶"),
                     ("nd", "石阶"), ("e", "石阶"), ("se", "太子坡"), ("ned", "磨针井"),
                     ("ne", "石阶"), ("ned", "回龙观"), ("seu", "山路"), ("seu", "谷口"),
                     ("ed", "石阶"), ("se", "石阶"), ("ne", "石阶"), ("ed", "崎岖山路"),
                     ("sd", "崎岖山路"), ("ed", "崎岖山路"), ("sd", "崎岖山路"), ("ed", "桃园小路"),
                     ("se", "桃园小路"), ("e", "桃园小路"), ("n", "桃园篱笆")],
        # 复真观 (ground floor, 制香道长): same 十八盘 descent as the library trip,
        # then 剑河桥 -> 石阶 -> 太子坡 -> 狮子峰 -> 石阶 -> 九曲黄河墙 -> 复真观.
        # Walked live 2026-12-24 04:46:45-04:47:11 on the way to return a book and
        # back from 04:47:20 (room names + exits); no hostile NPC on the way.
        # The ground floor showed only 制香道长 (plus an occasional player corpse)
        # in every look recorded in session.log.  Needs the 下山 permit.
        "复真观": [("sd", "龙虎殿"), ("ed", "石阶"), ("n", "上十八盘"), ("sed", "上十八盘"),
                   ("n", "上十八盘"), ("sed", "上十八盘"), ("e", "剑河桥"), ("nw", "石阶"),
                   ("nd", "石阶"), ("e", "石阶"), ("se", "太子坡"), ("su", "狮子峰"),
                   ("sw", "石阶"), ("su", "九曲黄河墙"), ("ne", "复真观")],
    }
    # Chanting places reached by leaving 十方堂 southdown, which needs the 下山 permit.
    XIASHAN_CHANT_PLACES = {"龙虎殿", "桃园木门", "桃园篱笆", "复真观", "琼台", "大阳坡"}
    # Chanting places this character cannot reach or that are not safe; the
    # quest is still cancelled, but the log says why instead of "unmapped".
    UNREACHABLE_CHANT_PLACES = {
        # Bamboo area west of 北侧门.  The only way in is 北侧门 -> west -> 竹林小路
        # (localmaps 2026-12-24 04:13 and the room sources show no other entrance;
        # 竹林小院 links west to 竹林小路, north to 小屋, east to 小园).
        # Going west from 北侧门 is refused with 「小道童拦住你说道：师祖正在静修，
        # 没什么事就不要去打扰。」 (2026-12-23 12:24:19 and 19:06:05, again
        # 2026-12-24 15:59 during a between-quest probe; 小道童 and 张翠山 both
        # stood there each time).  Per d/wudang/beicemen.c the guard lets a
        # player west only if they are a 张三丰 disciple, or are 武当派 with
        # 道德 (shen) >= 100000 and 门忠 (score) >= 1000, or if 张翠山 is absent.
        # 沈青岚: 师承 谷虚道长, 道德 2500, 门忠 105 (2026-12-24 15:59).
        "竹林小院": "behind 北侧门 (via 竹林小路, only entrance); west blocked: 小道童「师祖正在静修，没什么事就不要去打扰。」 (2026-12-23 12:24, 19:06; 2026-12-24 15:59); pass needs 张三丰 disciple, or 道德>=100000 and 门忠>=1000 (ours: 谷虚 disciple, 道德 2500, 门忠 105)",
        "小园": "east of 竹林小院; only entrance is 北侧门 west, same block: 小道童「师祖正在静修」(2026-12-24 15:59); needs 张三丰 disciple, or 道德>=100000 and 门忠>=1000",
        "小屋": "north of 竹林小院; only entrance is 北侧门 west, same block: 小道童「师祖正在静修」(2026-12-24 15:59); needs 张三丰 disciple, or 道德>=100000 and 门忠>=1000",
        "后殿": "northwest of 五老峰 past 南天门/飞升岩; 土匪 attack on sight (华阳岩)",
        "两仪殿": "next to 后殿, same 土匪 area",
        "隐仙岩": "northwest past 华阳岩/山寨 in the hostile 土匪 area",
        "二天门": "summit route above 天柱峰下 toward 金顶; cliff climbs need high dodge",
        "三天门": "summit route past 二天门/巨岩 toward 金顶; cliff climbs need high dodge",
        "太和宫": "summit route past 二天门/三天门 toward 金顶; cliff climbs need high dodge",
        "金殿": "summit hall atop 金顶 past 二天门/三天门/太和宫; cliff climbs need high dodge",
        "华阳岩": "northwest past 南天门/飞升岩 in the 土匪 area; 土匪 attacked on sight 2026-12-23 12:30",
    }
    BOOK_RE = re.compile(r"([^\s│()]+?)\((Zhuang zi|Jing|Dao de jing|Daojing|Yinfu jing|Qingjing jing|Huangting jing)\)", re.I)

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
        # The inventory box can arrive several seconds late on slow links; a
        # partial read used to look like "no books carried". Wait for the box footer.
        out = self.send("i", wait=4.0, quiet=0.8, until="北大侠客行")
        def complete(o):
            return "携带" in o and "北大侠客行" in o.split("携带", 1)[1]
        for _ in range(3):
            if complete(out):
                break
            out += self.bot.wait_output(3.0, until="北大侠客行")
        tries = 0
        while not complete(out) and tries < 2:
            # reply never arrived (or arrived only after the next command): ask again
            tries += 1
            out = self.send("i", wait=5.0, quiet=1.0, until="北大侠客行")
            if not complete(out):
                out += self.bot.wait_output(3.0, until="北大侠客行")
        if not complete(out):
            log("inventory: incomplete reply to 'i'")
        return clean(out)

    def held_books(self):
        """Return [(book name, id)] of scripture books currently carried."""
        # Book titles in 'i' can carry a colour prefix (e.g. '\x1b[2;37;0m庄子·内篇「上卷」').
        # Left in place it made 'name == book' fail, so a successfully borrowed
        # book looked missing and was returned again (12:19 西廊 cancel).
        inv = ANSI_RE.sub("", self.inventory())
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

    def drop_loose_books(self):
        """Drop every carried scripture (call only when none of them is borrowed).

        Loose copies picked up from the library floors shadow later borrowed
        books: 'page' and 'give zhuang zi' act on the most recently acquired
        book with that id.
        """
        dropped = []
        for _ in range(8):
            books = self.held_books()
            if not books:
                break
            info = self.read_page(1)
            name = info.get("book") if info else books[0][0]
            if not self.drop_active_book(books[0][1]):
                break
            dropped.append(name)
        if dropped:
            log(f"dropped loose books: {dropped}")
        return dropped

    def return_books(self):
        """Return the borrowed scripture to 知客道长 and drop leftover loose copies.

        Verified in game:
          'give zhuang zi to zhike' -> '你归还了借走的道教典籍「…」。'  (borrowed book returned)
          '知客道长说道：「你没有从我这里外借过图书！」'            (nothing borrowed; book is loose)
          '…和你给我的…似乎不符！'                                   (another book is borrowed)
        'give <id>' hands over the most recently acquired book with that id,
        so a loose copy can hide the borrowed one. When the handed book is
        refused, drop it (it is loose) and try again, which exposes the next
        book. Loose copies are dropped at the end so the next 诵经 starts clean.
        """
        books = self.held_books()
        if not books:
            return True
        if not self.ensure_library():
            log(f"return_books: cannot reach 复真观二层 (at {self.room}); holding {books}")
            return False
        for attempt in range(8):
            books = self.held_books()
            if not books:
                return True
            bid = books[0][1]
            out = self.send(f"give {bid} to zhike", wait=3.0, quiet=0.8)
            c = " ".join(clean(out).split())
            log(f"return attempt {attempt + 1} ({books}): {c[:120]}")
            if "归还了" in c:
                continue
            if "没有从我这里外借过" in c:
                # nothing outstanding: everything carried is a loose copy
                self.drop_loose_books()
                return True
            if "不符" in c or "不想要" in c:
                # the handed book is loose and hides the borrowed one
                if not self.drop_active_book(bid):
                    break
                continue
            time.sleep(1.0)
        left = self.held_books()
        if left:
            log(f"return_books: still holding {left}")
        return not left

    # ---------- lost borrowed book: replacement copy from 襄阳当铺 ----------
    # Verified 2026-12-22: the lost book was 庄子·内篇「下卷」 (lost on death).
    # 襄阳当铺 sells all six 庄子 volumes (im_218 = 庄子·内篇「下卷」, 5 两白银).
    # Giving the bought copy to 知客道长 -> "你归还了借走的道教典籍「…」".
    PAWN_BOOK_IDS = {
        "庄子·内篇「上卷」": "im_98",
        "庄子·内篇「下卷」": "im_218",
        "庄子·外篇「上卷」": "im_414",
        "庄子·外篇「下卷」": "im_219",
        "庄子·杂篇「上卷」": "im_111",
        "庄子·杂篇「下卷」": "im_67",
    }
    LOST_TITLE_RE = re.compile(r"借走道教典籍：(\S+?)和你给我的")

    def lost_book_title(self):
        """Learn which borrowed book is outstanding.

        知客道长 only names it when handed a *different* scripture:
        「你从我这里借走道教典籍：庄子·内篇「下卷」和你给我的…似乎不符！」
        Returns the title, '' if nothing is outstanding, or None if unknown.
        """
        if not self.ensure_library():
            return None
        books = self.held_books()
        if not books:
            # borrow any volume, hand it back, then probe with a different one
            for t in self.PAWN_BOOK_IDS:
                out = self.send(f"jie {t}", wait=3.0, quiet=0.8)
                if "递给你" in out:
                    self.send("give zhuang zi to zhike", wait=3.0, quiet=0.8)
                    return ""
                if "先还上图书" in out:
                    break
            if not self.find_loose_book("庄子·"):
                return None
            books = self.held_books()
        for name, bid in books:
            out = self.send(f"give {bid} to zhike", wait=3.0, quiet=0.8)
            c = clean(out)
            m = self.LOST_TITLE_RE.search(c)
            if m:
                log(f"lost book title: {m.group(1)}")
                return m.group(1)
            if "归还了" in c:
                return ""
        return None

    def _silver(self):
        inv = self.inventory()
        m = re.search(r"白银×(\d+)", inv)
        v = int(m.group(1)) if m else 0
        m = re.search(r"黄金×(\d+)", inv)
        if m:
            v += 100 * int(m.group(1))
        return v

    def _walk_checked(self, steps):
        for d, expect in steps:
            if not self.mv(d, expect):
                log(f"replace route: '{d}' did not reach {expect} (at {self.where()})")
                return False
        return True

    def replace_lost_book(self):
        """Buy a replacement for the lost borrowed book at 襄阳当铺 and return it.

        Needs >= 5 两白银, or a sellable 铁甲 (sold for 16 两). Returns True when
        知客道长 accepts the replacement (borrowing unlocked again).
        """
        title = self.lost_book_title()
        if title == "":
            return True
        if not title or title not in self.PAWN_BOOK_IDS:
            log(f"replace: lost title unknown ({title!r})")
            return False
        inv = self.inventory()
        if self._silver() < 5 and "铁甲(" not in inv:
            if self.ensure_library():
                self.mv("up"); self.mv("up")
                self.send("get armor from skeleton", wait=3.0)
                self.mv("down"); self.mv("down")
            inv = self.inventory()
            if self._silver() < 5 and "铁甲(" not in inv:
                log("replace: no money and no 铁甲 to sell")
                return False
        out = self.send("travel 襄阳", wait=6.0, quiet=1.0)
        time.sleep(10.0)
        if self.where() != "客店":
            log(f"replace: travel 襄阳 ended at {self.where()}")
            return False
        if not self._walk_checked([("w", "南街"), ("n", "城中心"), ("w", "西街"),
                                   ("w", "西街"), ("n", "襄阳当铺")]):
            return False
        if self._silver() < 5:
            out = self.send("sell armor", wait=3.0, quiet=0.8)
            log(f"replace: sell armor: {' '.join(clean(out).split())[:80]}")
        # Prefer the live shop listing id; fall back to the known id.
        bid = self.PAWN_BOOK_IDS[title]
        listing = clean(self.send("list zhuang zi", wait=4.0, quiet=0.8))
        m = re.search(r"(im_\d+)\s*│" + re.escape(title), listing)
        if m:
            bid = m.group(1)
        out = self.send(f"buy {bid}", wait=3.0, quiet=0.8)
        log(f"replace: buy {title} ({bid}): {' '.join(clean(out).split())[:80]}")
        if not any(n == title for n, _ in self.held_books()):
            log("replace: purchase failed")
            return False
        if not self._walk_checked([("s", "西街"), ("w", "西街"), ("w", "襄阳西门"),
                                   ("w", "乡间土路"), ("w", "乡间土路"), ("w", "乡间土路"),
                                   ("w", "乡间土路"), ("nwu", "茅草坡"), ("n", "庙滩镇"),
                                   ("nwu", "老君山"), ("nwd", "谷城县"), ("e", "渡口"),
                                   ("nw", "青石大道"), ("nw", "青石大道"), ("nw", "青石大道"),
                                   ("w", None), ("sw", "遇真宫")]):
            return False
        if not self._walk_checked([("w", "石阶"), ("swu", "进山门"), ("sw", "元和观"),
                                   ("sw", "石阶"), ("su", "好汉坡"), ("se", "回龙观"),
                                   ("swu", "石阶"), ("sw", "磨针井"), ("swu", "太子坡"),
                                   ("nw", "石阶"), ("w", "石阶"), ("su", "石阶"),
                                   ("su", None), ("se", "剑河桥")]):
            return False
        self.mv("w")
        for _ in range(40):
            r, ex, tail = self.look()
            if r == "石阶" and "westup" in ex:
                break
            es = set(re.findall(r"[a-z]+", ex))
            if r == "岩洞":
                d = "out"
            elif r == "剑河桥":
                d = "w"
            elif r == "上十八盘":
                if "east" in es and "northwestup" in es:
                    d = "nwu"
                elif "southeastdown" in es and "south" in es and "enter" not in es:
                    d = "s"
                elif "enter" in es:
                    d = "s"
                elif "north" in es and "northwestup" in es:
                    d = "nwu"
                else:
                    log(f"replace: unknown 上十八盘 exits {es}"); return False
            else:
                log(f"replace: unexpected room {r} in 上十八盘")
                return False
            self.mv(d)
        if not self._walk_checked([("wu", "龙虎殿"), ("nu", "十方堂")]):
            return False
        if not self.go_library():
            return False
        for attempt in range(4):
            out = self.send("give zhuang zi to zhike", wait=3.0, quiet=0.8)
            c = " ".join(clean(out).split())
            log(f"replace: give: {c[:120]}")
            if "归还了借走" in c:
                return True
            if "不符" not in c:
                break
        return False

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
        """Run 'page N' and parse the page (see parse_page)."""
        for attempt in range(4):
            out = self.send(f"page {n}", wait=3.5, quiet=0.8, until=r"诵经\(chanting\)")
            if "诵经(chanting)" not in out:
                out += self.bot.wait_output(3.0, until=r"诵经\(chanting\)")
            c = clean(out)
            if "正忙" in c and "诵经(chanting)" not in c:
                time.sleep(2.0)
                continue
            info = parse_page(c, n)
            if info is None:
                if attempt < 3:
                    time.sleep(1.5)
                    continue
                return None
            return info
        return None

    def active_book(self):
        """Title of the book that 'page' / 'l zhuang zi' / 'give zhuang zi' act on."""
        info = self.read_page(1)
        return info.get("book") if info else None

    def drop_active_book(self, bid="zhuang zi"):
        out = self.send(f"drop {bid}", wait=2.5, quiet=0.6)
        c = " ".join(clean(out).split())
        log(f"drop active book: {c[:80]}")
        return "丢下" in c

    def activate_book(self, book):
        """Make 'page' open <book>.

        Verified 2026-12-22: when several books share the id 'zhuang zi',
        'page N' opens the most recently acquired one, and 'drop zhuang zi'
        drops that same one. Inventory order is unrelated. So while the
        opened book is not <book>, drop the opened one (only if <book> is
        still carried). Returns True when page 1 shows <book>.
        """
        for _ in range(5):
            info = self.read_page(1)
            if not info:
                return False
            if info.get("book") == book:
                return True
            held = self.held_books()
            if not any(n == book for n, _ in held):
                log(f"activate_book: {book} not carried (opened {info.get('book')}, held {held})")
                return False
            log(f"activate_book: page opens {info.get('book')} instead of {book}; dropping it")
            if not self.drop_active_book():
                return False
        return self.active_book() == book

    def book_chapters(self):
        out = self.send("l zhuang zi", wait=3.0, quiet=0.8)
        m = re.search(r"包含[^的]*的([^。]+)。", clean(out))
        if not m:
            return []
        return [canon_chapter(x) for x in re.split(r"[、，,]", m.group(1)) if x.strip()]

    def find_section(self, chapter, section, book=None):
        """Locate the page whose header is '<chapter>(<section>)'.

        Fast path: inside the target chapter the page offset equals the
        section offset, so one probe usually hits. Otherwise binary search
        on (chapter order, section); once a probe lands in the target
        chapter, jump by the section difference. Typically 2-4 probes.
        """
        t0 = time.time()
        if book and not self.activate_book(book):
            log(f"songjing: cannot open {book}")
            return None
        first = self.read_page(1)
        if not first or not first.get("total"):
            log("songjing: cannot read page 1 of the book")
            return None
        if book and first.get("book") and first["book"] != book:
            log(f"songjing: opened {first['book']} instead of {book}")
            return None
        chapters = [canon_chapter(c) for c in self.book_chapters()]
        short = canon_chapter(chapter)
        if chapters and short not in chapters:
            log(f"songjing: {short} not in this book ({first.get('book')}: {chapters})")
            return None
        total = first["total"]
        cache = {1: first}
        probes = [1]

        def get(p):
            if p not in cache:
                cache[p] = self.read_page(p)
                probes.append(p)
            return cache[p]

        def hit(info):
            return bool(info) and canon_chapter(info["chapter"]) == short and info["section"] == section

        def done(info):
            log(f"songjing: found {short}({section}) at page {info['page']} after {len(probes)} reads {probes} in {time.time()-t0:.1f}s")
            return info

        if hit(first):
            return done(first)

        def key(info):
            ch = canon_chapter(info["chapter"])
            if chapters and ch in chapters:
                return (chapters.index(ch), info["section"])
            if ch == short:
                return (0, info["section"])
            return None

        tkey = (chapters.index(short), section) if chapters and short in chapters else (0, section)
        lo, hi = 1, total
        cur = first
        for _ in range(14):
            if hit(cur):
                return done(cur)
            k = key(cur)
            if k is None:
                break
            if k < tkey:
                lo = max(lo, cur["page"] + 1)
            else:
                hi = min(hi, cur["page"] - 1)
            if lo > hi:
                break
            est = estimate_page(cur, chapters, short, section)
            nxt = est if est is not None and lo <= est <= hi and est != cur["page"] else (lo + hi) // 2
            if nxt in cache and not (lo <= nxt <= hi):
                break
            cur = get(nxt)
            if not cur:
                log(f"songjing: page {nxt} unreadable")
                return None
        # bounded fallback: scan only the remaining window, never the whole book blindly
        if hi - lo <= 12:
            for p in range(lo, hi + 1):
                info = get(p)
                if hit(info):
                    return done(info)
        log(f"songjing: section {chapter}({section}) not found in book (reads {probes}, window {lo}-{hi})")
        return None

    def go_chant_place(self, place):
        steps = self.SAFE_CHANT_PLACES.get(place)
        if steps is None:
            return False
        if place == "复真观":
            cur = self.where()
            if cur == "复真观":
                return True
            if cur in ("复真观二层", "复真观三层", "复真观四层"):
                for _ in range(4):
                    if not self.mv("down"):
                        break
                    if self.where() == "复真观":
                        return True
                return False
        if place in self.XIASHAN_CHANT_PLACES:
            if not self.permit_xiashan():
                return False
        elif not self.to_shifang():
            return False
        if self.where() != "十方堂":
            return False
        for d, exp in steps:
            if not self.mv(d, exp):
                return False
        r = self.where()
        return r == place or (place == "客房" and r in ("食物客房", "睡觉客房"))

    def daode_first_part(self, info):
        """If the lookup landed on a later page of a split 道德经 chapter, step back to part 1."""
        while info.get("part", 1) > 1 and info["page"] > 1:
            prev = self.read_page(info["page"] - 1)
            if not prev or prev.get("chapter") != "道德经" or prev["section"] != info["section"]:
                break
            info = prev
        return info

    def chant_daode_rest(self, info, book):
        """Chant later pages of a 道德经 chapter that spans several pages.

        Headers like '第二十章(1)', '第二十章(2)' mark the parts. Stops early if
        the quest already reports completion.
        """
        p = info["page"]
        part = info.get("part", 1)
        while p and p < (info.get("total") or 0):
            tail = clean(self.bot.pull() or "")
            if re.search(r"诵唱完|布置的功课|可以回去向他要奖赏|对道家养生术的理解", tail):
                return
            nxt = self.read_page(p + 1)
            if not nxt or nxt.get("chapter") != "道德经" or nxt["section"] != info["section"] \
                    or nxt.get("part", 1) != part + 1:
                return
            log(f"songjing: 道德经 chapter {info['section']} continues on page {nxt['page']} (part {nxt.get('part')})")
            self.chant(nxt["page"], nxt["text"])
            p, part = nxt["page"], nxt.get("part", 1)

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
            if re.search(r"诵唱完|布置的功课|可以回去向他要奖赏|对道家养生术的理解|诵经完毕|诵经完成|诵完|完成了诵经|诵读完毕|你站了起来|恍然|有所领悟|心领神会", c):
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
        # 道德经 first: a split chapter is asked as '第三十八章(2)' (seen
        # 2026-12-24 13:57), which would otherwise match the 庄子 form.
        dm = DAODE_QUEST_RE.search(text)
        m = None if dm else re.search(r"诵唱(\S+?)的(\S+?)\((\d+)\)", text)
        loc = re.search(r"要在(\S+?)熟读典籍", text)
        if not m and not dm:
            self.to_shifang()
            self.cancel("songjing parse failed")
            return False
        if dm:
            # 道德经 quests name the chapter in Chinese numerals and no section.
            book, chapter, section = dm.group(1), "道德经", self.cn_num(dm.group(2))
        else:
            book, chapter, section = m.group(1), m.group(2), int(m.group(3))
        place = loc.group(1) if loc else "?"
        st = self.bot.hpbrief()
        exp = st.get("exp", 0) or 0
        log(f"songjing: book={book} chapter={chapter}({section}) place={place} exp={exp}")

        if place not in self.SAFE_CHANT_PLACES:
            why = self.UNREACHABLE_CHANT_PLACES.get(place)
            if why:
                log(f"songjing: place {place} unreachable/unsafe: {why}; skipping quest before borrowing")
                return self.songjing_abort(f"songjing: unreachable place {place}")
            log(f"songjing: place {place} is not a verified safe temple room; skipping quest before borrowing")
            return self.songjing_abort(f"songjing: unsafe/unmapped place {place}")

        held = self.held_books()
        if held and not self.ensure_library():
            return self.songjing_abort("songjing: library route failed")
        if held:
            # Return an outstanding borrowed book and drop loose copies, so no
            # other book with the same id can shadow the one we borrow next.
            log(f"songjing: clearing carried books {held} before borrowing")
            self.return_books()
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
                # An earlier borrowed book was lost. 知客道长 only registers the
                # loss with enough sect contribution (门忠; ours stayed 0 because
                # 冲虚 newbie quests did not raise it). Two ways around it:
                # use a loose copy of the requested book from floors 2-4, or buy
                # a replacement of the lost title at 襄阳当铺 and hand it in.
                reg = self.register_lost_book()
                if reg == "ok":
                    out = self.send(f"jie {book}", wait=3.0, quiet=0.8)
                    log(f"jie after registration: {' '.join(clean(out).split())[:120]}")
                if "先还上图书" in out and self.find_loose_book(book):
                    log(f"songjing: using loose copy of {book} instead of borrowing")
                    out = ""
                elif "先还上图书" in out and self.replace_lost_book():
                    out = self.send(f"jie {book}", wait=3.0, quiet=0.8)
                    log(f"jie after replacement: {' '.join(clean(out).split())[:120]}")
                    if "先还上图书" in out and self.find_loose_book(book):
                        out = ""
                if "先还上图书" in out:
                    return self.songjing_abort(f"songjing: lost book not registered ({reg})")
            if "2000" in out:
                return self.songjing_abort("songjing: borrow service locked")
            borrowed = any(name == book for name, _ in self.held_books())
            if not borrowed:
                return self.songjing_abort("songjing: borrow failed")


        info = self.find_section(chapter, section, book)
        if not info or not info.get("text"):
            return self.songjing_abort("songjing: target page not found")
        log(f"songjing: target {info['chapter']}({info['section']}) = book page {info['page']}, {len(info['text'])} chars")

        if not self.go_chant_place(place):
            return self.songjing_abort(f"songjing: route to {place} failed (at {self.room})")
        # Avoid chanting (busy, cannot flee) if a hostile NPC is present.
        r, ex, tail = self.look()
        if has_hostile_npc(tail):
            return self.songjing_abort(f"songjing: hostile NPC at {place}")
        if dm:
            info = self.daode_first_part(info)
        self.chant(info["page"], info["text"])
        if dm:
            self.chant_daode_rest(info, book)

        # Loose/kept copies that are not the outstanding borrowed book are
        # refused by 知客道长 ("似乎不符"); keep them for later 诵经 quests.
        self.return_books()
        self.to_shifang()
        o = self.turnin()
        if "奖励" in o or "非常出色地完成了诵经" in o:
            self.stats["songjing"] += 1
            return True
        log("songjing: turn-in not accepted; cancelling")
        self.cancel("songjing not completed")
        return False


    # ---------- 侠客 (fighter) ----------
    # Verified on live PKUXKX (2026-12-24):
    #   十方堂 -> 龙虎殿 -> 上十八盘 -> 剑河桥 -> 太子坡 -> 遇真宫 -> 草店 -> 土路
    #   -> 蒿口 -> 隐仙岩 -> 山路(山寨口) <-> 华阳岩 -> 山路(村口) -> 村口 -> 小路 -> 草屋(崔老汉)
    #   山路(山寨口) --e--> 山寨 --s--> 竹楼 (土匪头)
    TAIZIPO_TO_YUZHENGONG = [
        ("ned", "磨针井"), ("ne", "石阶"), ("ned", "回龙观"),
        ("nw", "好汉坡"), ("nd", "石阶"), ("ne", "元和观"),
        ("ne", "进山门"), ("ned", "石阶"), ("e", "遇真宫"),
    ]
    YUZHENGONG_TO_JIANHEQIAO = [
        ("w", "石阶"), ("swu", "进山门"), ("sw", "元和观"),
        ("sw", "石阶"), ("su", "好汉坡"), ("se", "回龙观"),
        ("swu", "石阶"), ("sw", "磨针井"), ("swu", "太子坡"),
        ("nw", "石阶"), ("w", "石阶"), ("su", "石阶"),
        ("se", "剑河桥"),
    ]
    YUZHENGONG_TO_SHANLU = [
        ("ne", "草店"), ("w", "土路"), ("w", "蒿口"),
        ("swu", "隐仙岩"), ("seu", "山路"),
    ]
    SHANLU_TO_YUZHENGONG = [
        ("nwd", "隐仙岩"), ("ned", "蒿口"), ("e", "土路"),
        ("e", "草店"), ("sw", "遇真宫"),
    ]
    SHANLU_TO_CAOWU = [
        ("su", "华阳岩"), ("sw", "山路", "northeast"), ("e", "村口"),
        ("e", "小路"), ("e", "草屋"),
    ]
    CAOWU_TO_SHANLU = [
        ("w", "小路"), ("w", "村口"), ("w", "山路", "northeast"),
        ("ne", "华阳岩"), ("nd", "山路", "northwestdown"),
    ]
    XIAKE_MIN_MAX_NEILI = 150
    XIAKE_MIN_MAX_QI = 200
    XIAKE_WIMPY = 65
    XIAKE_RETREAT_QI_PCT = 0.65
    XIAKE_RETREAT_EFF_PCT = 0.70
    XIAKE_FIGHT_RETRIES = 3
    COMBAT_BLOCK_RE = re.compile(r"逃跑失败|拦住你|把路一挡|正在战斗|战斗中|忙着呢")

    def _char_identity(self):
        """Return (chinese_name, lowercase_id) parsed from 'score', cached."""
        if self._identity:
            return self._identity
        out = clean(self.send("score", wait=4.0, quiet=0.8))
        # Restrict to box lines inside 人物详情 so ambient 【谣言】/【北侠QQ群】
        # lines like "听说乌衣长老(wyzl)..." never poison the cached identity.
        body = out.split("人物详情", 1)[1] if "人物详情" in out else out
        for line in body.splitlines():
            s = line.lstrip()
            if not s.startswith("│"):
                continue
            m = re.search(r"([^\s│└┌├()]+)\(([A-Za-z][A-Za-z0-9_]*)\)", s)
            if m:
                self._identity = (m.group(1), m.group(2).lower())
                return self._identity
        return ("", "")

    @staticmethod
    def _parse_my_tufeitou(look_tail, name, uid):
        """Return our own tufeitou target id from 竹楼 look text, ignoring other players'."""
        if not look_tail:
            return None
        if uid:
            m = re.search(rf"\(({re.escape(uid)}'s tufeitou)\)", look_tail, re.I)
            if m:
                return m.group(1).lower()
        if name:
            m = re.search(rf"{re.escape(name)}的土匪头\(([^)]+)\)", look_tail)
            if m:
                return m.group(1).lower()
        return None

    @classmethod
    def _count_my_tufeitou(cls, look_tail, name, uid):
        """Count how many of our own 土匪头 are stacked in 竹楼."""
        if not look_tail:
            return 0
        total = 0
        uid_pat = re.compile(rf"\({re.escape(uid)}'s tufeitou\)", re.I) if uid else None
        name_pat = re.compile(rf"{re.escape(name)}的土匪头\(") if name else None
        for line in look_tail.splitlines():
            s = line.strip()
            if not s or "尸体" in s or "(Corpse)" in s:
                continue
            matched = (uid_pat and uid_pat.search(s)) or (name_pat and name_pat.search(s))
            if not matched:
                continue
            qm = re.match(r"^([零一二两三四五六七八九十百\d]+)位", s)
            if qm:
                n = cls.cn_num(qm.group(1))
                total += n if n and n > 0 else 1
            else:
                total += 1
        return total

    def maze_walk_to_taizipo(self):
        """From 龙虎殿 walk down 上十八盘 to 太子坡 using exit signatures."""
        dirs = {"north": "n", "south": "s", "east": "e", "west": "w", "northeast": "ne",
                "northwest": "nw", "southeast": "se", "southwest": "sw", "northup": "nu",
                "northdown": "nd", "southup": "su", "southdown": "sd", "eastup": "eu",
                "eastdown": "ed", "westup": "wu", "westdown": "wd", "northeastup": "neu",
                "northeastdown": "ned", "northwestup": "nwu", "northwestdown": "nwd",
                "southeastup": "seu", "southeastdown": "sed", "southwestup": "swu",
                "southwestdown": "swd", "up": "up", "down": "down", "enter": "enter"}
        for _ in range(40):
            room, ex, tail = self.look()
            if room == "太子坡":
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
                    log(f"taizipo maze: unknown 石阶 exits {es}")
                    return False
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
                    log(f"taizipo maze: unknown 上十八盘 exits {es}")
                    return False
            elif room == "剑河桥":
                d = "nw"
            elif room == "狮子峰":
                d = "sw"
            elif room == "九曲黄河墙":
                d = "ne"
            elif room == "复真观":
                d = "nd"
            else:
                log(f"taizipo maze: unexpected room {room} exits {es}")
                return False
            self.mv(d)
        return False

    def go_yuzhengong(self):
        """Walk from 十方堂 down the mountain to 遇真宫."""
        if self.where() != "十方堂":
            if not self.to_shifang():
                return False
        if not self.mv("sd", "龙虎殿"):
            if not self.permit_xiashan():
                return False
            if not self.mv("sd", "龙虎殿"):
                return False
        if not self.maze_walk_to_taizipo():
            return False
        return self._walk_checked(self.TAIZIPO_TO_YUZHENGONG)

    def go_shifang_from_yuzhengong(self):
        """Walk from 遇真宫 back up the mountain to 十方堂."""
        if not self._walk_checked(self.YUZHENGONG_TO_JIANHEQIAO):
            return False
        self.mv("w")
        for _ in range(40):
            r, ex, tail = self.look()
            if r == "石阶" and "westup" in ex:
                break
            es = set(re.findall(r"[a-z]+", ex))
            if r == "岩洞":
                d = "out"
            elif r == "剑河桥":
                d = "w"
            elif r == "上十八盘":
                if "east" in es and "northwestup" in es:
                    d = "nwu"
                elif "southeastdown" in es and "south" in es and "enter" not in es:
                    d = "s"
                elif "enter" in es:
                    d = "s"
                elif "north" in es and "northwestup" in es:
                    d = "nwu"
                else:
                    log(f"xiake return: unknown 上十八盘 exits {es}")
                    return False
            else:
                log(f"xiake return: unexpected room {r} in 上十八盘")
                return False
            self.mv(d)
        return self._walk_checked([("wu", "龙虎殿"), ("nu", "十方堂")])

    def _mv_hostile_safe(self, direction, expect, max_attempts=6, expect_exit=None):
        """Move one step through rooms where weak road 土匪 may ambush or block."""
        def _matched(room, ex):
            if expect is not None and (not room or expect not in room):
                return False
            if expect_exit and (not ex or expect_exit not in ex):
                return False
            return True

        for attempt in range(max_attempts):
            out = self.send(direction, wait=3.0)
            if "没有出路" in out or "没有掌门的同意" in out:
                room, ex, _ = self.look()
                if _matched(room, ex):
                    return True
                log(f"hostile_mv {direction}: blocked ({clean(out).strip()[:60]}) at {room}")
                return False
            room, ex, tail = parse_room(out)
            if room:
                self.room = room
                self.tail = tail
                if _matched(room, ex):
                    return True
            if self.COMBAT_BLOCK_RE.search(out):
                if "拦住你" in out or "把路一挡" in out:
                    # Road bandit (华阳岩 / 村口 / 山寨) blocks leaving even before combat starts;
                    # actively engage and clear it while keeping qi safe.
                    _, _, t_cur = self.look()
                    blocker = None
                    for label, bid in (("小土匪", "xiao tufei"), ("小喽罗", "xiao louluo"), ("土匪", "tufei")):
                        if label in t_cur and f"{label}头" not in t_cur:
                            blocker = bid
                            break
                    if blocker is None and "土匪(" in t_cur:
                        blocker = "tufei"
                    log(f"hostile_mv {direction}: road bandit blocking, clearing ({blocker or 'active'})")
                    if blocker:
                        self.send(f"kill {blocker}", wait=2.0, quiet=0.4)
                    for _ in range(12):
                        st = self.bot.hpbrief()
                        mq = st.get("max_qi", 0)
                        if mq and st.get("qi", mq) < mq * 0.45:
                            self.send("halt", wait=1.5)
                            break
                        if mq and st.get("qi", mq) < st.get("eff_qi", mq) * 0.80 and st.get("neili", 0) >= 30:
                            self.send("yun recover", wait=2.0, quiet=0.4)
                        else:
                            chunk = self.bot.wait_output(2.5, quiet=0.5)
                            if "死了" in chunk or "昏倒" in chunk:
                                break
                        _, _, t2 = self.look()
                        if not has_hostile_npc(t2):
                            break
                else:
                    self.send("halt", wait=1.5)
                    time.sleep(0.8)
                continue
            if self.BUSY_MOVE_RE.search(out):
                time.sleep(1.5)
                continue
            room, ex, _ = self.look()
            if _matched(room, ex):
                return True
            time.sleep(0.8)
        log(f"hostile_mv {direction}: failed to reach {expect} (at {self.room})")
        return False

    def _walk_hostile_safe(self, steps):
        i = 0
        backtracks = 0
        step_origins = {}
        while i < len(steps):
            step = steps[i]
            if len(step) == 3:
                d, expect, expect_exit = step
            else:
                d, expect = step
                expect_exit = None
            step_origins[i] = self.room
            if self._mv_hostile_safe(d, expect, expect_exit=expect_exit):
                i += 1
                continue
            # If road-bandit combat / wimpy pushed us back to the previous step's
            # origin room (e.g. fled 华阳岩 -> 山路 while clearing tufei), recover
            # qi and step back one index instead of aborting the whole walk.
            prev_origin = step_origins.get(i - 1) if i > 0 else None
            if i > 0 and prev_origin and backtracks < 2:
                room, _, _ = self.look()
                if room and room == prev_origin:
                    backtracks += 1
                    log(
                        f"hostile_walk: pushed back to {room} on step {i} ({d}); "
                        f"recovering and retrying from step {i - 1}"
                    )
                    self._recover_for_combat(min_qi_pct=0.75, min_neili_pct=0.35, max_rounds=4)
                    i -= 1
                    continue
            return False
        return True

    def _combat_engine(self):
        """Return a reusable CombatEngine bound to this bot (lazy for test doubles)."""
        eng = getattr(self, "_combat", None)
        if eng is None or eng.bot is not self.bot or eng._send != self.send:
            eng = CombatEngine(
                self.bot,
                wudang_sword_config(
                    wimpy=self.XIAKE_WIMPY,
                    jiali_cap=25,
                    retreat_qi_pct=self.XIAKE_RETREAT_QI_PCT,
                    retreat_eff_qi_pct=self.XIAKE_RETREAT_EFF_PCT,
                    retreat_neili=80,
                ),
                send_fn=self.send,
                log_fn=log,
            )
            self._combat = eng
        return eng

    # wimpy also flees when jing/max_jing <= wimpy (65).  Require a margin above it.
    XIAKE_MIN_JING_PCT = 0.75

    def _recover_for_combat(self, min_qi_pct=0.90, min_neili_pct=0.75, max_rounds=16):
        """Heal wounds, restore qi/jing, and dazuo back up in a safe room."""
        return self._combat_engine().recover(
            min_qi_pct=min_qi_pct,
            min_neili_pct=min_neili_pct,
            max_rounds=max_rounds,
            min_jing_pct=self.XIAKE_MIN_JING_PCT,
        )

    @staticmethod
    def _has_wielded_weapon(inv):
        return has_wielded_weapon(inv)

    def _fetch_backup_sword(self):
        """Fetch a free 竹剑 from 武当 武器室 when at 十方堂."""
        if self.where() != "十方堂":
            return False
        log("xiake: no weapon wielded; fetching backup sword from 武器室")
        if self._walk_checked(self.SAFE_CHANT_PLACES["武器室"]):
            self.send("get zhujian", wait=2.0)
            self.send("wield zhujian", wait=2.0)
            self.to_shifang()
            return True
        return False

    def _ensure_xiake_weapon(self):
        """Ensure a sword is wielded; if broken/missing, fetch a free 竹剑 from 武器室."""
        return self._combat_engine().ensure_weapon(
            inventory_fn=self.inventory,
            fallback_fn=self._fetch_backup_sword,
        )

    def _prep_xiake_combat(self):
        """Verify combat readiness and configure wimpy / jiali / weapon."""
        st = self.bot.hpbrief()
        mnl = st.get("max_neili", 0)
        mq = st.get("max_qi", 0)
        if mnl < self.XIAKE_MIN_MAX_NEILI or mq < self.XIAKE_MIN_MAX_QI:
            log(f"xiake: stats below combat floor (max_neili={mnl}, max_qi={mq})")
            return False
        # Pre-combat buffs (exert powerup) are applied right before entering 竹楼
        # at 山路 so the buff duration is not wasted on the walk to 草屋.
        self._combat_engine().prepare(
            apply_buffs=False,
            inventory_fn=self.inventory,
            weapon_fallback_fn=self._fetch_backup_sword,
        )
        inv = self.inventory() or ""
        # 2026-12-27 12:24: with only 竹剑 (+5) and 青色道袍 (+2), 土匪头 hit for
        # 376 and the character died after wimpy was set to 0.  Do not start the
        # fight on the backup bamboo sword when the 北侠 armour set is gone.
        if "竹剑" in inv and "青锋剑" not in inv and "北侠战甲" not in inv:
            log("xiake: unsafe gear (竹剑 without 青锋剑/北侠战甲); skipping combat quest")
            return False
        return True

    def _escape_jail(self):
        """Escape the bandit 监狱 (north cell -> s -> south cell -> bribe 狱卒 10 silver -> s -> 山寨).

        Source: newbiequest/wudang/fighter/npc/yu-zu.c opens jianyu1's south exit to
        /d/wudang/tufeicun only when given money worth >= 1000 (10 两白银).  There is
        no key, lock or timed release.  With less than 10 silver the verified way out
        (2026-12-25 18:43) is to let 狱卒 knock us out: the sect rescue
        「师门弟子及时赶到，将你送入『太极真意阁』救治」 moves us to 太极真意阁.
        """
        bribe_failed = False
        for _ in range(6):
            r, ex, tail = self.look()
            if r != "监狱":
                return True
            ex_str = ex or ""
            if "狱卒" not in (tail or ""):
                if "south" in ex_str:
                    self.mv("s")
                    continue
                log("jail: stuck in 监狱 without 狱卒 or south exit")
                return False
            if "south" in ex_str:
                self.mv("s")
                continue
            # Always try the bribe once: inventory text for money is not reliable
            # ("一两白银" vs "白银×N"), the server reply is.
            out = self.send("give 10 silver to yu zu", wait=3.0, quiet=0.6)
            if any(k in out for k in ("你没有那么多", "你身上没有", "哪有这东西", "没有这样东西")):
                bribe_failed = True
                break
            if any(k in out for k in ("打开", "小门", "给狱卒", "十两白银")):
                log("jail: bribed 狱卒 10 silver, exiting south to 山寨")
                self.mv("s")
                continue
        if bribe_failed:
            log("jail: fewer than 10 silver; cannot bribe 狱卒, using knockout rescue instead")
            return self._escape_jail_by_rescue()
        return self.where() != "监狱"

    def _escape_jail_by_rescue(self):
        """Get knocked out by 狱卒 so the sect rescue carries us to 太极真意阁.

        Fight unarmed, without armour and with jiali 0 / wimpy 0 so 狱卒 wins before we
        kill him (a dead 狱卒 could not knock us out).  Equipment is put back on after.
        """
        if getattr(self, "_jail_rescue_failed", False):
            return False
        self.send("wimpy 0", wait=1.5)
        self.send("jiali 0", wait=1.5)
        self.send("unwield zhujian", wait=1.5)
        self.send("remove all", wait=2.0)
        fight_out = self.send("kill yu zu", wait=3.0)
        rescued = False
        if any(k in fight_out for k in ("想杀死你", "看起来", "吼道")) or not fight_out.strip():
            deadline = time.monotonic() + 150.0
            while time.monotonic() < deadline:
                time.sleep(4.0)
                if hasattr(self.bot, "is_unconscious") and self.bot.is_unconscious():
                    rescued = True
                    break
                r = self.where()
                if r and r != "监狱":
                    rescued = True
                    break
        else:
            log("jail: 狱卒 fight did not start: " + " ".join(fight_out.split())[:80])
        if rescued and hasattr(self.bot, "wait_until_awake"):
            self.bot.wait_until_awake()
        # Re-equip regardless of outcome.
        self.send("halt", wait=1.5)
        self.send("wear all", wait=2.0)
        self.send("wield zhujian", wait=2.0)
        self.send(f"wimpy {self.XIAKE_WIMPY}", wait=1.5)
        r = self.where()
        if r == "监狱":
            log("jail: knockout rescue did not move us out of 监狱")
            self._jail_rescue_failed = True
            return False
        log(f"jail: rescued by sect after 狱卒 knockout; now at {r}")
        return True

    FOREST_ROOMS = ("小树林", "树丛", "榕树下", "密林", "林间小路", "林间空地")
    FOREST_JAIL_SECONDS = 360  # maze2.c: enter forest >= 360s after ask 崔老汉 -> 监狱

    def _xiake_forest_overdue(self, margin=60):
        t0 = getattr(self, "_xiake_fight_stime", None)
        return bool(t0) and time.time() - t0 >= self.FOREST_JAIL_SECONDS - margin

    def _leave_forest(self):
        """Leave a 小树林 maze room promptly (maze2.c jails after the 360s quest clock).

        First use the previously verified `enter` -> 山寨 step.  If that does not get
        us out (maze exits differ per room), walk visible exits, preferring `enter`,
        and stop as soon as the room is no longer forest.
        """
        self._mv_hostile_safe("enter", "山寨", max_attempts=2)
        for _ in range(8):
            r, ex, tail = self.look()
            if r is None:
                r = self.room
            if r == "太极真意阁":
                log("forest: knocked out and rescued to 太极真意阁 while leaving 小树林")
                return False
            if r == "监狱":
                return False
            if r not in self.FOREST_ROOMS:
                return True
            # 2027-01-02 22:15: a forest 土匪 attacked while we wandered the maze;
            # walking exits kept failing (「把路一挡」) and we were killed.  Fight the
            # attacker instead of trying to walk away.
            if "<战斗中>" in (tail or "") or has_hostile_npc(tail or ""):
                if not self._fight_forest_bandit():
                    return False
                continue
            exits = re.findall(r"[a-z]+", ex or "")
            order = [d for d in ("enter",) if d in exits] + [d for d in exits if d != "enter"]
            if not order:
                order = ["enter"]
            moved = False
            for d in order:
                out = self.send(d, wait=2.5, quiet=0.5)
                if "待了太长时间" in out or "被抓到土匪窝" in out:
                    log("forest: captured into 监狱 while leaving 小树林")
                    return False
                if "没有出路" in out or "把路一挡" in out or "拦住" in out:
                    continue
                moved = True
                break
            if not moved:
                # Blocked by a forest 土匪: fight it briefly rather than wait out the clock.
                self.send("kill tu fei", wait=3.0)
        r = self.where()
        return r not in self.FOREST_ROOMS and r != "监狱"

    def _fight_forest_bandit(self, max_seconds=90):
        """Fight a forest 土匪 that blocks leaving the 小树林 maze."""
        log("forest: fighting blocking 土匪 instead of walking exits")
        self.send("kill tu fei", wait=2.0, quiet=0.4)
        deadline = time.monotonic() + max_seconds
        while time.monotonic() < deadline:
            chunk = self.bot.wait_output(2.5, quiet=0.5)
            if any(k in chunk for k in ("眼前一黑", "太极真意阁", "你死了")):
                log("forest: knocked out while fighting forest 土匪")
                return False
            r, _, tail = self.look()
            if r == "太极真意阁":
                return False
            if "<战斗中>" not in (tail or "") and not has_hostile_npc(tail or ""):
                return True
            st = self.bot.hpbrief() or {}
            mq = st.get("max_qi", 0)
            if mq and st.get("qi", mq) < mq * 0.35:
                self.send("yun recover", wait=1.5, quiet=0.3)
        log("forest: 土匪 fight timed out")
        return False

    def _retreat_from_zhulou(self):
        """Leave 竹楼 -> 山寨 -> 山路(山寨口) safely."""
        for _ in range(8):
            r = self.where()
            if r == "山路":
                return True
            if r == "太极真意阁":
                return False
            if r == "监狱":
                if not self._escape_jail():
                    return False
                continue
            if r == "林中小路":
                self._mv_hostile_safe("wd", "山寨", max_attempts=4)
                continue
            if r == "竹楼":
                self.send("halt", wait=1.5)
                self._mv_hostile_safe("n", "山寨", max_attempts=4)
                continue
            if r in self.FOREST_ROOMS:
                if not self._leave_forest():
                    if self.where() == "监狱":
                        continue
                    return False
                continue
            if r == "山寨":
                self._mv_hostile_safe("w", "山路", max_attempts=4)
                continue
            break
        return self.where() == "山路"

    def _loot_yin_zhuozi(self):
        """Loot 银镯子 from our bandit leader's corpse (handles multiple corpses)."""
        for cmd in (
            "get zhuozi from corpse",
            "get zhuozi from corpse 2",
            "get zhuozi from corpse 3",
            "get yin zhuozi",
        ):
            out = self.send(cmd, wait=2.5, quiet=0.5)
            if "银镯子" in out and ("搜出" in out or "捡起" in out):
                log("xiake: looted 银镯子")
                return True
        if "银镯子" in self.inventory():
            return True
        return False

    def _fight_tufeitou(self, name, uid, max_rounds=12, max_seconds=480):
        """Hit-and-run combat against our 土匪头 in 竹楼 via CombatEngine."""
        deadline = time.monotonic() + max_seconds
        engine = self._combat_engine()
        target_label = f"{name}的土匪头" if name else "土匪头"

        for rnd in range(1, max_rounds + 1):
            if time.monotonic() >= deadline:
                log("xiake: combat time budget exhausted")
                break
            if self.where() != "山路":
                if not self._retreat_from_zhulou():
                    log(f"xiake: cannot reach 山路 staging room (at {self.room})")
                    return False
            if not self._recover_for_combat():
                log("xiake: unable to recover safely before combat round")
                return False
            # Refresh jiali (exert heal resets jiali to 0) and apply pre-combat exert powerup (0 busy)
            engine.prepare(
                apply_buffs=True,
                check_weapon=True,
                weapon_fallback_fn=self._fetch_backup_sword,
            )
            if self._xiake_forest_overdue():
                # Past ~300s since ask 崔老汉: a random wimpy flee from 山寨/竹楼 can land
                # in the 小树林 maze, and maze2.c then jails us (>= 360s).  Fight it out;
                # a knockout is rescued to 太极真意阁, which is recoverable.
                if not getattr(self, "_xiake_wimpy_off", False):
                    log("xiake: forest jail clock near 360s; setting wimpy 0 to avoid fleeing into 小树林")
                    self.send("wimpy 0", wait=1.5)
                    self._xiake_wimpy_off = True
            elif getattr(self, "_xiake_wimpy_off", False):
                self.send(f"wimpy {self.XIAKE_WIMPY}", wait=1.5)
                self._xiake_wimpy_off = False
            if not self._walk_hostile_safe([("e", "山寨"), ("s", "竹楼")]):
                log("xiake: failed to enter 竹楼")
                self._retreat_from_zhulou()
                continue
            # Use the room text returned by entering 竹楼 directly when available so we
            # do not waste an extra look() round while stacked bosses hit us.
            if self.room == "竹楼" and getattr(self, "tail", ""):
                room, tail = self.room, self.tail
            else:
                room, _, tail = self.look()
            if room != "竹楼":
                self._retreat_from_zhulou()
                continue
            boss_count = self._count_my_tufeitou(tail, name, uid)
            aggro_count = count_aggro_lines(tail)
            aggro_on_entry = aggro_count > 0 or any(k in tail for k in ("想杀死你", "打了起来", "看招"))
            # Non-aggro stacked bosses (attitude=heroism) do NOT assist each other when we
            # target a single one; only abort on entry when multiple bosses actually aggro us.
            if boss_count >= 2 and (aggro_count >= 2 or (boss_count >= 3 and aggro_on_entry)):
                # Previously this retreated and aborted (-> cancel), and the next
                # 侠客 asked 崔老汉 again, spawning yet another 土匪头.  Instead fight
                # one of them now with powerup/chan; the engine still retreats on
                # low qi or genuine multi-aggro mid-fight.
                log(
                    f"xiake: 竹楼 stacked with {boss_count} own 土匪头 "
                    f"(aggro_count={aggro_count}, aggro={aggro_on_entry}); engaging one instead of aborting"
                )
            target = self._parse_my_tufeitou(tail, name, uid)
            if not target:
                if self._loot_yin_zhuozi():
                    self._retreat_from_zhulou()
                    return True
                log("xiake: target 土匪头 not found in 竹楼")
                self._retreat_from_zhulou()
                return False
            log(f"xiake: round {rnd}/{max_rounds} attacking {target} (room_bosses={boss_count})")

            def _verify_zhulou():
                r2, _, t2 = self.look()
                if r2 == "太极真意阁":
                    return OUTCOME_UNCONSCIOUS
                if r2 != "竹楼":
                    return OUTCOME_RETREAT
                if not self._parse_my_tufeitou(t2, name, uid):
                    return OUTCOME_VICTORY
                return None

            res = engine.engage(
                target,
                char_name=name,
                target_name=target_label,
                on_retreat=self._retreat_from_zhulou,
                verify_fn=_verify_zhulou,
                retreat_room_hints=("山寨 -",),
                max_seconds=min(45.0, max(5.0, deadline - time.monotonic())),
            )
            if res.outcome == OUTCOME_VICTORY:
                log(f"xiake: 土匪头 defeated! (performs={res.performs_used}, recovers={res.recovers_used})")
                got = self._loot_yin_zhuozi()
                self._retreat_from_zhulou()
                return got
            if res.outcome == OUTCOME_MISSING_TARGET:
                if self._loot_yin_zhuozi():
                    self._retreat_from_zhulou()
                    return True
                self._retreat_from_zhulou()
                return False
            if res.outcome == OUTCOME_UNCONSCIOUS:
                log("xiake: single-hit/burst KO -> rescued to 太极真意阁; aborting this attempt")
                return False
            if res.outcome == OUTCOME_MULTI_AGGRO:
                log(f"xiake: round {rnd} surrounded by multiple attackers; retreating and aborting")
                return False
            log(f"xiake: round {rnd} {res.outcome} ({res.reason}); regrouping at 山路")
        log("xiake: max combat rounds reached without killing 土匪头")
        self._retreat_from_zhulou()
        return False

    def _return_from_xiake_area(self):
        """Walk back to 十方堂 from any room in the 侠客 quest area."""
        for _ in range(30):
            r, ex, _ = self.look()
            if r == "十方堂":
                return True
            if r == "监狱":
                if not self._escape_jail():
                    return False
                continue
            if r == "林中小路":
                self._mv_hostile_safe("wd", "山寨"); continue
            if r == "竹楼":
                self._retreat_from_zhulou(); continue
            if r in self.FOREST_ROOMS:
                if not self._leave_forest() and self.where() != "监狱":
                    return False
                continue
            if r == "山寨":
                self._mv_hostile_safe("w", "山路"); continue
            if r == "草屋":
                self._walk_hostile_safe(self.CAOWU_TO_SHANLU); continue
            if r == "小路":
                self._walk_hostile_safe(self.CAOWU_TO_SHANLU[1:]); continue
            if r == "村口":
                self._walk_hostile_safe(self.CAOWU_TO_SHANLU[2:]); continue
            if r == "华阳岩":
                self._mv_hostile_safe("nd", "山路"); continue
            if r == "山路":
                if "northwestdown" in ex:
                    self._walk_checked(self.SHANLU_TO_YUZHENGONG); continue
                if "northeast" in ex and "east" in ex:
                    self._walk_hostile_safe([("ne", "华阳岩"), ("nd", "山路")]); continue
            if r == "隐仙岩":
                self._walk_checked(self.SHANLU_TO_YUZHENGONG[1:]); continue
            if r == "蒿口":
                self._walk_checked(self.SHANLU_TO_YUZHENGONG[2:]); continue
            if r == "土路":
                self._walk_checked(self.SHANLU_TO_YUZHENGONG[3:]); continue
            if r == "草店":
                self._mv_hostile_safe("sw", "遇真宫"); continue
            if r == "遇真宫":
                return self.go_shifang_from_yuzhengong()
            if r in ("进山门", "元和观", "好汉坡", "回龙观", "磨针井", "太子坡", "剑河桥", "上十八盘"):
                # Walk down to 遇真宫 or directly up via to_shifang
                idx_map = {
                    "进山门": 2, "元和观": 3, "好汉坡": 5, "回龙观": 6,
                    "磨针井": 8, "太子坡": 9,
                }
                if r in idx_map:
                    if self._walk_checked(self.YUZHENGONG_TO_JIANHEQIAO[idx_map[r]:]):
                        self.mv("w")
                        continue
                return self.to_shifang()
            return self.to_shifang()
        return self.where() == "十方堂"

    def _xiake_abort(self, reason):
        log(f"xiake: aborting ({reason})")
        self._return_from_xiake_area()
        self.to_shifang()
        self.heal_if_injured()
        self.cancel(f"xiake: {reason}")
        return False

    def do_xiake(self):
        """Automated 武当侠客 (fighter) quest with hit-and-run combat & safety exit."""
        if not self._prep_xiake_combat():
            self.cancel("xiake: character below combat safety threshold")
            return False
        self._recover_for_combat(min_qi_pct=0.90, min_neili_pct=0.75)
        name, uid = self._char_identity()
        if not self.go_yuzhengong():
            return self._xiake_abort("failed to reach 遇真宫")
        if not self._walk_checked(self.YUZHENGONG_TO_SHANLU):
            return self._xiake_abort("failed to reach 山路")
        if not self._walk_hostile_safe(self.SHANLU_TO_CAOWU):
            return self._xiake_abort("failed to reach 草屋")
        ask_out = self.send("ask cui about 麻烦", wait=3.5, quiet=0.8)
        # cuilaohan.c sets quest_fighter/fight_stime here; maze2.c jails anyone who
        # enters a 小树林 room >= 360s after that.  Retries keep the same quest, so the
        # clock keeps running across retries.
        if not getattr(self, "_xiake_fight_stime", None):
            self._xiake_fight_stime = time.time()
        log("xiake cui: " + " ".join(clean(ask_out).split())[:120])
        if "让人没法活" in ask_out:
            return self._xiake_abort("quest not active at 崔老汉")
        if not self._walk_hostile_safe(self.CAOWU_TO_SHANLU):
            return self._xiake_abort("failed to return from 草屋 to 山路")
        won = self._fight_tufeitou(name, uid)
        # A lost fight used to cancel the quest; the next 侠客 then asked 崔老汉
        # again and spawned another 土匪头 (stacking).  Keep the same quest and
        # retry the fight: 崔老汉 will not spawn again while ask_info is set, and
        # a dead boss leaves the 银镯子 on its corpse.
        for retry in range(1, self.XIAKE_FIGHT_RETRIES + 1):
            if won:
                break
            log(f"xiake: fight not won; retry {retry}/{self.XIAKE_FIGHT_RETRIES} on the same quest (no cancel, no re-ask)")
            self._return_from_xiake_area()
            self.to_shifang()
            self.heal_if_injured()
            self._recover_for_combat(min_qi_pct=0.90, min_neili_pct=0.75)
            if not self.go_yuzhengong() or not self._walk_checked(self.YUZHENGONG_TO_SHANLU):
                log("xiake: retry could not reach 山路")
                continue
            won = self._fight_tufeitou(name, uid)
        self._xiake_fight_stime = None
        if getattr(self, "_xiake_wimpy_off", False):
            self.send(f"wimpy {self.XIAKE_WIMPY}", wait=1.5)
            self._xiake_wimpy_off = False
        if not won:
            return self._xiake_abort("unable to defeat 土匪头 safely")
        # Return 银镯子 to 崔老汉
        self._recover_for_combat(min_qi_pct=0.75, min_neili_pct=0.40, max_rounds=5)
        if not self._walk_hostile_safe(self.SHANLU_TO_CAOWU):
            return self._xiake_abort("failed to return to 草屋 with 银镯子")
        gout = self.send("give yin zhuozi to cui", wait=3.5, quiet=0.8)
        if "太感谢" not in gout and "银镯子" in self.inventory():
            gout = self.send("give cui yin zhuozi", wait=3.5, quiet=0.8)
        log("xiake give: " + " ".join(clean(gout).split())[:120])
        self.send("drop ma sheng", wait=2.0)
        if "太感谢" not in gout and "银镯子" in self.inventory():
            return self._xiake_abort("崔老汉 did not accept 银镯子")
        if not self._walk_hostile_safe(self.CAOWU_TO_SHANLU):
            return self._xiake_abort("failed to leave 草屋 after delivery")
        if not self._walk_checked(self.SHANLU_TO_YUZHENGONG):
            return self._xiake_abort("failed to return to 遇真宫")
        if not self.go_shifang_from_yuzhengong():
            self.to_shifang()
        tout = self.turnin()
        if "奖励" in tout or "完成了侠客" in tout or "侠客任务" in tout:
            self.stats["xiake"] = self.stats.get("xiake", 0) + 1
            self.heal_if_injured()
            return True
        log("xiake: turn-in not accepted; cancelling")
        self.cancel("xiake turn-in not accepted")
        return False

    # ---------- unfinished quest held at loop start ----------
    def ask_held_quest(self):
        """Ask 冲虚 about success while a quest is held.

        While the quest is unfinished 冲虚 describes it instead of rewarding,
        e.g. 「你的侠客任务需要你到双井子村帮崔老汉解决麻烦。」 or
        「你的诵经任务需要你在十方堂诵唱庄子·杂篇「下卷」的庄子·杂篇·让王(29)。」
        Nothing is cancelled by this query.
        """
        out = ""
        for _ in range(3):
            out = self.send("ask chongxu about success", wait=4.0, quiet=0.8)
            if "这里没有这个人" in out:
                self.to_shifang()
                continue
            if "说话太快" in out:
                time.sleep(2.5)
                continue
            marker = "你向冲虚道长打听有关『success』的消息"
            idx = out.rfind(marker)
            if idx != -1:
                out = out[idx:]
            m_other = re.search(r"\n[^\n]*?(?<!你)向冲虚道长打听", out)
            if m_other:
                out = out[:m_other.start()]
            return out
        return out

    def handle_unfinished_quest(self, ask_reply=""):
        """冲虚 said 「还有任务在身」: continue the held quest instead of cancelling it."""
        if self.where() != "十方堂":
            self.to_shifang()
        desc = clean(self.ask_held_quest())
        flat = " ".join(desc.split())
        if "奖励" in desc or "出色地完成" in desc:
            log("unfinished quest: success query was rewarded; quest already completed: " + flat[:120])
            return True
        if "侠客" in desc or "崔老汉" in desc:
            log("unfinished quest is 侠客; continuing it (no cancel): " + flat[:120])
            log("quest: 侠客 (resumed)")
            return self.resume_xiake()
        if "诵经" in desc or "诵唱" in desc:
            text = songjing_text_from_held_desc(desc)
            if text:
                log("unfinished quest is 诵经; continuing it (no cancel): " + flat[:140])
                return self.do_songjing(text)
            log("unfinished quest is 诵经 but its description could not be parsed; "
                "leaving it held (no cancel): " + flat[:140])
            time.sleep(10)
            return False
        kind = None
        if "阵法" in desc or "五行阵" in desc:
            kind = "zhenfa"
        elif "采气" in desc:
            kind = "caiqi"
        elif "炼丹" in desc or "丹炉" in desc:
            kind = "liandan"
        if kind:
            log(f"unfinished quest is {kind}; continuing it (no cancel): " + flat[:120])
            return {"zhenfa": self.do_zhenfa, "caiqi": self.do_caiqi,
                    "liandan": self.do_liandan}[kind]()
        if "没有领任何" in desc:
            # 任务在身 a moment ago but nothing held now: it expired or was
            # cleared elsewhere.  Nothing to cancel.
            log("unfinished quest: 冲虚 now says no quest is held; asking for a new quest")
            return False
        held = self.held_books()
        if held:
            # A carried scripture book means a 诵经 quest, but without the
            # chapter/place we cannot continue it.  Keep it rather than cancel.
            log(f"unfinished quest type unknown; carrying scripture books {held} suggests 诵经; "
                "leaving it held (no cancel): " + flat[:140])
            time.sleep(10)
            return False
        log("unfinished quest type unknown from 冲虚 success reply; leaving it held (no cancel): "
            + (flat[:140] or "(empty reply)"))
        time.sleep(10)
        return False

    def resume_xiake(self):
        """Continue a 侠客 quest that was already accepted (e.g. before a restart)."""
        if "银镯子" in ANSI_RE.sub("", self.inventory()):
            log("xiake resume: 银镯子 already carried; delivering it to 崔老汉")
            return self._deliver_xiake_bracelet()
        # do_xiake asks 崔老汉 about 麻烦 again; while the same quest is held he
        # repeats the request and does not spawn another 土匪头 (ask_info set).
        return self.do_xiake()

    def _deliver_xiake_bracelet(self):
        self._recover_for_combat(min_qi_pct=0.75, min_neili_pct=0.40, max_rounds=5)
        if self.where() != "草屋":
            # Go back to 十方堂 first (handles 竹楼/小树林/监狱), then walk down
            # the known route 遇真宫 -> 山路 -> 草屋.
            self._return_from_xiake_area()
            self.to_shifang()
            if not self.go_yuzhengong():
                return self._xiake_abort("resume: failed to reach 遇真宫 with 银镯子")
            if not self._walk_checked(self.YUZHENGONG_TO_SHANLU):
                return self._xiake_abort("resume: failed to reach 山路 with 银镯子")
            if not self._walk_hostile_safe(self.SHANLU_TO_CAOWU):
                return self._xiake_abort("resume: failed to reach 草屋 with 银镯子")
        gout = self.send("give yin zhuozi to cui", wait=3.5, quiet=0.8)
        if "太感谢" not in gout and "银镯子" in self.inventory():
            gout = self.send("give cui yin zhuozi", wait=3.5, quiet=0.8)
        log("xiake give: " + " ".join(clean(gout).split())[:120])
        self.send("drop ma sheng", wait=2.0)
        if "太感谢" not in gout and "银镯子" in self.inventory():
            return self._xiake_abort("崔老汉 did not accept 银镯子")
        if not self._walk_hostile_safe(self.CAOWU_TO_SHANLU):
            return self._xiake_abort("failed to leave 草屋 after delivery")
        if not self._walk_checked(self.SHANLU_TO_YUZHENGONG):
            return self._xiake_abort("failed to return to 遇真宫")
        if not self.go_shifang_from_yuzhengong():
            self.to_shifang()
        tout = self.turnin()
        if "奖励" in tout or "完成了侠客" in tout:
            self.stats["xiake"] = self.stats.get("xiake", 0) + 1
            self.heal_if_injured()
            return True
        log("xiake: turn-in not accepted; cancelling")
        self.cancel("xiake turn-in not accepted")
        return False

    # ---------- main loop ----------
    def loop(self, minutes=50.0, learn_every=6):
        deadline = time.monotonic() + minutes * 60  # monotonic: host suspend/freeze must not eat the quest budget
        self.to_shifang()
        n = 0
        idle = 0
        while time.monotonic() < deadline:
            if self.fullme_block:
                if self.handle_fullme_block():
                    continue
                log("fullme block detected; stopping quest loop")
                break
            if time.time() - getattr(self, "_last_supply", 0) > 90:
                self._last_supply = time.time()
                self.supply()
            # Safe point: previous quest finished/cancelled, next not yet asked.
            periodic_fullme(self.bot)
            out = self.ask_quest()
            c = clean(out)
            if not c.strip():
                c = clean(self.bot.wait_output(4.0))
            if "请稍等" in c:
                idle += 1
                time.sleep(4)
                continue
            if "任务在身" in c:
                # A quest from before a restart/loop start is still ours.  Never
                # cancel it blindly: 18:59 on 2026-12-25 this cancelled an
                # unfinished 侠客 and took a new one.
                self.handle_unfinished_quest(c)
                continue
            qtype = classify_quest_reply(c)
            if "fullme" in c or "我看你是机器人" in c:
                if qtype:
                    log(f"fullme notice alongside {qtype} quest; solving fullme before executing quest")
                else:
                    log("冲虚 demands fullme: " + " ".join(c.split())[:100])
                if self.handle_fullme_block():
                    if not qtype:
                        continue
                else:
                    self.fullme_block = True
                    break
            if qtype == "zhenfa":
                log("quest: 阵法")
                self.do_zhenfa()
            elif qtype == "caiqi":
                log("quest: 采气")
                self.do_caiqi()
            elif qtype == "liandan":
                log("quest: 炼丹")
                self.do_liandan()
            elif qtype == "songjing":
                log("quest: 诵经")
                self.do_songjing(c)
            elif qtype == "xiake":
                log("quest: 侠客")
                self.do_xiake()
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


def acquire_loop_lock(lock_path=None):
    """Acquire a non-blocking exclusive lock so only one wdq loop can run."""
    path = lock_path or os.path.join(DIR, "wdq.lock")
    fh = open(path, "a+")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        return None
    fh.seek(0)
    fh.truncate()
    fh.write(f"{os.getpid()}\n")
    fh.flush()
    return fh


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "loop"
    if cmd == "loop":
        _lock_fh = acquire_loop_lock()
        if _lock_fh is None:
            log("another wdq loop already holds wdq.lock; exiting")
            sys.exit(0)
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
