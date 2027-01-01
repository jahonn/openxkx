#!/usr/bin/env python3
"""药浴（晋阳药铺郝巴大木桶 + 扬州贵妃浴场）模块化脚本。

依据 Wiki「解密：晋阳药铺」与顾清和 14 岁、15 岁药浴实测
（2026-12-30 10:31–10:45 备药，10:55–11:26 十五岁药浴全程）：

  1. note 检查本年龄是否已泡过（笔记形如「15岁时经历药浴」，只保留最近一次）。
  2. i 检查三味药材：生甘草、地骨皮、蛇床子；缺的去扬州当铺
     （中央广场 s;e）list <药材> 找 im_N 编号后 buy im_N。
     地骨皮缺货时可用枸杞 xiao gouqi 削出；生甘草缺货时可用甘草 bo gancao。
  3. 晋阳药铺郝巴 ask hao about 木桶。若回复「你不是刚从我这拿过木桶？」，
     save + quit 重登（回到长安三秦客栈）后再去要。
  4. 信阳汤泉池 fill pot 灌温泉水（水壶里原有的水酒会被倒掉）。
  5. 扬州贵妃浴场 give zhaodai 30 silver，enter，e 进男浴室
     （女性走 w 女浴室），drop mu tong，look mu tong 读编号。
  6. 倒水前先把所有牛皮酒袋放下，否则 pour tong 会把酒袋里的米酒倒进木桶。
  7. add zi to N、add pi to N、add sheng gancao to N，
     pour tong 至少 3 次且看到「温泉水」，look mu tong 确认「一滩温泉水」，
     xizao N，等木桶裂开或泡够时间后 out。
  8. wear all，捡回酒袋，核对 note 与 score -xiantian。

路线全部来自 15 岁实测，不依赖路引（15 岁重登后新手路引失效）：
  长安关中马车行 -gu qufu-> 曲阜 -> 黄河南岸渡口 -> 渡船 -> 濮阳大河车马行
  -gu jinyang-> 晋阳药铺；晋阳 -gu beijing-> 北京 -gu hebei-> 大河车马行
  -> 黄河北岸渡口 -> 渡船 -> node walk qufudk_yz 扬州中央广场。
  扬州中央广场 -> 马车行 -gu xinyang-> 信阳 -> 汤泉池。

CLI（数据目录默认仓库根目录，可用 OPENXKX_DIR 指定以支持多号隔离）：
  OPENXKX_DIR=/path python3 -m quests.yaoyu status
  OPENXKX_DIR=/path python3 -m quests.yaoyu plan
  OPENXKX_DIR=/path python3 -m quests.yaoyu run [--dry-run]
"""
import argparse
import json
import os
import re
import sys
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

DATA_DIR = os.environ.get("OPENXKX_DIR") or REPO_ROOT

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\\\)|\x1b[()][A-Za-z0-9]")
ROOM_RE = re.compile(r"^\s*([^\s|>\-│┌├└][^\-│\n]{0,20}?)\s+-\s*(?:[★☆]\s*)?(?:\[[^\]]*\]\s*)?$")
SPEECH_RE = re.compile(r"^\s*(chat|qq|rumou?r|say|tell|shout|reply|whisper|emote|party)\b", re.I)

HERBS = ("生甘草", "地骨皮", "蛇床子")
HERB_ADD = {"蛇床子": "zi", "地骨皮": "pi", "生甘草": "sheng gancao"}
HERB_ALT = {"生甘草": ("甘草", "bo gancao"), "地骨皮": ("枸杞", "xiao gouqi")}
BATH_FEE_SILVER = 30
MIN_POURS = 3

HAO_GAVE = "大木桶我就交给你了"
HAO_ALREADY = "刚从我这拿过木桶"

SIDE_TO_CARRIAGE = ["e", "n", "w", "w", "n"]
SANQIN_TO_CARRIAGE = ["e", "n", "n", "w", "w", "w", "w", "w", "n"]
QUFU_TO_SOUTH_FERRY = ["e", "e", "n", "n", "nw", "nw", "nw"]
NORTH_FERRY_TO_DAHE = ["w", "ne", "nw", "n", "e"]
DAHE_TO_NORTH_FERRY = ["w", "s", "se", "sw", "e"]
JINYANG_STATION_TO_SHOP = ["sw", "w", "s"]
JINYANG_SHOP_TO_STATION = ["n", "e", "ne"]
YZ_SQUARE_TO_CARRIAGE = ["s", "s", "w", "w"]
YZ_CARRIAGE_TO_SQUARE = ["e", "e", "n", "n"]
YZ_SQUARE_TO_BATH = ["s", "s", "w", "w", "e", "e", "s", "w", "w"]
XINYANG_STATION_TO_SPRING = ["s", "e", "e", "e", "e", "e", "w", "se", "sd"]
SPRING_TO_XINYANG_STATION = ["nu", "nw", "w", "w", "w", "w", "n"]


