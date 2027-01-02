#!/usr/bin/env python3
"""扬州零潜能持续练功：先爬大榕树练基本轻功，再读《说文解字》。

必须设置 OPENXKX_DIR，每个角色使用独立目录。普通食物和清水补给，
不发言、不战斗、不消耗潜能，也不自动处理验证码（遇到时安全停止）。
"""
import argparse
import collections
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import time
import traceback

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from common import free_train as ft
from quests.yaoyu import parse_age
from common.funding import FundingMixin, strip_job_url

STOP = "continuous_train.stop"
PID = "continuous_train.pid"
LOCK = "continuous_train.lock"
LOG = "continuous_train.log"
STATE = "continuous_train.state"

# 扬州实测路线。每个节点用房间名或地图标记识别，避免同名街道走错。
MARKERS = {
    "square": ("扬州城的中心", "大榕树(Rong shu)"),
    "north1": ("扬州钱庄----北大街----客店",),
    "north2": ("武庙----北大街----醉仙楼",),
    "restaurant": ("北大街----醉仙楼",),
    "inn": ("北大街-----客店",),
    "inn2": ("客店二楼",),
    "bed": ("客店里间",),
    "south1": ("赌场----南大街----当铺",),
    "south2": ("春来茶馆----南大街----丽春院",),
    "tea": ("春来茶馆",),
    "station": ("扬州当地的一家马车行",),
    "northgate": ("城墙脚下-----北门-----城北军营",),
    "bank": ("扬州钱庄---北大街", "钱庄老板"),
}
ROOM_NAMES = {
    "square": "中央广场", "north1": "北大街", "north2": "北大街",
    "restaurant": "醉仙楼", "inn": "客店", "inn2": "客店二楼",
    "bed": "客店里间", "south1": "南大街", "south2": "南大街",
    "tea": "春来茶馆", "station": "中原马车行", "northgate": "北门",
    "bank": "扬州钱庄",
}
EDGES = {}


def link(a, forward, b, backward):
    EDGES.setdefault(a, []).append((forward, b))
    EDGES.setdefault(b, []).append((backward, a))


link("square", "n", "north1", "s")
link("north1", "n", "north2", "s")
link("north2", "e", "restaurant", "w")
link("north2", "n", "northgate", "s")
link("north1", "e", "inn", "w")
link("north1", "w", "bank", "e")
link("inn", "up", "inn2", "down")
link("inn2", "enter", "bed", "out")
link("square", "s", "south1", "n")
link("south1", "s", "south2", "n")
link("south2", "w", "tea", "e")
link("tea", "w", "station", "e")

SANQIN_ROUTE = [
    ("e", "东市"), ("n", "东市"), ("n", "春明门大街"),
    ("w", "春明门大街"), ("w", "朱雀大街"), ("w", "金光门大街"),
    ("w", "金光门大街"), ("w", "金光门大街"), ("n", "关中马车行"),
]

ALLOWED = re.compile(
    r"^(?:n|s|e|w|up|down|enter|out|look|hp|hpbrief|skills|i|score|mudage|save|"
    r"look (?:jiudai|pot)|climb tree|du shu for [1-9][0-9]?|sleep|"
    r"eat (?:jitui|hu bing)|drop bone|drink(?: (?:jiudai|pot))?|fillall|"
    r"buy (?:jitui|jiudai)|check|score 存款|set hpbrief long|qu [1-9][0-9]? silver|qu [1-9][0-9]? coin|gu yangzhou|qu yangzhou|xia)$"
)


FAINT_RE = re.compile(
    r"^你的?眼前一黑|^你(?:现在)?正?昏迷|^你(?:已经)?昏倒在地|^你陷入昏迷|"
    r"^接著什么也不知道了|^接着什么也不知道了")
WEAK_RE = re.compile(r"你身子发虚|你的气血不足|你气血不足|你感到气血不足")
DEATH_RE = re.compile(r"^你(?:已经)?死了|^你死亡了|^你被.{0,30}(?:杀死|击杀)了")
TRANSIENT_RE = re.compile(
    r"太频繁|过于频繁|请.*稍[后候]|稍后再试|刚查看过|"
    r"你(?:现在)?(?:正忙|还在忙)|你说话太快|系统喘气|"
    r"你(?:现在)?(?:过于疲倦|太疲倦|疲惫不堪|太累|极度疲倦).*?(?:无法|不能|先)|"
    r"你(?:正在睡觉|还在睡觉|睡得正香|还没有醒来|尚未清醒)")
FATIGUE_RE = re.compile(
    r"你(?:现在)?(?:过于疲倦|太疲倦|疲惫不堪|太累|极度疲倦).*?(?:无法|不能|先)")

REST_BELOW = 0.65
REST_UNTIL = 0.90


def verification(text):
    # 公共频道的红包等消息也可能带 fullme 链接，只判断服务器发给本人的提示。
    t = clean(text)
    return "fullme.pkuxkx.net/robot.php" in t or "我看你是机器人吧" in t


class Halt(Exception):
    def __init__(self, reason, detail=""):
        super().__init__(reason + (": " + detail if detail else ""))
        self.reason = reason
        self.detail = detail


def clean(text):
    """忽略公共频道和私聊，防止其他玩家的文字影响判断。"""
    out = []
    for line in ft.strip_ansi(text).splitlines():
        s = line.strip()
        if s.startswith(">>>") or s.startswith("====="):
            continue
        t = s[1:].strip() if s.startswith(">") else s
        if re.match(r"【[^】]+】", t) or "频道】" in t:
            continue
        if "告诉你：" in t and not t.startswith("钱眼开记完帐，告诉你："):
            continue
        if t:
            out.append(t)
    return "\n".join(out)


# 房间标题后可能带星标或天气标记，如「客店 - ★」「北大街 - [晴朗]」。
ROOM_TITLE_RE = re.compile(
    r"^([\u4e00-\u9fff]{1,12})\s+-\s*(?:[★☆]\s*)?(?:\[[^\]\n]{1,12}\]\s*)?$",
    re.M)


def identify(text):
    t = clean(text)
    # 先按房间标题判断；小地图也可能显示相邻房间名称。
    rooms = []
    for line in t.splitlines():
        m = ROOM_TITLE_RE.match(line)
        if m:
            rooms.append(m.group(1))
    room = rooms[-1] if rooms else None
    # 扬州中央广场的回复有时省略房间标题。
    if room == "中央广场" or (room is None and "这里是扬州城的中心" in t):
        if "大榕树" in t or "扬州城的中心" in t or room == "中央广场":
            return "square"
    candidates = [k for k, name in ROOM_NAMES.items() if name == room]
    if len(candidates) == 1:
        k = candidates[0]
        if k == "station" and "扬州当地" not in t:
            return None
        if k == "tea" and not ("阿庆" in t or "茶香" in t or "不要钱的茶水" in t):
            return None
        if k in ("inn", "inn2", "bed"):
            markers = {
                "inn": ("北大街-----客店",),
                "inn2": ("客店二楼的走廊",),
                "bed": ("十几张小木床",),
            }
            compact = re.sub(r"\s+", "", t)
            if k == "inn" and "这是一家价钱低廉的客栈" in compact and "客店的主人从不露面" in compact:
                return k
            if not any(m in t for m in markers[k]):
                return None
        return k
    for k in candidates:
        if any(m in t for m in MARKERS[k]):
            return k
    # 长时间未 fullme 时游戏省略小地图，改用长描述区分同名街道。
    descriptions = {
        "north1": ("东边是一家生意兴隆的客栈", "东南边新开了一个比武场", "一家钱庄"),
        "north2": ("太白遗风", "那就是天下学武之人所共同敬仰的武庙"),
        "south1": ("南大街乃是城里的繁华地段", "墙上写着一个大大的「当」字", "最大的一家赌场"),
        "south2": ("南边通往南城门", "西边是一家顾客众多的茶馆", "天下闻名的丽春院"),
    }
    compact = re.sub(r"\s+", "", t)
    for k in candidates:
        if k in descriptions and all(part in compact for part in descriptions[k]):
            return k
    return None


def room_title(text):
    names = ROOM_TITLE_RE.findall(clean(text))
    return names[-1] if names else None


EDIBLE_FOODS = ("jitui", "hu bing")
WEIGHT_CHENG = {
    "零": 0, "一": 10, "二": 20, "三": 30, "四": 40,
    "五": 50, "六": 60, "七": 70, "八": 80, "九": 90, "十": 100,
}


def inventory(text):
    """只读取背包表格，返回各物品数量与负重百分比。"""
    t = clean(text)
    lines = t.splitlines()
    headers = [i for i, l in enumerate(lines) if "你共携带" in l]
    if not headers:
        raise Halt("inventory_unavailable")
    # 只解析最后一份背包回复。真实背包是带边框的完整表格，截断时不能当成空背包。
    lines = lines[headers[-1]:]
    header = lines[0]
    t = "\n".join(lines)
    structured = bool(re.search(r"\[\s*(?:装\s*备|财\s*宝|食\s*物|其\s*它)\s*\]", t))
    if header.startswith("│") or structured:
        end = next((i for i, l in enumerate(lines) if l.startswith("└")), None)
        if end is None:
            raise Halt("inventory_unavailable", "背包回复不完整")
        lines = lines[:end]
    body = "\n".join(l for l in lines if l.startswith("│"))
    if not body:
        raise Halt("inventory_unavailable", "背包表格缺失")
    inv = {}
    patterns = {
        "jitui": r"烤鸡腿\(Jitui\)",
        "hu bing": r"胡饼\(Hu bing\)",
        "bone": r"[\u4e00-\u9fff]+\(Bone\)",
        "jiudai": r"牛皮酒袋\(Jiudai\)",
        "pot": r"水壶\(Pot\)",
        "shu": r"说文解字\(Shu\)",
        "gold": r"黄金",
        "silver": r"白银",
        "coin": r"铜板",
    }
    for k, p in patterns.items():
        ms = list(re.finditer(p + r"(?:×(\d+))?", body, re.I))
        inv[k] = sum(int(m.group(1)) if m.group(1) else 1 for m in ms)
    inv["money"] = inv["gold"] * 10000 + inv["silver"] * 100 + inv["coin"]
    weight_pct = None
    if "不到一成" in header:
        weight_pct = 5
    else:
        wm = re.search(r"(?:接近|约|已达|超过|不足)?([零一二三四五六七八九十\d]+)成", header)
        if wm:
            raw_w = wm.group(1)
            if raw_w.isdigit():
                val = int(raw_w)
                weight_pct = val * 10 if val <= 10 else val
            elif raw_w in WEIGHT_CHENG:
                weight_pct = WEIGHT_CHENG[raw_w]
    inv["weight_pct"] = weight_pct
    return inv


def food_count(inv):
    return sum(inv.get(k, 0) for k in EDIBLE_FOODS)


def route(a, b):
    if a == b:
        return []
    q = collections.deque([(a, [])])
    seen = {a}
    while q:
        cur, path = q.popleft()
        for d, nxt in EDGES.get(cur, []):
            # 普通补给路线不需要经过北门。
            if nxt == "northgate" and b != "northgate":
                continue
            if nxt not in seen:
                p = path + [(d, nxt)]
                if nxt == b:
                    return p
                seen.add(nxt)
                q.append((nxt, p))
    raise Halt("no_route", "%s -> %s" % (a, b))


def reached_limit(text):
    t = clean(text)
    return bool(re.search(
        r"你(?:已经|已)?(?:无法|不能)再?(?:从这里|通过.*|靠.*)?(?:提高|提升|学到|领悟|进步)|"
        r"你(?:的)?「?(?:基本轻功|读书写字)」?已经(?:达到|到达)(?:了)?(?:上限|极限)|"
        r"这本书(?:已经|对你已经)没有(?:什么)?(?:可学|作用|用处)|"
        r"你已经把这本书.*(?:读完|学会)|"
        r"你已经无法再从.*(?:学到|领悟)",
        t))