YZ_SQUARE_TO_YANGZIJIN = ["s", "s", "s", "s", "su", "se", "su", "e"]
YANGZIJIN_TO_YZ_SQUARE = ["w", "nd", "nw", "nd", "n", "n", "n", "n"]
JINGKOU_TO_LINAN = [
    "w", "se", "se", "e", "e", "e", "e", "walk suzhou",
    "s", "s", "s", "s", "s", "s", "se", "su", "sd", "s", "s", "s",
    "walk linan", "n", "w",
]
LINAN_TO_JINGKOU = [
    "e", "s", "walk jiaxing", "n", "n", "n", "nu", "nd", "nw",
    "n", "n", "n", "n", "n", "n", "walk zhenjiang", "walk yangzhou",
]

SLOW_MOVE_COMMANDS = {
    "n", "s", "e", "w", "ne", "nw", "se", "sw", "nu", "nd", "su", "sd",
    "eu", "ed", "wu", "wd", "up", "down", "out",
}


class YaoyuError(Exception):
    pass


def strip_ansi(text):
    return ANSI_RE.sub("", text or "")


def room_name(text):
    name = None
    for line in strip_ansi(text).splitlines():
        m = ROOM_RE.match(line)
        if m:
            cand = m.group(1).strip()
            if cand and not cand.startswith(">>>") and "【" not in cand:
                name = cand
    return name


CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
             "六": 6, "七": 7, "八": 8, "九": 9}


def cn_num(s):
    s = (s or "").strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    total, cur = 0, 0
    for ch in s:
        if ch in CN_DIGITS:
            cur = CN_DIGITS[ch]
        elif ch == "十":
            total += (cur or 1) * 10
            cur = 0
        elif ch == "百":
            total += (cur or 1) * 100
            cur = 0
        else:
            return None
    return total + cur


def parse_age(score_text):
    m = re.search(r"年龄：\s*([零一二两三四五六七八九十百\d]+)岁", strip_ansi(score_text))
    return cn_num(m.group(1)) if m else None


def parse_gender(score_text):
    m = re.search(r"性别：\s*(男|女)", strip_ansi(score_text))
    return m.group(1) if m else None


def parse_gengu(score_text):
    m = re.search(r"根骨：\[\s*(\d+)\]", strip_ansi(score_text))
    return int(m.group(1)) if m else None


def parse_note_baths(note_text):
    t = strip_ansi(note_text)
    return [cn_num(x) for x in re.findall(r"([零一二两三四五六七八九十百\d]+)岁时经历药浴", t)]


def note_says_continuous(note_text):
    t = strip_ansi(note_text)
    return "持续药浴" in t or "先天根骨有了明显提高" in t


def parse_inventory(inv_text):
    t = strip_ansi(inv_text)
    out = {}
    names = {
        "生甘草": r"生甘草\(Sheng gancao\)",
        "甘草": r"(?<!生)甘草\(Gancao\)",
        "地骨皮": r"地骨皮\(Digu pi\)",
        "枸杞": r"枸杞\(Gouqi\)",
        "蛇床子": r"蛇床子\(Shechuang zi\)",
        "大木桶": r"大木桶\(Mu tong\)",
        "水壶": r"水壶\(Pot\)",
        "酒袋": r"酒袋\(Jiudai\)",
    }
    for key, pat in names.items():
        total = 0
        for m in re.finditer(pat + r"(?:×(\d+))?", t, re.I):
            total += int(m.group(1)) if m.group(1) else 1
        out[key] = total
    m = re.search(r"白银×(\d+)", t)
    out["白银"] = int(m.group(1)) if m else 0
    return out


def missing_herbs(inv):
    return [h for h in HERBS if inv.get(h, 0) < 1]


def parse_pawn_list(list_text, herb):
    t = strip_ansi(list_text)
    for m in re.finditer(r"│\s*(im_\d+)\s*│\s*([^│]+?)│\s*([^│]+?)│\s*(\d+)\s*│", t):
        cn = re.sub(r"\(.*\)", "", m.group(2)).strip()
        if cn == herb and int(m.group(4)) > 0:
            return m.group(1)
    return None


def classify_hao(text):
    t = strip_ansi(text)
    if HAO_GAVE in t or ("大木桶" in t and "交给你" in t):
        return "gave"
    if HAO_ALREADY in t or ("刚" in t and "拿过木桶" in t):
        return "already"
    return "other"


def parse_tub_id(text):
    m = re.search(r"编号[：:]\s*(\d+)", strip_ansi(text))
    return m.group(1) if m else None


def classify_pour(text):
    t = strip_ansi(text)
    if "米酒" in t and "倒进了大木桶" in t:
        return "wine"
    if re.search(r"温泉水倒进了大木桶", t):
        return "spring"
    return "other"


def count_spring_pours(text):
    return len(re.findall(r"温泉水倒进了大木桶", strip_ansi(text)))


def tub_has_spring(text):
    t = strip_ansi(text)
    return "温泉水" in t and "大木桶" in t


def pot_has_spring(text):
    return "温泉水" in strip_ansi(text)


def is_fullme_challenge(text):
    t = strip_ansi(text)
    if "工号" in t:
        return False
    return "robot.php" in t or "怎么又是你" in t or "我看你是机器人吧" in t


def parse_hp_food(text):
    t = strip_ansi(text)
    out = {}
    for key in ("食物", "饮水"):
        m = re.findall(r"【%s】\s*(\d+)" % key, t)
        if m:
            out[key] = int(m[-1])
    return out


PLAN_STEPS = [
    "note / score：读年龄；若笔记已有「<年龄>岁时经历药浴」则本年龄已泡过，停止。",
    "i：检查生甘草、地骨皮、蛇床子、水壶、大木桶、随身白银（浴场需 30 两）。",
    "缺药材：到扬州当铺（中央广场 s;e）list <药材>，buy im_N；地骨皮缺货用枸杞 xiao gouqi，生甘草缺货用甘草 bo gancao。",
    "去晋阳：长安关中马车行 gu qufu -> 曲阜，e;e;n;n;nw;nw;nw 到黄河南岸渡口，ask zha hong about 过河 + enter 渡船，"
    "北岸 w;ne;nw;n;e 到大河车马行 gu jinyang，晋阳 sw;w;s 到药铺。",
    "ask hao about 木桶；若「你不是刚从我这拿过木桶？」则 save + quit 重登（落在长安三秦客栈）后重走上一程。",
    "回程：药铺 n;e;ne 马车行 gu beijing，北京 gu hebei 到大河车马行，w;s;se;sw;e 到黄河北岸渡口，"
    "ask jian qihua about 过河 + enter，南岸 node walk qufudk_yz 到扬州中央广场。",
    "灌温泉水：扬州中央广场 s;s;w;w 马车行 gu xinyang，信阳 s;e;e;e;e;e;w;se;sd 到汤泉池 fill pot，"
    "原路 nu;nw;w;w;w;w;n 回马车行 gu yangzhou。",
    "扬州中央广场 s;s;w;w;e;e;s;w;w 到贵妃浴场，give zhaodai 30 silver，enter，e（女 w）进浴室，drop mu tong，look mu tong 读编号。",
    "倒水前逐个 drop jiudai 放下所有牛皮酒袋；add zi/pi/sheng gancao to <编号>；pour tong 至少 3 次且为温泉水；look mu tong 见「一滩温泉水」。",
    "xizao <编号>，等待（约 1–2 分钟）后 out；wear all；捡回酒袋；note 与 score -xiantian 核对。",
]