class ContinuousTrainer(FundingMixin):
    def __init__(self, bot, directory, max_minutes=720, dodge_target=50,
                 literate_target=101, stop_age=16, character=None,
                 initial_mode="auto", buy_count=15, sleep=time.sleep,
                 clock=time.time, max_stall=8, auto_earn=False, earn_rounds=3,
                 compact_hp=False):
        self.bot = bot
        self.dir = directory
        self.max_minutes = float(max_minutes)
        self.dodge_target = float(dodge_target)
        self.literate_target = float(literate_target)
        self.stop_age = stop_age
        self.character = character.lower() if character else None
        self.mode = "read" if initial_mode == "read" else "climb"
        self.buy_count = buy_count
        self.raw_sleep = sleep
        self.clock = clock
        self.max_stall = max_stall
        self.stopping = False
        self.stop_reason = None
        self.start_time = clock()
        self.level = {"climb": None, "read": None}
        self.iterations = 0
        self.purchases = 0
        self.trips = 0
        self.last_age_check = None
        self.age = None
        self.baseline_potential = None
        self.hp_last = {}
        self.location = None
        self.recoveries = 0
        self.sleeping = False
        self.rest_needed = None
        self.fainted = False
        self.faint_count = 0
        self.rest_count = 0
        self.recovering = False
        self.event_offset = None
        self.last_failure = ""
        self.pending_supply = False
        self.supply_sleeping = False
        self.supply_slept = False
        self.auto_earn = auto_earn
        self.earn_rounds = earn_rounds
        self.funding = False
        self.funding_error = ""
        self.job_url = None
        self.last_raw = ""
        self.funding_password_reader = None
        self.funding_image_fetcher = None
        self.compact_hp = compact_hp
        self.compact_enabled = False
        self.last_full_hp = None

    # ---------- 基础控制 ----------
    def log(self, msg):
        line = "[%s] [%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), self.mode, msg)
        with open(os.path.join(self.dir, LOG), "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def request_stop(self, *_):
        self.stopping = True
        if self.stop_reason is None:
            self.stop_reason = "signal"

    def check(self, interruptible=True):
        if not interruptible:
            return
        if self.stopping:
            raise Halt(self.stop_reason or "signal")
        if os.path.exists(os.path.join(self.dir, STOP)) or os.path.exists(
                os.path.join(self.dir, "free_train.stop")):
            raise Halt("stop_file")
        if self.clock() - self.start_time >= self.max_minutes * 60:
            raise Halt("max_minutes")

    def wait(self, seconds, interruptible=True):
        end = self.clock() + seconds
        while self.clock() < end:
            self.check(interruptible)
            self.raw_sleep(min(1.0, max(0.0, end - self.clock())))
        self.check(interruptible)

    def observe(self, text):
        for line in clean(text).splitlines():
            if DEATH_RE.search(line):
                raise Halt("unsafe_status", line)
            if FAINT_RE.search(line):
                self.fainted = True
                self.rest_needed = "昏倒"
                self.location = None
            elif WEAK_RE.search(line):
                self.rest_needed = self.rest_needed or "身子发虚"

    def scan_passive(self):
        """读取指令间隙到达的服务器消息；底层客户端可能不会把它们放进下一次回复。"""
        if self.event_offset is None:
            return
        path = os.path.join(self.dir, "session.log")
        try:
            with open(path, "rb") as f:
                size = os.fstat(f.fileno()).st_size
                if size < self.event_offset:
                    self.event_offset = 0
                f.seek(self.event_offset)
                data = f.read()
        except FileNotFoundError:
            return
        end = data.rfind(b"\n")
        if end < 0:
            return
        self.event_offset += end + 1
        text = data[:end + 1].decode("utf-8", "replace")
        if self.funding:
            from common.funding import check_funding_text
            check_funding_text(self, text)
        else:
            self.check_verification(text)
            self.observe(text)

    @staticmethod
    def check_verification(text):
        if verification(text):
            raise Halt("verification_required", "游戏要求验证，等待人工处理")

    def send(self, cmd, wait=4.0, interruptible=True):
        if not ALLOWED.fullmatch(cmd):
            raise Halt("forbidden_command", cmd)
        self.check(interruptible)
        self.scan_passive()
        if self.fainted and not self.recovering:
            raise Halt("fainted")
        out = self.bot.send(cmd, wait=wait) or ""
        self.last_raw = out
        t = clean(out)
        self.check_verification(out)
        self.observe(t)
        self.scan_passive()
        if getattr(self.bot, "disconnected", False):
            raise Halt("disconnected")
        if self.fainted and not self.recovering:
            raise Halt("fainted")
        return t

    @classmethod
    def response_text(cls, text):
        """记录失败时的实际回复；过滤公共频道和验证码链接。"""
        lines = []
        for line in clean(text or "").splitlines():
            if line.startswith(("┌", "├", "└", "╭", "╰", "─")):
                continue
            line = re.sub(r"https?://\S+", "[链接已隐藏]", line)
            lines.append(line)
        return " ".join(lines)[:600] if lines else "<空回复>"

    def log_failure(self, action, out, attempt=1):
        detail = self.response_text(out)
        self.last_failure = "%s：%s" % (action, detail)
        self.log("失败 %s（第%d次）回复：%s" % (action, attempt, detail))
        return self.last_failure

    def fail(self, reason, action, out="", attempt=1):
        raise Halt(reason, self.log_failure(action, out, attempt))

    def retry_transient(self, action, out, attempt, interruptible=True):
        """统一退避；明确因疲劳无法行动时，前往客店休息后重试。"""
        detail = self.log_failure(action, out, attempt + 1)
        if FATIGUE_RE.search(clean(out or "")) and not self.supply_sleeping                 and not self.supply_slept:
            self.supply_sleeping = True
            self.supply_slept = True
            previous = self.location
            try:
                self.confirm_location()
                self.sleep_at_inn()
                if previous in EDGES:
                    self.go(previous)
            finally:
                self.supply_sleeping = False
            return detail
        delay = (6 if re.search(r"频繁|刚查看过", out or "") else 3) * (attempt + 1)
        end_wait = min(delay, 20)
        if getattr(self.bot, "asleep", False):
            for _ in range(12):
                self.wait(3, interruptible)
                pulled = self.bot.pull() or ""
                self.check_verification(pulled)
                self.observe(clean(pulled))
                if not getattr(self.bot, "asleep", False):
                    self.sleeping = False
                    break
        else:
            self.wait(end_wait, interruptible)
        return detail

    def save_state(self, status, reason=None):
        d = {
            "status": status, "reason": reason, "pid": os.getpid(),
            "mode": self.mode, "dodge": self.level["climb"],
            "literate": self.level["read"], "age": self.age,
            "location": self.location, "iterations": self.iterations,
            "food": self.hp_last.get("食物"), "water": self.hp_last.get("饮水"),
            "potential": self.hp_last.get("潜能"),
            "purchases": self.purchases, "supply_trips": self.trips,
            "qi": self.hp_last.get("气血"), "qi_max": self.hp_last.get("气血上限"),
            "rests": self.rest_count,
            "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        p = os.path.join(self.dir, STATE)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
        os.replace(tmp, p)

    # ---------- 状态检查 ----------
    def compact_status(self):
        """长格式 hpbrief 提供食物和饮水；上限来自最近一次完整 hp。"""
        if not self.compact_hp:
            return None
        now = self.clock()
        if self.last_full_hp is None or now - self.last_full_hp >= 900:
            return None
        if not self.compact_enabled:
            out = self.send("set hpbrief long", 3)
            if 'hpbrief' not in out or "long" not in out:
                self.log("未能启用长格式 hpbrief，继续使用 hp")
                self.compact_hp = False
                return None
            self.compact_enabled = True
        return self.read_compact_status()

    def read_compact_status(self):
        for attempt in range(2):
            hp = self._read_compact_once()
            if hp is not None:
                return hp
            if attempt == 0:
                self.wait(1)
        return None

    def _read_compact_once(self):
        out = self.send("hpbrief", 4)
        rows = [line.strip() for line in clean(out).splitlines() if line.strip().startswith("#")]
        if len(rows) >= 3:
            for i in range(len(rows) - 3, -1, -1):
                one = re.fullmatch(r"#[^,]+,(-?\d+),(-?\d+),(-?\d+),(-?\d+),(-?\d+)", rows[i])
                two = re.fullmatch(r"#(-?\d+),(-?\d+),(-?\d+),(-?\d+),(-?\d+),(-?\d+)", rows[i + 1])
                three = re.fullmatch(r"#(-?\d+),(-?\d+),(-?\d+),(-?\d+),(-?\d+),(-?\d+)", rows[i + 2])
                if one and two and three:
                    hp = dict(self.hp_last)
                    max_qi, _, qi, max_jing, _, jing = map(int, two.groups())
                    _, _, food, water, _, _ = map(int, three.groups())
                    hp.update({"潜能": int(one.group(1)), "气血": qi, "气血上限": max_qi,
                               "精神": jing, "精神上限": max_jing, "食物": food, "饮水": water})
                    return hp
        return None

    def get_hp(self):
        out = ""
        compact = self.compact_status()
        for attempt in range(5):
            if compact is not None:
                hp = compact
                compact = None
            else:
                out = self.send("hp", 5)
                hp = ft.parse_hp(out)
                if all(k in hp for k in ("食物上限", "饮水上限")):
                    self.last_full_hp = self.clock()
            if all(k in hp for k in ("食物", "饮水", "食物上限", "饮水上限", "潜能")) \
                    and hp["食物上限"] > 0 and hp["饮水上限"] > 0:
                self.hp_last = hp
                pot = hp["潜能"]
                if self.baseline_potential is None:
                    self.baseline_potential = pot
                elif pot < self.baseline_potential:
                    raise Halt("potential_decreased", "%s -> %s" % (self.baseline_potential, pot))
                else:
                    self.baseline_potential = pot
                state = hp.get("状态", "")
                if any(k in state for k in ("死亡", "战斗")):
                    raise Halt("unsafe_status", state)
                if hp.get("气血", 1) <= 0 or "昏迷" in state:
                    self.fainted = True
                    self.rest_needed = "昏倒"
                    self.location = None
                    raise Halt("fainted")
                return hp
            if attempt < 4:
                if self.compact_hp and re.search(r"频繁|刚查看过", out or "") \
                        and self.last_full_hp is not None:
                    if not self.compact_enabled:
                        setup = self.send("set hpbrief long", 3)
                        self.compact_enabled = "hpbrief" in setup and "long" in setup
                    if self.compact_enabled:
                        compact = self.read_compact_status()
                        if compact is not None:
                            continue
                self.retry_transient("hp", out, attempt)
        self.fail("hp_unavailable", "hp", out, 5)

    def skills(self):
        for attempt in range(3):
            out = self.send("skills", 6)
            a = ft.parse_skill(out, "dodge")
            b = ft.parse_skill(out, "literate")
            if a is not None:
                self.level["climb"] = a
            if b is not None:
                self.level["read"] = b
            if a is not None and b is not None:
                return self.level
            self.log_failure("skills", out, attempt + 1)
            self.wait(4)
        raise Halt("skills_unavailable", self.last_failure)

    def check_age(self, force=False):
        now = self.clock()
        if not force and self.last_age_check is not None and now - self.last_age_check < 180:
            return
        for attempt in range(3):
            out = self.send("score", 5)
            age = parse_age(out)
            if age is not None:
                self.age = age
                self.last_age_check = now
                if self.character and self.character not in out.lower():
                    raise Halt("wrong_character")
                m = re.search(r"门派：\s*([^\s]+(?:\s+[^\s│]+)?)", out)
                if self.character and (not m or "护道" not in m.group(1)):
                    raise Halt("protection_missing")
                if self.stop_age is not None and age >= self.stop_age:
                    raise Halt("age_reached", "角色已满 %d 岁，停止练功以交给药浴任务" % age)
                return
            self.log_failure("score", out, attempt + 1)
            self.wait(3)
        raise Halt("age_unavailable", self.last_failure)

    # ---------- 移动 ----------
    def look_location(self, interruptible=True):
        last = ""
        # 昏倒或回复延迟时只重复读取；未确认位置前不移动。
        for attempt in range(7):
            if attempt:
                self.wait(5, interruptible)
            last = self.send("look", 4, interruptible=interruptible)
            k = identify(last)
            if k:
                self.location = k
                return k, last
            if room_title(last) == "三秦客栈":
                self.location = None
                return None, last
            self.log_failure("look 位置识别", last, attempt + 1)
        self.location = None
        return None, last

    def move(self, d, dest, interruptible=True):
        origin = self.location
        out = ""
        looked = ""
        for attempt in range(4):
            out = self.send(d, 4, interruptible=interruptible)
            k = identify(out)
            if k == dest:
                self.location = dest
                return
            # 简略移动信息只显示房间名；已知起点和方向时，唯一房间名可确认到达。
            title = room_title(out)
            unique = dest in ("square", "restaurant", "inn", "inn2", "bed", "bank", "tea")
            if k is None and origin in EDGES and (d, dest) in EDGES[origin] \
                    and unique and title == ROOM_NAMES[dest] \
                    and not TRANSIENT_RE.search(out):
                # 仅接受完全没有描述的简略回复；若有其他描述，仍用 look 核对。
                lines = clean(out).splitlines()
                idx = next((i for i in range(len(lines) - 1, -1, -1) if ROOM_TITLE_RE.match(lines[i])), None)
                following = lines[idx + 1:] if idx is not None else []
                brief = all(
                    re.search(r"\([A-Za-z][A-Za-z0-9 _-]*\)", line)
                    or re.search(r"\(users\)|离开。|走了过来。|进来了。", line)
                    or line == ">"
                    for line in following)
                if brief:
                    self.location = dest
                    self.log("移动 %s -%s-> %s 成功（简略房间信息）" % (origin, d, dest))
                    return
            k, looked = self.look_location(interruptible=interruptible)
            if k == dest:
                self.location = dest
                self.log("移动 %s -%s-> %s 成功（look 已确认）" % (origin, d, dest))
                return
            detail = self.log_failure("移动 %s -%s-> %s" % (origin, d, dest), out, attempt + 1)
            if k == origin and origin is not None and (
                    TRANSIENT_RE.search(out) or TRANSIENT_RE.search(looked) or not out.strip()):
                if attempt < 3:
                    self.retry_transient("重试移动 " + d, out or looked, attempt, interruptible)
                    # 等待期间位置仍须重新确认，防止重复移动。
                    k, looked = self.look_location(interruptible=interruptible)
                    if k == dest:
                        self.location = dest
                        return
                    if k == origin:
                        continue
            self.location = k
            raise Halt("navigation_failed", "%s -%s-> %s，实际位置 %s；%s；look：%s" %
                       (origin, d, dest, k or room_title(out) or "未知",
                        detail, self.response_text(looked)))
        raise Halt("navigation_failed", "多次无法移动到 %s；回复：%s；look：%s" %
                   (dest, self.response_text(out), self.response_text(looked)))

    def go(self, dest, interruptible=True):
        for attempt in range(3):
            actual, text = self.look_location(interruptible)
            if actual is None:
                if room_title(text) == "三秦客栈":
                    self.return_from_changan()
                    actual = self.location
                else:
                    self.fail("unknown_location", "look", text, attempt + 1)
            self.location = actual
            try:
                for d, nxt in route(actual, dest):
                    self.move(d, nxt, interruptible=interruptible)
                return
            except Halt as e:
                # 仅在确认处于已知安全房间时重新规划，未知地点不盲目移动。
                if e.reason != "navigation_failed" or self.location not in EDGES or attempt == 2:
                    raise
                self.log("寻路失败，确认位置后重试：%s" % e)
                self.wait(3, interruptible)

    def return_from_changan(self):
        self.log("检测到长安三秦客栈，沿已验证路线返回扬州")
        for d, expected in SANQIN_ROUTE:
            out = self.send(d, 4)
            actual = room_title(out)
            if actual != expected:
                out = self.send("look", 4)
                actual = room_title(out)
            if actual != expected:
                raise Halt("navigation_failed", "长安 %s 预期 %s，实际 %s" % (d, expected, actual))
        self.send("gu yangzhou", 5)
        self.send("qu yangzhou", 5)
        for i in range(20):
            self.wait(3)
            out = self.send("look", 4)
            if identify(out) == "station":
                self.location = "station"
                break
            if i >= 8 or "到达了目的地" in out:
                out = self.send("xia", 4)
                if identify(out) == "station":
                    self.location = "station"
                    break
                if self.look_location()[0] == "station":
                    break
        else:
            raise Halt("navigation_failed", "马车未能到达扬州")
        self.go("square")

    def inv(self):
        out = ""
        for attempt in range(4):
            out = self.send("i", 5)
            try:
                return inventory(out)
            except Halt:
                if attempt < 3:
                    self.retry_transient("i", out, attempt)
        self.fail("inventory_unavailable", "i", out, 4)

    # ---------- 补给 ----------
    def drop_empty_bones(self, inv=None):
        """清理吃剩的空骨头(Bone)，按实际背包确认丢弃结果。"""
        if inv is None:
            inv = self.inv()
        initial = inv.get("bone", 0)
        failures = 0
        for _ in range(min(initial, 50)):
            if inv.get("bone", 0) <= 0:
                break
            out = self.send("drop bone", 3)
            if "你丢下" in out and not TRANSIENT_RE.search(out):
                inv["bone"] -= 1
                continue
            failures += 1
            self.log_failure("drop bone", out, failures)
            inv = self.inv()
            if inv.get("bone", 0) <= 0:
                break
            if failures >= 3:
                break
            self.retry_transient("drop bone 重试", out, failures - 1)
        if initial:
            inv = self.inv()
            self.log("清理空骨头 原有=%d 剩余bone=%d" % (initial, inv.get("bone", 0)))
        return inv

    def purchase_item(self, item, inv):
        """购买前已确认位置；购买结果不明时用背包核对，避免重复扣款。"""
        cmd = "buy " + item
        key = item
        price = 30 if item == "jitui" else 20
        name = "鸡腿" if item == "jitui" else "酒袋"
        last = ""
        for attempt in range(4):
            if self.location != "restaurant":
                self.go("restaurant")
            before = inv.get(key, 0)
            before_money = inv["money"]
            last = self.send(cmd, 4)
            if "买下" in last and name in last:
                inv[key] = before + 1
                inv["money"] = max(0, before_money - price)
                if item == "jitui":
                    self.purchases += 1
                return inv, "bought"

            self.log_failure(cmd, last, attempt + 1)
            self.wait(2)
            after = self.inv()
            diff = after.get(key, 0) - before
            if diff > 0:
                if item == "jitui":
                    self.purchases += diff
                return after, "bought"
            inv = after
            if after["money"] < before_money:
                # 金额已变化但物品数量未确认，再读一次，避免重复购买。
                self.wait(3)
                inv = self.inv()
                diff = inv.get(key, 0) - before
                if diff > 0:
                    if item == "jitui":
                        self.purchases += diff
                    return inv, "bought"
                self.log_failure(cmd + " 金额变化但未确认物品", last, attempt + 1)
                return inv, "uncertain"
            if any(x in last for x in ("拿不动", "太重", "拿不下", "超重", "负重")):
                return inv, "weight"
            insufficient = any(x in last for x in ("钱不够", "钱不足", "没钱", "没有足够的钱", "不够钱"))
            if insufficient:
                return inv, "money"
            transient = bool(TRANSIENT_RE.search(last)) or not last.strip()
            # 店家暂时无回复也有限重试；永久错误保留日志并停止购买。
            if not transient and any(x in last for x in ("卖完", "售罄", "没有货")):
                transient = True
            if not transient or attempt == 3:
                return inv, "failed"
            self.retry_transient(cmd + " 重试", last, attempt)
            inv = self.inv()
            diff = inv.get(key, 0) - before
            if diff > 0:
                if item == "jitui":
                    self.purchases += diff
                return inv, "bought"
            self.last_purchase_reply = last
        return inv, "failed"

    def buy_food(self, need_container=False):
        inv = self.drop_empty_bones(self.inv())
        min_needed = 30 + (20 if need_container else 0)
        desired_money = 30 * self.buy_count + (20 if need_container else 0)
        if inv["money"] < desired_money:
            try:
                if self.auto_earn:
                    # 总资金够买少量食物及一次住宿时使用余款，否则去抄经储备。
                    threshold = min(desired_money, max(min_needed, 200))
                    inv = self.ensure_money(desired_money, minimum=threshold)
                else:
                    inv = self.ensure_money(desired_money)
            except Halt as e:
                if e.reason != "no_money":
                    raise
                inv = self.inv()
                if inv["money"] < min_needed:
                    raise
                self.log("钱庄未能取满预计金额，使用现有现金购买：%s" % e.detail)
        self.trips += 1
        self.log("前往醉仙楼购买食物，现金=%d铜" % inv["money"])
        self.go("restaurant")
        if need_container:
            inv = self.inv()
            if inv["money"] < 20:
                inv = self.ensure_money(min_needed, withdraw_silver=2)
                self.go("restaurant")
            inv, result = self.purchase_item("jiudai", inv)
            if result != "bought":
                self.fail("purchase_failed", "buy jiudai", self.last_failure)
        inv = self.inv()
        max_buy = self.buy_count
        weight = inv.get("weight_pct")
        if weight is not None:
            if weight >= 80:
                max_buy = min(max_buy, 3)
            elif weight >= 65:
                max_buy = min(max_buy, 6)
        count = min(max_buy, inv["money"] // 30)
        if count <= 0:
            inv = self.ensure_money(30, withdraw_silver=2)
            self.go("restaurant")
            count = min(max_buy, inv["money"] // 30)
        bought = 0
        withdrew = False
        for _ in range(count):
            if inv["money"] < 30:
                if withdrew:
                    break
                withdrew = True
                try:
                    inv = self.ensure_money(30, withdraw_silver=2)
                except Halt as e:
                    if e.reason != "no_money" or food_count(inv) == 0:
                        raise
                    self.log("现金不足，保留已购食物：%s" % e.detail)
                    break
                self.go("restaurant")
            before = food_count(inv)
            inv, result = self.purchase_item("jitui", inv)
            bought += max(0, food_count(inv) - before)
            if result == "bought":
                continue
            if result == "money" and not withdrew:
                withdrew = True
                inv = self.ensure_money(30, withdraw_silver=2)
                self.go("restaurant")
                before = food_count(inv)
                inv, result = self.purchase_item("jitui", inv)
                bought += max(0, food_count(inv) - before)
                if result == "bought":
                    continue
            self.log("停止继续购买 reason=%s：%s" % (result, self.last_failure))
            break
        inv = self.inv()
        self.log("购买完成 bought=%d 剩余食物=%d 现金=%d铜" %
                 (bought, food_count(inv), inv["money"]))
        failed_detail = self.last_failure
        # 购买完成先回广场；若在读书，后续再进入客店。
        self.go("square")
        if food_count(inv) == 0:
            self.fail("purchase_failed", "购买后背包仍无食物", failed_detail or "<空回复>")
        return inv

    @staticmethod
    def short(text):
        cleaned = [l.strip() for l in clean(text).splitlines() if l.strip()]
        picked = [l for l in cleaned
                  if l.startswith(("你", "什么", "这里", "系统", "啃", "店小二", "钱眼开"))]
        if picked:
            return " ".join(picked)[:160]
        fallback = [l for l in cleaned if not l.startswith((">", "┌", "├", "│", "└", "╭", "╰", "─"))]
        return " ".join(fallback)[:160]

    def refill_water(self):
        inv = self.inv()
        if not inv["jiudai"] and not inv["pot"]:
            self.buy_food(need_container=True)
            inv = self.inv()
        self.trips += 1
        self.log("前往春来茶馆补清水")
        last = ""
        for attempt in range(4):
            self.go("tea")
            last = self.send("fillall", 4)
            inv = self.inv()
            states = [self.container_state(c, inv) for c in ("jiudai", "pot") if inv.get(c)]
            if "water" in states:
                # 茶馆内直接喝茶，装好的清水留作随身备用。
                hp = self.get_hp()
                failures = 0
                for _ in range(8):
                    if hp["饮水"] >= hp["饮水上限"] * 0.9:
                        break
                    container = next((c for c in ("jiudai", "pot")
                                      if self.container_state(c, inv) == "water"), None)
                    out = self.send("drink", 4)
                    new = self.get_hp()
                    if new["饮水"] <= hp["饮水"]:
                        failures += 1
                        self.log_failure("drink", out, failures)
                        if any(x in out for x in ("喝饱", "喝太多", "太饱", "喝不下")):
                            hp = new
                            break
                        if failures >= 4:
                            hp = new
                            break
                        if TRANSIENT_RE.search(out):
                            self.retry_transient("drink 重试", out, failures - 1)
                            self.go("tea")
                        elif container:
                            out2 = self.send("drink " + container, 4)
                            new = self.get_hp()
                            if new["饮水"] <= hp["饮水"]:
                                self.log_failure("drink " + container, out2, failures)
                        else:
                            self.wait(3)
                    hp = new
                # 补用过随身容器时再装一次，保证离开时容器有水。
                if any(self.container_state(c, inv) != "water"
                       for c in ("jiudai", "pot") if inv.get(c)):
                    refill = self.send("fillall", 4)
                    states = [self.container_state(c, inv)
                              for c in ("jiudai", "pot") if inv.get(c)]
                    if "water" not in states:
                        last = refill
                        self.retry_transient("fillall", refill, attempt)
                        continue
                if hp["饮水"] < hp["饮水上限"] * 0.45:
                    self.fail("water_low", "茶馆饮水后仍不足", self.last_failure or str(hp["饮水"]))
                self.log("清水补充完成 water=%s/%s" % (hp["饮水"], hp["饮水上限"]))
                self.go("square")
                return
            last_state = last
            self.log_failure("fillall", last_state, attempt + 1)
            if attempt < 3:
                self.retry_transient("fillall 重试", last_state, attempt)
        self.fail("water_refill_failed", "fillall", last, 4)

    def container_state(self, c, inv=None):
        if inv is None:
            inv = self.inv()
        if not inv.get(c):
            return "missing"
        out = ""
        for attempt in range(4):
            out = self.send("look " + c, 4)
            contents = "\n".join(l for l in out.splitlines() if "里面" in l)
            if re.search(r"(清水|茶水|温泉水)", contents):
                return "water"
            if re.search(r"(米酒|水酒|酒)", contents):
                return "alcohol"
            if re.search(r"空的|空空|是空|已经空|没有(?:装|水)|什么也没有|什么都没有", out):
                return "empty"
            # 空容器的完整描述可能没有「里面」这一行。
            name = "Jiudai" if c == "jiudai" else "Pot"
            if name.lower() in out.lower() and "大致看来" in out and not contents \
                    and not TRANSIENT_RE.search(out):
                return "empty"
            self.log_failure("look " + c, out, attempt + 1)
            if any(x in out for x in ("你身上没有", "这里没有")):
                return "missing"
            if attempt < 3:
                self.retry_transient("look " + c + " 重试", out, attempt)
        self.fail("container_unavailable", "look " + c, out, 4)

    def supply_food(self, hp):
        inv = self.drop_empty_bones(self.inv())
        purchases = 0
        failures = 0
        missing = 0
        for _ in range(40):
            if hp["食物"] >= hp["食物上限"] * 0.90:
                break
            food = next((k for k in EDIBLE_FOODS if inv.get(k, 0) > 0), None)
            if food is None or missing >= 2:
                if purchases >= 1 and food is None:
                    self.log_failure("进食", "购买后仍无可用食物；" + self.last_failure, failures + 1)
                    break
                if purchases >= 2:
                    break
                inv = self.buy_food()
                purchases += 1
                missing = 0
                hp = self.get_hp()
                continue
            out = self.send("eat " + food, 4)
            new = self.get_hp()
            if new["食物"] > hp["食物"]:
                hp = new
                failures = 0
                missing = 0
                if "吃得干干净净" in out or "没有" in out or TRANSIENT_RE.search(out):
                    inv = self.drop_empty_bones(self.inv())
                continue

            failures += 1
            self.log_failure("eat " + food, out, failures)
            hp = new
            if any(x in out for x in ("太饱", "吃不下", "吃饱了", "已经饱")):
                break
            # 状态可能延迟；先刷新，避免把已成功的进食再次执行。
            if not out.strip() or "咬了几口" in out or "吃得干干净净" in out:
                self.wait(3)
                refreshed = self.get_hp()
                if refreshed["食物"] > hp["食物"]:
                    hp = refreshed
                    failures = 0
                    inv = self.drop_empty_bones(self.inv())
                    continue
            if "你身上没有" in out or "啃" in out or "没什么好吃" in out:
                missing += 1
            if failures >= 4:
                break
            if failures < 4 and (TRANSIENT_RE.search(out) or out.strip()):
                self.retry_transient("eat " + food + " 重试", out, failures - 1)
            inv = self.drop_empty_bones(self.inv())
        if inv.get("bone", 0) > 0:
            self.drop_empty_bones(inv)
        return hp

    def supply_water(self, hp):
        inv = self.inv()
        refilled = False
        failures = 0
        for _ in range(30):
            if hp["饮水"] >= hp["饮水上限"] * 0.90:
                break
            container = next((c for c in ("jiudai", "pot")
                              if self.container_state(c, inv) == "water"), None)
            if container is None:
                if refilled:
                    self.log_failure("饮水", self.last_failure or "补充清水后仍无可用容器", failures + 1)
                    break
                self.refill_water()
                refilled = True
                hp = self.get_hp()
                inv = self.inv()
                continue
            out = self.send("drink " + container, 4)
            new = self.get_hp()
            if new["饮水"] > hp["饮水"]:
                hp = new
                failures = 0
                continue
            hp = new
            failures += 1
            self.log_failure("drink " + container, out, failures)
            if any(x in out for x in ("喝饱", "喝太多", "太饱", "喝不下")):
                break
            if failures >= 4:
                break
            self.retry_transient("drink " + container + " 重试", out, failures - 1)
            inv = self.inv()
            # 容器未空但当前容器无法饮用，尝试另一个容器。
            if failures >= 2:
                other = "pot" if container == "jiudai" else "jiudai"
                if self.container_state(other, inv) == "water":
                    other_out = self.send("drink " + other, 4)
                    new = self.get_hp()
                    if new["饮水"] <= hp["饮水"]:
                        self.log_failure("drink " + other, other_out, failures)
                    hp = new
        return hp

    def maintain(self, force=False, stock=False):
        """统一补给入口。任一项补给消耗时间后，重新核对另一项。"""
        self.supply_slept = False
        trips_before = self.trips
        for attempt in range(2):
            try:
                hp = self.get_hp()
                initial = True
                did_supply = False
                for cycle in range(3):
                    if hp["食物"] < hp["食物上限"] * 0.55 or (force and initial):
                        hp = self.supply_food(hp)
                        did_supply = True
                    if hp["饮水"] < hp["饮水上限"] * 0.55 or (force and initial):
                        hp = self.supply_water(hp)
                        did_supply = True
                    initial = False

                    # 食物吃完或切换读书模式时提前备货，后续仍可直接补给。
                    if stock or did_supply:
                        inv = self.drop_empty_bones(self.inv())
                        if food_count(inv) == 0:
                            self.log("随身已无新鲜食物，提前购买备用食物")
                            self.buy_food()
                            did_supply = True
                            hp = self.get_hp()
                        stock = False

                    # 使用各补给步骤最后一次读取的状态，避免连续重复查询 hp。
                    food_low = hp["食物"] < hp["食物上限"] * 0.55
                    water_low = hp["饮水"] < hp["饮水上限"] * 0.55
                    if not food_low and not water_low:
                        break
                    self.log("补给后复查仍不足，第%d次：食物=%s/%s 饮水=%s/%s；最近失败：%s" %
                             (cycle + 1, hp["食物"], hp["食物上限"],
                              hp["饮水"], hp["饮水上限"], self.last_failure or "无"))
                    # 饮水已达到可继续练功的下限，且本轮已尝试补水，不因少量饮水差异反复补给。
                    if not food_low and hp["饮水"] >= hp["饮水上限"] * 0.45 and cycle >= 1:
                        break

                if hp["食物"] < hp["食物上限"] * 0.55:
                    self.fail("food_low", "食物=%s/%s" % (hp["食物"], hp["食物上限"]),
                              self.last_failure or "多次补给后食物仍不足")
                if hp["饮水"] < hp["饮水上限"] * 0.45:
                    self.fail("water_low", "饮水=%s/%s" % (hp["饮水"], hp["饮水上限"]),
                              self.last_failure or "多次补给后饮水仍不足")

                if self.trips != trips_before:
                    desired = "bed" if self.mode == "read" and not self.recovering else "square"
                    if desired == "bed" and self.location != "bed":
                        self.training_location()
                    elif desired == "square" and self.location != "square":
                        self.go("square")
                    # 返回途中仍会消耗食物和饮水。
                    hp = self.get_hp()
                    if hp["食物"] < hp["食物上限"] * 0.55:
                        self.log("返回后食物低于阈值，继续进食")
                        hp = self.supply_food(hp)
                    if hp["饮水"] < hp["饮水上限"] * 0.55:
                        hp = self.supply_water(hp)
                    if desired == "bed" and self.location != "bed":
                        self.training_location()
                    if hp["食物"] < hp["食物上限"] * 0.55:
                        self.fail("food_low", "返回后食物", self.last_failure or str(hp["食物"]))
                    if hp["饮水"] < hp["饮水上限"] * 0.45:
                        self.fail("water_low", "返回后饮水", self.last_failure or str(hp["饮水"]))
                return hp
            except Halt as e:
                recoverable = ("hp_unavailable", "inventory_unavailable", "container_unavailable")
                self.log("补给中断 reason=%s detail=%s" % (e.reason, e.detail))
                if e.reason not in recoverable or attempt == 1:
                    raise
                self.log("补给遇到临时读取失败，等待后重新检查食物和饮水")
                self.wait(10)

    # ---------- 体能恢复 ----------
    def read_vitals(self, allow_missing=False):
        for attempt in range(1 if allow_missing else 3):
            if attempt:
                self.wait(3)
            out = self.send("hpbrief", 4)
            rows = [l for l in clean(out).splitlines() if l.startswith("#")]
            for i in range(len(rows) - 1, 0, -1):
                m = re.fullmatch(r"#(-?\d+),(-?\d+),(-?\d+),(-?\d+),(-?\d+),(-?\d+)", rows[i])
                first = re.fullmatch(r"#[^,]+,(-?\d+),.*", rows[i - 1])
                if m and first:
                    max_qi, eff_qi, qi, max_jing, eff_jing, jing = map(int, m.groups())
                    if max_qi <= 0 or max_jing <= 0:
                        continue
                    pot = int(first.group(1))
                    if self.baseline_potential is not None and pot < self.baseline_potential:
                        raise Halt("potential_decreased", "%s -> %s" % (self.baseline_potential, pot))
                    self.baseline_potential = pot
                    self.hp_last.update({"气血": qi, "气血上限": max_qi,
                                         "精神": jing, "精神上限": max_jing, "潜能": pot})
                    return self.hp_last, eff_qi
            self.log_failure("hpbrief", out, attempt + 1)
            if allow_missing:
                return None
        raise Halt("hp_unavailable", "无法读取气血，停止练功；回复：" + self.response_text(out))

    @staticmethod
    def low_vitals(hp):
        return (hp["气血"] <= hp["气血上限"] * REST_BELOW or
                hp["精神"] <= hp["精神上限"] * REST_BELOW)

    def check_vitals(self):
        self.scan_passive()
        v, _ = self.read_vitals()
        if v["气血"] <= 0 or v["精神"] < 0:
            self.fainted = True
            self.rest_needed = "昏倒"
        if self.fainted or self.rest_needed or self.low_vitals(v):
            self.rest_recover(self.rest_needed or "气血或精神偏低")
            return True
        return False

    def confirm_location(self):
        actual, text = self.look_location()
        if actual is None:
            if room_title(text) == "三秦客栈":
                self.return_from_changan()
                actual, text = self.look_location()
            if actual is None:
                self.location = None
                raise Halt("unknown_location", room_title(text) or "未知")
        self.location = actual
        hp = self.get_hp()
        return hp

    def rest_recover(self, why):
        fainted = self.fainted
        self.rest_count += 1
        self.fainted = False
        self.rest_needed = None
        if fainted:
            self.faint_count += 1
            if self.faint_count > 2:
                raise Halt("repeated_faint", "多次昏倒，停止练功")
        self.log("开始休息恢复：%s 气血=%s/%s 精神=%s/%s" % (
            why, self.hp_last.get("气血"), self.hp_last.get("气血上限"),
            self.hp_last.get("精神"), self.hp_last.get("精神上限")))
        self.recovering = True
        try:
            start = self.clock()
            slept = False
            sleep_start = None
            supplied = False
            if fainted:
                self.wait(20)
            elif why in ("身子发虚",):
                self.wait(15)
            while True:
                self.check()
                self.scan_passive()
                if self.fainted:
                    self.fainted = False
                    self.faint_count += 1
                    if self.faint_count > 2:
                        raise Halt("repeated_faint", "多次昏倒，停止练功")
                    self.wait(20)
                result = self.read_vitals(allow_missing=True)
                if result is not None:
                    v, eff = result
                    # 只在最大气血受损且气血已补到有效上限、仍高于休息阈值时放宽目标。
                    qi_goal = v["气血上限"] * REST_UNTIL
                    if 0 < eff < qi_goal and eff > v["气血上限"] * 0.75:
                        qi_goal = eff
                    recovered = (v["气血"] >= qi_goal and
                                 v["精神"] >= v["精神上限"] * REST_UNTIL)
                    if recovered and not self.fainted:
                        break
                self.save_state("running")
                elapsed = self.clock() - start
                if elapsed >= 60 and not supplied and result is not None and result[0]["气血"] > 0:
                    supplied = True
                    hp = self.get_hp()
                    if hp["食物"] < hp["食物上限"] * 0.55 or hp["饮水"] < hp["饮水上限"] * 0.55:
                        actual, text = self.look_location()
                        if actual is None:
                            raise Halt("unknown_location", room_title(text) or "未知")
                        self.maintain()
                        continue
                if (elapsed >= 180 and not slept and result is not None
                        and result[0]["气血"] > 0):
                    # 自然恢复不足时，只有确认处于已知安全地点才去客店睡觉。
                    slept = True
                    self.fainted = False
                    actual, text = self.look_location()
                    if actual is None:
                        raise Halt("unknown_location", room_title(text) or "未知")
                    self.get_hp()
                    self.log("自然恢复较慢，前往客店睡觉")
                    try:
                        self.sleep_at_inn()
                    except Halt as e:
                        if e.reason != "no_money":
                            raise
                        self.log("钱不足，继续原地休息")
                        sleep_start = self.clock()
                    else:
                        start = self.clock()
                        continue
                if elapsed >= 300 or (slept and sleep_start is None and elapsed >= 180):
                    raise Halt("recovery_timeout", "休息后气血或精神仍未恢复")
                self.check_age()
                self.wait(15 if result is not None else 5)
        finally:
            self.recovering = False

        self.rest_needed = None
        self.location = None
        self.confirm_location()
        desired = "bed" if self.mode == "read" and self.location == "bed" else "square"
        if self.location != desired:
            self.go(desired)
        self.log("休息恢复完成 气血=%s/%s 精神=%s/%s location=%s" % (
            self.hp_last.get("气血"), self.hp_last.get("气血上限"),
            self.hp_last.get("精神"), self.hp_last.get("精神上限"), self.location))

    # ---------- 休息 ----------
    def sleep_at_inn(self):
        inn = self.location in ("bed",)
        if not inn:
            if self.location not in ("inn2",):
                self.ensure_money(200)
            self.go("bed")
        for attempt in range(3):
            out = self.send("sleep", 5)
            st = ft.classify_sleep(out)
            if "醒来" in out:
                self.log("睡觉完成")
                return
            if st == "no_bed":
                raise Halt("no_bed")
            if st == "asleep" or "梦乡" in out or getattr(self.bot, "asleep", False):
                self.sleeping = True
                end = self.clock() + 150
                while self.clock() < end:
                    self.raw_sleep(2)
                    raw_pulled = self.bot.pull() or ""
                    pulled = clean(raw_pulled)
                    self.check_verification(raw_pulled)
                    self.scan_passive()
                    self.observe(pulled)
                    if "醒来" in pulled:
                        self.sleeping = False
                        self.log("睡觉完成")
                        return
                    if self.fainted and not self.recovering:
                        self.sleeping = False
                        raise Halt("fainted")
                raise Halt("sleep_timeout")
            self.log("暂未睡着：%s" % self.short(out))
            self.wait(10)
        raise Halt("sleep_failed")

    # ---------- 练功 ----------
    def choose_mode(self):
        if self.mode == "climb" and self.level["climb"] is not None \
                and self.level["climb"] >= self.dodge_target:
            self.switch_read("target_reached")
        if self.mode == "read" and self.level["read"] is not None \
                and self.level["read"] >= self.literate_target:
            raise Halt("all_targets_reached")

    def switch_read(self, why):
        self.log("切换到免费阅读《说文解字》，原因=%s dodge=%s" % (why, self.level["climb"]))
        self.mode = "read"
        self.pending_supply = True
        inv = self.inv()
        if not inv["shu"]:
            raise Halt("no_book", "背包中没有说文解字")

    def training_location(self):
        # 读书时留在客店里间，可连续睡觉和阅读，减少重复住宿费用。
        desired = "bed" if self.mode == "read" else "square"
        if desired == "bed" and self.location != "bed":
            if self.location != "inn2":
                self.ensure_money(200)
            self.go("bed")
        if desired == "square" and self.location != "square":
            self.go("square")

    def run(self):
        self.start_time = self.clock()
        reason = "unknown"
        detail = ""
        stall = 0
        failed_replies = 0
        last_maintenance = -1e9
        last_log = self.clock()
        progress_at = self.clock()
        try:
            try:
                self.event_offset = os.path.getsize(os.path.join(self.dir, "session.log"))
            except FileNotFoundError:
                self.event_offset = None
            self.log("start max_minutes=%g dodge_target=%g literate_target=%g stop_age=%s" %
                     (self.max_minutes, self.dodge_target, self.literate_target, self.stop_age))
            while True:
                try:
                    self.check()
                    self.scan_passive()
                    if self.fainted:
                        raise Halt("fainted")
                    self.check_age(force=self.last_age_check is None)
                    if self.level["climb"] is None:
                        # 首次及重连后重新确认位置。
                        actual, text = self.look_location()
                        self.location = actual
                        if actual is None:
                            if room_title(text) == "三秦客栈":
                                self.return_from_changan()
                            else:
                                raise Halt("unknown_location", room_title(text) or "未知")
                        self.skills()
                    self.choose_mode()

                    if self.check_vitals():
                        last_maintenance = -1e9
                        progress_at = self.clock()

                    if self.pending_supply:
                        self.log("切换读书模式，进入客店前检查食物和饮水")
                        self.maintain(stock=True)
                        self.pending_supply = False
                        last_maintenance = self.clock()
                    elif self.clock() - last_maintenance >= 45:
                        self.maintain()
                        last_maintenance = self.clock()
                    self.training_location()

                    # 补给可能改变位置；每次训练前确保仍在对应训练地点。
                    expected = "bed" if self.mode == "read" else "square"
                    if self.location != expected:
                        self.confirm_location()
                        self.training_location()
                        if self.location != expected:
                            actual, text = self.look_location()
                            if actual != expected:
                                raise Halt("unknown_location" if actual is None else "navigation_failed",
                                           room_title(text) or self.location or "未知")

                    before = self.level[self.mode]
                    mode = self.mode
                    if mode == "climb":
                        out = self.send("climb tree", 4)
                        status = ft.classify_climb(out)
                    else:
                        out = self.send("du shu for 8", 8)
                        # 混合回复中已有阅读成功时计为成功，下一轮再睡。
                        if "研读了" in out or "进步了" in out:
                            status = "ok"
                        else:
                            status = ft.classify_read(out)
                    self.iterations += 1
                    if re.search(r"你(?:现在)?(?:觉得)?(?:很饿|肚子饿|肚子好饿|饿了|太饿|口渴|很渴|太渴)", out):
                        self.log_failure("练功时需要补给", out)
                        last_maintenance = -1e9

                    if self.rest_needed:
                        self.rest_recover(self.rest_needed)
                        last_maintenance = -1e9
                        progress_at = self.clock()
                        failed_replies = 0
                        self.skills()
                        self.save_state("running")
                        continue

                    if reached_limit(out):
                        self.skills()
                        if mode == "climb":
                            self.switch_read("free_limit")
                            stall = failed_replies = 0
                            progress_at = self.clock()
                            continue
                        raise Halt("reading_limit", self.short(out))

                    tired = status == "tired" or "过于疲倦" in out or "极度疲倦" in self.hp_last.get("状态", "")
                    if mode == "read" and "过于疲倦" in out:
                        # 部分研读后仍可再试；由游戏下一次回复决定是否需要睡觉。
                        tired = status != "ok"

                    if status in ("illiterate", "bad_format", "no_book"):
                        raise Halt(status)
                    if mode == "read" and status == "no_read_here":
                        raise Halt("no_read_here", self.location or "")

                    if tired:
                        self.log("角色疲倦，前往客店里间睡觉：%s" % self.hp_last.get("状态", ""))
                        self.sleep_at_inn()
                        # 重新读取睡眠后的状态，避免沿用睡前的「极度疲倦」而反复付费住宿。
                        if self.compact_hp:
                            self.hp_last["状态"] = self.hp_last.get("状态", "").replace("极度疲倦", "").strip("、 ")
                            if not self.hp_last["状态"]:
                                self.hp_last["状态"] = "健康"
                        self.get_hp()
                        last_maintenance = -1e9
                        progress_at = self.clock()
                    elif status in ("other", "no_tree", "no_progress", "fullme"):
                        failed_replies += 1
                        self.log("未识别或不成功的练功回复(%d)：%s" % (failed_replies, self.short(out)))
                        if failed_replies >= 4:
                            self.skills()
                            raise Halt("repeated_failure", self.short(out))
                        self.wait(3 * failed_replies)
                        actual, _ = self.look_location()
                        self.location = actual
                        if actual is None:
                            raise Halt("unknown_location")
                    elif status == "busy":
                        self.wait(3)
                    else:
                        failed_replies = 0

                    # 整级提升、若干次循环或接近目标时复查技能。
                    near = before is not None and (
                        (mode == "climb" and before >= self.dodge_target - 0.3) or
                        (mode == "read" and before >= self.literate_target - 0.3))
                    if (self.iterations % 3 == 0 or "进步了" in out or near or status != "ok"):
                        self.skills()
                        after = self.level[mode]
                        if before is not None and after is not None and after > before:
                            stall = 0
                            progress_at = self.clock()
                        elif mode == "read" and status == "ok":
                            # 低级读书写字的面板增长较慢，成功阅读也算有进展。
                            progress_at = self.clock()
                        elif not tired:
                            stall += 1
                    elif status == "ok" and mode == "read":
                        progress_at = self.clock()

                    self.choose_mode()
                    if self.mode != mode:
                        stall = failed_replies = 0
                        progress_at = self.clock()

                    if stall >= self.max_stall or self.clock() - progress_at > 600:
                        self.skills()
                        raise Halt("no_progress", "连续练功没有可确认的进展 level=%s" % self.level[self.mode])

                    self.wait(2 if status != "busy" else 3)
                    if self.clock() - last_log >= 120 or self.iterations == 1:
                        self.log("progress dodge=%s literate=%s food=%s water=%s potential=%s age=%s iterations=%d" %
                                 (self.level["climb"], self.level["read"],
                                  self.hp_last.get("食物"), self.hp_last.get("饮水"),
                                  self.hp_last.get("潜能"), self.age, self.iterations))
                        last_log = self.clock()
                    self.save_state("running")
                except Halt as e:
                    if e.reason == "fainted":
                        self.fainted = True
                        self.rest_recover(self.rest_needed or "昏倒")
                        last_maintenance = -1e9
                        progress_at = self.clock()
                        failed_replies = 0
                        self.save_state("running")
                        continue
                    if e.reason != "disconnected" or self.recoveries >= 2:
                        raise
                    self.check()
                    self.recoveries += 1
                    self.log("连接断开，尝试恢复第%d次" % self.recoveries)
                    self.wait(10)
                    ok = False
                    try:
                        ok = self.bot.reconnect()
                    except Exception as ex:
                        self.log("重连异常：%s" % type(ex).__name__)
                    if not ok:
                        raise Halt("disconnected", "重连失败")
                    self.level["climb"] = None
                    self.location = None
                    self.last_age_check = None
                    self.compact_enabled = False
                    self.last_full_hp = None
                    last_maintenance = -1e9
        except Halt as e:
            reason, detail = e.reason, e.detail
        except KeyboardInterrupt:
            reason = "keyboard"
        except Exception as e:
            reason, detail = "error", "%s: %s" % (type(e).__name__, e)
            self.log(traceback.format_exc().replace("\n", " | "))
        finally:
            # 停止前确认醒来；不在断开状态下额外发送大量指令。
            if self.sleeping:
                end = self.clock() + 120
                while self.clock() < end:
                    try:
                        if "醒来" in clean(self.bot.pull() or ""):
                            self.sleeping = False
                            break
                    except Exception:
                        break
                    self.raw_sleep(2)
            if reason not in ("disconnected", "verification_required", "wrong_character") \
                    and not getattr(self.bot, "disconnected", False) and not self.sleeping:
                try:
                    hp = ft.parse_hp(clean(self.bot.send("hp", wait=4) or ""))
                    if hp:
                        self.hp_last.update(hp)
                    out = clean(self.bot.send("skills", wait=5) or "")
                    for mode, sk in (("climb", "dodge"), ("read", "literate")):
                        v = ft.parse_skill(out, sk)
                        if v is not None:
                            self.level[mode] = v
                    k = identify(clean(self.bot.send("look", wait=4) or ""))
                    if k:
                        self.location = k
                    self.bot.send("save", wait=4)
                except Exception as e:
                    self.log("收尾检查失败：%s" % type(e).__name__)
            self.log("stop reason=%s detail=%s dodge=%s literate=%s location=%s food=%s water=%s" %
                     (reason, detail, self.level["climb"], self.level["read"], self.location,
                      self.hp_last.get("食物"), self.hp_last.get("饮水")))
            self.save_state("stopped", reason)
        return {"reason": reason, "detail": detail, "mode": self.mode, "levels": self.level}


# ---------- 独立进程管理 ----------
def is_locked(directory):
    p = os.path.join(directory, LOCK)
    with open(p, "a+") as f:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        return False


def read_pid(directory):
    try:
        with open(os.path.join(directory, PID), encoding="utf-8") as f:
            pid = int(f.read().strip())
    except (OSError, ValueError):
        return None
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            cmd = f.read().replace(b"\0", b" ").decode("utf8", "replace")
        with open("/proc/%d/environ" % pid, "rb") as f:
            env = f.read().split(b"\0")
        expected = ("OPENXKX_DIR=" + directory).encode()
        if "common.continuous_train" in cmd and expected in env:
            return pid
    except OSError:
        pass
    return None


def require_dir():
    d = os.environ.get("OPENXKX_DIR")
    if not d:
        raise SystemExit("必须设置 OPENXKX_DIR 为独立角色目录")
    d = os.path.realpath(d)
    if not os.path.isdir(d):
        raise SystemExit("OPENXKX_DIR 不存在")
    if d == os.path.realpath(REPO_ROOT):
        raise SystemExit("拒绝使用默认账号目录，请为该角色设置独立 OPENXKX_DIR")
    return d


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(description="扬州零潜能持续练功")
    ap.add_argument("action", choices=("run", "start", "stop", "status", "fund"))
    ap.add_argument("--max-minutes", type=float, default=720)
    ap.add_argument("--dodge-target", type=float, default=50)
    ap.add_argument("--literate-target", type=float, default=101)
    ap.add_argument("--stop-age", type=int, default=16,
                    help="达到此年龄安全停止；0 表示不按年龄停止")
    ap.add_argument("--character", default=None, help="启动前核对角色英文 ID，并要求保持护道")
    ap.add_argument("--initial-mode", choices=("auto", "read"), default="auto")
    ap.add_argument("--buy-count", type=int, default=15)
    ap.add_argument("--earn-rounds", type=int, default=3, help="每次自动曲阜抄经的轮数，每轮 100 两白银")
    ap.add_argument("--no-auto-earn", action="store_true", help="资金不足时停止，不自动去曲阜抄经")
    ap.add_argument("--no-compact-hp", action="store_true", help="不使用长格式 hpbrief 读取食物和饮水")
    args = ap.parse_args(argv)
    directory = require_dir()
    os.environ["OPENXKX_DIR"] = directory
    if args.max_minutes <= 0 or args.max_minutes > 1440:
        ap.error("--max-minutes 必须大于 0 且不超过 1440")
    if not 1 <= args.buy_count <= 30:
        ap.error("--buy-count 必须为 1 到 30")
    if not 1 <= args.earn_rounds <= 10:
        ap.error("--earn-rounds 必须为 1 到 10")

    if args.action == "status":
        print(json.dumps({"running": is_locked(directory), "pid": read_pid(directory),
                          "log": os.path.join(directory, LOG)}, ensure_ascii=False))
        try:
            with open(os.path.join(directory, STATE), encoding="utf8") as f:
                print(f.read())
        except OSError:
            pass
        return 0

    if args.action == "stop":
        if not is_locked(directory):
            print("持续练功进程未运行")
            return 0
        with open(os.path.join(directory, STOP), "w") as f:
            f.write("stop\n")
        pid = read_pid(directory)
        if pid:
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        end = time.time() + 180
        while time.time() < end:
            if not is_locked(directory):
                print("持续练功已停止")
                return 0
            time.sleep(1)
        print("已请求停止，但进程尚未退出，请查看日志", file=sys.stderr)
        return 1

    if args.action == "start":
        if is_locked(directory):
            print("已有持续练功进程，未重复启动", file=sys.stderr)
            return 3
        # 启动锁避免两个 start 同时清理停止文件。
        with open(os.path.join(directory, "continuous_train.start.lock"), "a+") as sl:
            try:
                fcntl.flock(sl.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 3
            if is_locked(directory):
                return 3
            clear_stops(directory)
            child_args = list(argv)
            child_args[0] = "run"
            with open(os.path.join(directory, "continuous_train.out"), "a") as out:
                p = subprocess.Popen([sys.executable, "-u", "-m", "common.continuous_train"] + child_args,
                                     cwd=REPO_ROOT, env=dict(os.environ, OPENXKX_DIR=directory),
                                     stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                                     start_new_session=True, close_fds=True)
            for _ in range(30):
                if read_pid(directory) == p.pid and is_locked(directory):
                    print(json.dumps({"pid": p.pid, "log": os.path.join(directory, LOG)},
                                     ensure_ascii=False))
                    return 0
                if p.poll() is not None:
                    print("后台进程启动失败，退出码 %s" % p.returncode, file=sys.stderr)
                    return 1
                time.sleep(0.1)
            print("未能确认后台进程启动", file=sys.stderr)
            return 1

    with open(os.path.join(directory, LOCK), "a+") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("已有持续练功进程，未重复启动", file=sys.stderr)
            return 3
        with open(os.path.join(directory, PID), "w") as f:
            f.write(str(os.getpid()))
        try:
            from base.bot import Bot
            trainer = ContinuousTrainer(
                Bot(auto_reconnect=False), directory, max_minutes=args.max_minutes,
                dodge_target=args.dodge_target, literate_target=args.literate_target,
                stop_age=args.stop_age or None, character=args.character,
                initial_mode=args.initial_mode, buy_count=args.buy_count,
                auto_earn=not args.no_auto_earn, earn_rounds=args.earn_rounds,
                compact_hp=not args.no_compact_hp)
            signal.signal(signal.SIGTERM, trainer.request_stop)
            signal.signal(signal.SIGINT, trainer.request_stop)
            signal.signal(signal.SIGHUP, trainer.request_stop)
            trainer.save_state("starting")
            result = trainer.fund_run() if args.action == "fund" else trainer.run()
            print(json.dumps(result, ensure_ascii=False), flush=True)
            return 0 if result["reason"] in (
                "funding_completed",
                "age_reached", "max_minutes", "signal", "stop_file",
                "all_targets_reached", "reading_limit", "keyboard") else 2
        finally:
            try:
                os.unlink(os.path.join(directory, PID))
            except FileNotFoundError:
                pass


def clear_stops(directory):
    for name in (STOP, "free_train.stop"):
        try:
            os.unlink(os.path.join(directory, name))
        except FileNotFoundError:
            pass


if __name__ == "__main__":
    sys.exit(main())