class YaoyuBot:
    def __init__(self, bot, data_dir=None, fullme_solver=None, sleep=time.sleep, log=None,
                 relogin=None):
        self.bot = bot
        self.data_dir = data_dir or DATA_DIR
        self.fullme_solver = fullme_solver
        self.sleep = sleep
        self._log = log
        self._relogin = relogin
        self.sent = []
        self.room = None
        self.look_text = ""

    def log(self, msg):
        if self._log:
            self._log(msg)
        try:
            os.makedirs(self.data_dir, exist_ok=True)
            with open(os.path.join(self.data_dir, "yaoyu.log"), "a", encoding="utf-8") as f:
                f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
        except OSError:
            pass

    def send(self, cmd, wait=4.0):
        if SPEECH_RE.match(cmd):
            raise YaoyuError("禁止发言指令: %s" % cmd)
        self.sent.append(cmd)
        self.log(">>> " + cmd)
        out = self.bot.send(cmd, wait=wait) or ""
        self.check_safety(out)
        if "系统喘气中" in out or "你说话太快" in out:
            self.sleep(2.0)
            out = self.bot.send(cmd, wait=wait) or ""
            self.check_safety(out)
        if cmd in SLOW_MOVE_COMMANDS:
            for _ in range(5):
                if "虽然不快，但离目标越来越近了" not in strip_ansi(out) or room_name(out):
                    break
                self.sleep(1.0)
                self.sent.append(cmd)
                self.log(">>> " + cmd + " (移动未完成，重试)")
                out = self.bot.send(cmd, wait=wait) or ""
                self.check_safety(out)
            if "虽然不快，但离目标越来越近了" in strip_ansi(out) and not room_name(out):
                raise YaoyuError("移动 %s 多次仍未完成" % cmd)
        name = room_name(out)
        if name:
            self.room = name
            self.look_text = strip_ansi(out)
        if is_fullme_challenge(out):
            self.solve_fullme()
        return out

    def check_safety(self, out):
        t = strip_ansi(out)
        for line in t.splitlines():
            line = line.strip().lstrip(">").strip()
            if line.startswith(">>>") or line.startswith("【"):
                continue
            if re.search(r"你的死亡经过已经被记录|师门弟子及时赶到，将你送入", line):
                raise YaoyuError("角色被击倒或死亡，停止药浴流程：" + line)
        if getattr(self, "stop_on_verification", False) and is_fullme_challenge(out):
            self.log("verification_required; stopping without solving")
            raise YaoyuError("verification_required：游戏要求人工验证，已停止")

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

    def walk(self, steps, expect=None):
        for d in steps:
            self.send(d, wait=3.0)
        if expect:
            self.where()
            if self.room != expect:
                raise YaoyuError("走 %s 后未到达 %s（当前 %s）" % (";".join(steps), expect, self.room))
        return self.room

    def carriage(self, dest):
        self.send("gu " + dest, wait=4.0)
        self.send("qu " + dest, wait=4.0)
        for _ in range(20):
            self.sleep(3.0)
            out = self.send("xia", wait=4.0)
            if self.room and self.room != "马车" and ("到达了目的地" in out or "走了下来" in out
                                                    or "车行" in (self.room or "")):
                return True
            if self.room and "车行" in self.room:
                return True
        raise YaoyuError("马车未能到达 " + dest)

    def ensure_supplies(self):
        hp = parse_hp_food(self.send("hp", wait=3.0))
        inv = ""
        if hp.get("食物", 999) < 120 or hp.get("饮水", 999) < 120:
            inv = strip_ansi(self.send("i", wait=3.0))
        for _ in range(8):
            if hp.get("食物", 999) >= 120:
                break
            cmd = None
            for key, c in (("Jitui", "eat jitui"), ("Bone", "eat bone"), ("Hu bing", "eat hu bing")):
                if key in inv:
                    cmd = c
                    break
            if not cmd:
                break
            self.send(cmd, wait=2.5)
            hp = parse_hp_food(self.send("hp", wait=3.0))
        for _ in range(8):
            if hp.get("饮水", 999) >= 120:
                break
            if "Jiudai" not in inv:
                break
            self.send("drink jiudai", wait=2.5)
            hp = parse_hp_food(self.send("hp", wait=3.0))
        return hp

    def status(self):
        score = self.send("score", wait=3.0)
        note = self.send("note", wait=3.0)
        inv = parse_inventory(self.send("i", wait=3.0))
        age = parse_age(score)
        bathed = parse_note_baths(note)
        room = self.where()
        return {
            "room": room,
            "age": age,
            "gender": parse_gender(score),
            "bathed_ages": bathed,
            "bathed_this_age": age is not None and age in bathed,
            "inventory": inv,
            "missing_herbs": missing_herbs(inv),
            "continuous_bonus_noted": note_says_continuous(note),
        }

    # ---------------- herbs ----------------
    def leave_yangzhou_inn(self):
        text = re.sub(r"\s+", "", self.look_text or "")
        route = None
        if self.room == "客店" and "这是一家价钱低廉的客栈" in text and "客店的主人从不露面" in text:
            route = ["w", "s"]
        elif self.room == "客店里间" and "十几张小木床" in text:
            route = ["out", "down", "w", "s"]
        if route:
            self.linan_route(route, "中央广场")
            return True
        return False

    def goto_yangzhou_square(self):
        room = self.where()
        if room == "中央广场":
            return
        if self.leave_yangzhou_inn():
            return
        if room == "京兆府侧厅":
            self.walk(SIDE_TO_CARRIAGE, expect="关中马车行")
        elif room == "三秦客栈":
            self.walk(SANQIN_TO_CARRIAGE, expect="关中马车行")
        if self.room == "关中马车行":
            self.carriage("yangzhou")
        if self.room == "中原马车行":
            self.walk(YZ_CARRIAGE_TO_SQUARE)
        self.where()
        if self.room != "中央广场":
            raise YaoyuError("未能到达扬州中央广场（当前 %s）" % self.room)

    def buy_missing_herbs(self, missing):
        bought = {}
        if not missing:
            return bought
        missing = list(missing)
        initial = parse_inventory(self.send("i", wait=3.0))
        for herb, (alt, process) in HERB_ALT.items():
            if herb in missing and initial.get(alt, 0) > 0:
                self.send(process, wait=3.0)
        if any(initial.get(HERB_ALT[h][0], 0) > 0 for h in missing if h in HERB_ALT):
            missing = missing_herbs(parse_inventory(self.send("i", wait=3.0)))
        if not missing:
            return bought
        if self.where() == "京口渡":
            self.log("从京口渡继续前往临安府购买药材")
            item = self.buy_linan_herbs(missing)
            bought.update(item)
            still = missing_herbs(parse_inventory(self.send("i", wait=3.0)))
            if still:
                raise YaoyuError("仍缺药材: %s" % "、".join(still))
            return bought
        self.goto_yangzhou_square()
        self.walk(["s", "e"], expect="当铺")
        for herb in list(missing):
            queries = [herb]
            if herb in HERB_ALT:
                queries.append(HERB_ALT[herb][0])
            for query in queries:
                out = self.send("list " + query, wait=4.0)
                item = parse_pawn_list(out, herb)
                if item:
                    self.send("buy " + item, wait=3.0)
                    bought[herb] = item
                    break
                if query != herb:
                    alt_id = parse_pawn_list(out, query)
                    if alt_id:
                        self.send("buy " + alt_id, wait=3.0)
                        self.send(HERB_ALT[herb][1], wait=3.0)
                        bought[herb] = "processed:" + query
                        break
        self.walk(["w", "n"], expect="中央广场")
        inv = parse_inventory(self.send("i", wait=3.0))
        still = missing_herbs(inv)
        if still:
            self.log("扬州当铺缺少%s，改去临安府祚德庙购买" % "、".join(still))
            item = self.buy_linan_herbs(still)
            bought.update(item)
            inv = parse_inventory(self.send("i", wait=3.0))
            still = missing_herbs(inv)
        if still:
            raise YaoyuError("仍缺药材: %s（扬州当铺可能断货，可改去临安/泉州/杭州当铺）" % "、".join(still))
        return bought

    def linan_route(self, steps, expect):
        for step in steps:
            if "皇城" in (self.room or "") or "皇宫" in (self.room or ""):
                raise YaoyuError("进入了不应经过的皇城区域，停止移动")
            self.room = None
            out = self.send(step, wait=15.0 if step.startswith("walk ") else 3.0)
            if not self.room:
                # 移动回复没有房间信息时立即停止，避免在错误位置继续执行后续路线。
                self.sleep(1.5)
                self.where()
                raise YaoyuError("江南路线移动未成功（指令 %s，当前 %s）" % (step, self.room))
            if "停了下来" in out and step.startswith("walk ") and not (step == "walk yangzhou" and self.room == "京口渡"):
                raise YaoyuError("自动行走中断（%s，当前 %s）" % (step, self.room))

        self.room = None
        self.where()
        if self.room != expect:
            raise YaoyuError("江南路线未到达 %s（当前 %s）" % (expect, self.room))

    def cross_yangtze(self, northbound=False):
        boatman = "liang" if northbound else "wenren"
        target = "扬子津" if northbound else "京口渡"
        if self.where() == target:
            return
        boarded = self.room == "长江渡船"
        for _ in range(8):
            if boarded:
                break
            self.send("ask %s about 过江" % boatman, wait=3.0)
            self.room = None
            self.send("enter", wait=3.0)
            if not self.room:
                self.where()
            if self.room in ("长江渡船", target):
                boarded = True
                break
            self.sleep(5.0)
            if self.where() == target:
                return
        if boarded:
            for _ in range(12):
                self.room = None
                if self.where() == target:
                    return
                self.sleep(4.0)
        raise YaoyuError("渡长江失败，未能到达%s（当前 %s）" % (target, self.room))

    def buy_linan_herbs(self, missing):
        if self.where() != "京口渡":
            self.goto_yangzhou_square()
            self.linan_route(YZ_SQUARE_TO_YANGZIJIN, "扬子津")
            self.cross_yangtze(northbound=False)
        self.linan_route(JINGKOU_TO_LINAN, "祚德庙")
        bought = {}
        for herb in missing:
            listing = self.send("list " + herb, wait=4.0)
            item = parse_pawn_list(listing, herb)
            if item:
                self.send("buy " + item, wait=3.0)
                bought[herb] = "linan:" + item
            elif herb in HERB_ALT:
                alt, process = HERB_ALT[herb]
                alt_id = parse_pawn_list(self.send("list " + alt, wait=4.0), alt)
                if alt_id:
                    self.send("buy " + alt_id, wait=3.0)
                    self.send(process, wait=3.0)
                    bought[herb] = "linan:processed:" + alt_id
        self.linan_route(LINAN_TO_JINGKOU, "京口渡")
        self.cross_yangtze(northbound=True)
        self.linan_route(YANGZIJIN_TO_YZ_SQUARE, "中央广场")
        return bought

    # ---------------- tub ----------------
    def relogin(self):
        if self._relogin:
            return self._relogin(self)
        self.send("save", wait=3.0)
        # quit 主动断开连接；禁止基础客户端在重连后重发 quit，否则会再次退出。
        has_auto = hasattr(self.bot, "auto_reconnect")
        previous_auto = getattr(self.bot, "auto_reconnect", None)
        if has_auto:
            self.bot.auto_reconnect = False
        try:
            self.bot.send("quit", wait=4.0)
        except Exception:
            pass
        finally:
            if has_auto:
                self.bot.auto_reconnect = previous_auto
        self.sent.append("quit")
        self.log(">>> quit")
        self.sleep(5.0)
        ok = False
        if hasattr(self.bot, "reconnect"):
            ok = bool(self.bot.reconnect())
            if ok and hasattr(self.bot, "disconnected"):
                self.bot.disconnected = False
        out = self.look()
        if "玩家要约" in out or "agree " in out:
            acc_id = self._account_id()
            if acc_id:
                self.send("agree %s %s" % (acc_id, time.strftime("%Y-%m-%d")), wait=4.0)
                out = self.look()
        self.room = room_name(out) or self.room
        self.look_text = strip_ansi(out)
        self.log("relogin ok=%s room=%s" % (ok, self.room))
        return self.room

    def _account_id(self):
        try:
            with open(os.path.join(self.data_dir, "account.json"), encoding="utf-8") as f:
                return json.load(f).get("id")
        except (OSError, ValueError):
            return None

    def cross_river(self, boatman, north):
        other = "简七华" if north else "查宏"
        for _ in range(8):
            self.send("ask %s about 过河" % boatman, wait=3.0)
            boarded = False
            for _ in range(6):
                out = self.send("enter", wait=4.0)
                if self.room == "黄河渡船" or "这是一条小船" in out:
                    boarded = True
                    break
                self.sleep(5.0)
                self.look()
            if not boarded:
                continue
            for _ in range(12):
                self.sleep(4.0)
                self.look()
                if self.room != "黄河渡船":
                    break
            if self.room == "黄河渡船":
                self.send("out", wait=3.0)
            self.where()
            if other in self.look_text:
                return True
        raise YaoyuError("渡黄河失败")

    def goto_jinyang_shop(self):
        room = self.where()
        if room == "药铺" and "郝巴" in self.look_text:
            return
        if room == "京兆府侧厅":
            self.walk(SIDE_TO_CARRIAGE, expect="关中马车行")
        elif room == "三秦客栈":
            self.walk(SANQIN_TO_CARRIAGE, expect="关中马车行")
        elif self.leave_yangzhou_inn():
            self.walk(YZ_SQUARE_TO_CARRIAGE, expect="中原马车行")
        elif room == "中央广场":
            self.walk(YZ_SQUARE_TO_CARRIAGE, expect="中原马车行")
        if self.room in ("关中马车行", "中原马车行"):
            self.carriage("qufu")
            self.where()
        if self.room == "中原马车行" and "曲阜" in self.look_text:
            self.walk(QUFU_TO_SOUTH_FERRY, expect="黄河渡口")
        if self.room == "黄河渡口" and "查宏" in self.look_text:
            self.cross_river("zha hong", north=True)
        if self.room == "黄河渡口" and "简七华" in self.look_text:
            self.walk(NORTH_FERRY_TO_DAHE, expect="大河车马行")
        if self.room == "大河车马行":
            self.carriage("jinyang")
            self.where()
        if self.room == "马车行":
            self.walk(JINYANG_STATION_TO_SHOP, expect="药铺")
        self.where()
        if self.room != "药铺":
            raise YaoyuError("未能到达晋阳药铺（当前 %s）" % self.room)

    def get_tub(self, max_relogin=2):
        inv = parse_inventory(self.send("i", wait=3.0))
        if inv.get("大木桶", 0) > 0:
            return {"tub": "already_carried", "relogins": 0}
        relogins = 0
        while True:
            self.goto_jinyang_shop()
            res = classify_hao(self.send("ask hao about 木桶", wait=4.0))
            inv = parse_inventory(self.send("i", wait=3.0))
            if inv.get("大木桶", 0) > 0:
                return {"tub": "got", "relogins": relogins}
            if res == "already" and relogins < max_relogin:
                self.log("郝巴：刚拿过木桶；save + quit 重登后再要")
                self.relogin()
                relogins += 1
                continue
            raise YaoyuError("未能从郝巴处拿到大木桶（回复类型 %s）" % res)

    def return_to_yangzhou_from_jinyang(self):
        self.where()
        if self.room == "药铺":
            self.walk(JINYANG_SHOP_TO_STATION, expect="马车行")
        if self.room == "马车行":
            self.carriage("beijing")
            self.where()
        if self.room == "马车行":
            self.carriage("hebei")
            self.where()
        if self.room == "大河车马行":
            self.walk(DAHE_TO_NORTH_FERRY, expect="黄河渡口")
        if self.room == "黄河渡口" and "简七华" in self.look_text:
            self.cross_river("jian qihua", north=False)
        if self.room == "黄河渡口":
            self.send("node walk qufudk_yz", wait=25.0)
            for _ in range(8):
                if self.room == "中央广场":
                    break
                self.sleep(3.0)
                self.look()
        self.where()
        if self.room != "中央广场":
            raise YaoyuError("未能回到扬州中央广场（当前 %s）" % self.room)

    # ---------------- spring water ----------------
    def fill_spring_water(self):
        inv = strip_ansi(self.send("i", wait=3.0))
        if "水壶(Pot)" not in inv:
            raise YaoyuError("身上没有水壶(Pot)，无法灌温泉水")
        self.goto_yangzhou_square()
        self.walk(YZ_SQUARE_TO_CARRIAGE, expect="中原马车行")
        self.carriage("xinyang")
        self.where()
        self.walk(XINYANG_STATION_TO_SPRING, expect="汤泉池")
        self.send("fill pot", wait=3.0)
        if not pot_has_spring(self.send("look pot", wait=3.0)):
            raise YaoyuError("水壶里不是温泉水")
        self.walk(SPRING_TO_XINYANG_STATION, expect="中原马车行")
        self.carriage("yangzhou")
        self.where()
        self.walk(YZ_CARRIAGE_TO_SQUARE, expect="中央广场")

    def ensure_bath_fee(self):
        inv = parse_inventory(self.send("i", wait=3.0))
        silver = inv.get("白银", 0)
        if silver >= BATH_FEE_SILVER:
            return
        self.goto_yangzhou_square()
        self.walk(["n", "w"], expect="扬州钱庄")
        need = BATH_FEE_SILVER - silver
        self.send("qu %d silver" % need, wait=3.0)
        self.walk(["e", "s"], expect="中央广场")
        silver = parse_inventory(self.send("i", wait=3.0)).get("白银", 0)
        if silver < BATH_FEE_SILVER:
            raise YaoyuError("随身白银 %d 两，不足浴场 %d 两，请先用曲阜抄经赚取银两" % (silver, BATH_FEE_SILVER))

    # ---------------- bath ----------------
    def enter_bathhouse(self, gender=None):
        self.goto_yangzhou_square()
        self.walk(YZ_SQUARE_TO_BATH, expect="贵妃浴场")
        inv = parse_inventory(self.send("i", wait=3.0))
        if inv.get("白银", 0) < BATH_FEE_SILVER:
            raise YaoyuError("随身白银 %d 两，不足浴场 30 两" % inv.get("白银", 0))
        self.send("give zhaodai %d silver" % BATH_FEE_SILVER, wait=3.0)
        self.send("enter", wait=3.0)
        self.where()
        if self.room != "浴室走廊":
            self.send("enter", wait=3.0)
            self.where()
        if self.room != "浴室走廊":
            raise YaoyuError("未能进入浴场（当前 %s）" % self.room)
        self.walk(["w" if gender == "女" else "e"])
        self.where()
        if self.room not in ("男浴室", "女浴室"):
            raise YaoyuError("未能进入浴室（当前 %s）" % self.room)

    def drop_wine_bags(self):
        dropped = 0
        for _ in range(20):
            inv = parse_inventory(self.send("i", wait=3.0))
            if inv.get("酒袋", 0) <= 0:
                break
            self.send("drop jiudai", wait=2.5)
            dropped += 1
        return dropped

    def prepare_tub(self):
        self.send("drop mu tong", wait=3.0)
        tub = parse_tub_id(self.send("look mu tong", wait=3.0))
        if not tub:
            raise YaoyuError("未能读到大木桶编号")
        added = []
        for herb in ("蛇床子", "地骨皮", "生甘草"):
            out = self.send("add %s to %s" % (HERB_ADD[herb], tub), wait=3.0)
            if "放入大木桶" not in strip_ansi(out):
                raise YaoyuError("加入%s失败: %s" % (herb, " ".join(strip_ansi(out).split())[:60]))
            added.append(herb)
        dropped = self.drop_wine_bags()
        pours = 0
        for _ in range(8):
            out = self.send("pour tong", wait=3.0)
            kind = classify_pour(out)
            if kind == "wine":
                dropped += self.drop_wine_bags()
                continue
            if kind == "spring":
                pours += count_spring_pours(out)
            look = self.send("look mu tong", wait=3.0)
            if pours >= MIN_POURS and tub_has_spring(look):
                break
        look = self.send("look mu tong", wait=3.0)
        if pours < MIN_POURS or not tub_has_spring(look):
            raise YaoyuError("温泉水不足（成功倒入 %d 次）" % pours)
        return {"tub": tub, "added": added, "wine_bags_dropped": dropped, "spring_pours": pours}

    def bathe(self, tub, wait_minutes=8.0):
        # 药浴可能超过 3 分钟；确认已回到浴室后才穿衣、捡酒袋和核对属性。
        self.send("xizao " + tub, wait=4.0)
        out = self.look()
        deadline = time.time() + wait_minutes * 60
        max_polls = max(1, int(wait_minutes * 60 / 10))
        polls = 0
        while True:
            t = strip_ansi(out)
            if "正在大木桶里面" not in t and room_name(t) in ("男浴室", "女浴室"):
                break
            if time.time() >= deadline or polls >= max_polls:
                raise YaoyuError("药浴等待超时，尚未确认离开大木桶；请稍后核对并取回酒袋")
            self.sleep(10.0)
            polls += 1
            out = self.look()
        self.sleep(3.0)
        self.where()
        self.send("wear all", wait=3.0)
        for _ in range(10):
            t = strip_ansi(self.look())
            if room_name(t) in ("男浴室", "女浴室") and "牛皮酒袋" not in t:
                break
            if "牛皮酒袋" in t:
                self.send("get jiudai", wait=2.5)

    def verify(self, age):
        note = self.send("note", wait=3.0)
        xt = self.send("score -xiantian", wait=3.0)
        bathed = parse_note_baths(note)
        return {"bathed_ages": bathed, "bathed_this_age": (age in bathed) if age else None,
                "先天根骨": parse_gengu(xt), "continuous_bonus_noted": note_says_continuous(note)}

    def run(self, dry_run=False):
        result = {"steps": []}
        st = self.status()
        result["before"] = st
        if st["age"] is None:
            raise YaoyuError("无法读取年龄")
        if st["bathed_this_age"]:
            result["ok"] = True
            result["skipped"] = "%d岁已经历药浴" % st["age"]
            return result
        if dry_run:
            result["ok"] = True
            result["plan"] = PLAN_STEPS
            return result
        self.ensure_supplies()
        if st["missing_herbs"]:
            result["steps"].append({"buy": self.buy_missing_herbs(st["missing_herbs"])})
        if st["inventory"].get("大木桶", 0) <= 0:
            result["steps"].append({"tub": self.get_tub()})
            self.return_to_yangzhou_from_jinyang()
        self.ensure_bath_fee()
        inv = parse_inventory(self.send("i", wait=3.0))
        existing_spring = inv.get("水壶", 0) > 0 and pot_has_spring(self.send("look pot", wait=3.0))
        if existing_spring:
            self.log("水壶已有温泉水，直接前往贵妃浴场")
        else:
            self.ensure_supplies()
            self.fill_spring_water()
        self.enter_bathhouse(st.get("gender"))
        prep = self.prepare_tub()
        result["steps"].append({"prepare": prep})
        self.bathe(prep["tub"])
        result["after"] = self.verify(st["age"])
        # 最终奖励会覆盖笔记中的「<年龄>岁时经历药浴」。
        new_bonus = (result["after"].get("continuous_bonus_noted")
                     and not st.get("continuous_bonus_noted"))
        if new_bonus:
            result["after"]["bathed_this_age"] = True
        result["ok"] = bool(result["after"].get("bathed_this_age"))
        return result


def main(argv=None):
    ap = argparse.ArgumentParser(description="药浴（晋阳木桶 + 扬州贵妃浴场）")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("status")
    sub.add_parser("plan")
    rp = sub.add_parser("run")
    rp.add_argument("--dry-run", action="store_true", help="只检查状态并输出计划")
    rp.add_argument("--stop-on-verification", action="store_true", help="遇到人工验证时停止，不自动处理验证码")
    args = ap.parse_args(argv)
    if args.cmd == "plan":
        print(json.dumps({"plan": PLAN_STEPS}, ensure_ascii=False, indent=1))
        return 0
    if args.cmd not in ("status", "run"):
        ap.print_help()
        return 1
    from base.bot import Bot
    yb = YaoyuBot(Bot())
    yb.stop_on_verification = bool(getattr(args, "stop_on_verification", False))
    try:
        if args.cmd == "status":
            print(json.dumps(yb.status(), ensure_ascii=False, indent=1))
            return 0
        res = yb.run(dry_run=args.dry_run)
    except YaoyuError as e:
        res = {"ok": False, "error": str(e), "room": yb.room}
    res["sent"] = len(yb.sent)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if res.get("ok") else 2


if __name__ == "__main__":
    sys.exit(main())
