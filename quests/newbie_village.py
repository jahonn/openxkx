#!/usr/bin/env python3
"""新手山庄（柳秀山庄新手村）主线模块化脚本。

依据顾清和 2026-12-29 09:59–10:32 实测（session.log）。每一步以 jq（jobquery）提示为准，
脚本读 jq 判断当前阶段，执行该阶段实测用过的指令，再读 jq 进入下一阶段。

实测主线（jq 提示 -> 实测指令）：
  1. 「先用hp命令检查自己的身体情况」：hp。
  2. 「look river……喝饱吃足」：look river，get hulu，fill hulu，drink hulu；get ye guo，eat ye guo。
     吃饱后提示「终于吃饱喝足了」。
  3. 「探索未明谷周围的三块地方，并回到未明谷」：未明谷 e 乱石阵、w 树林、s 青石桥头，各自原路返回。
  4. 「look path……离开未明谷」：look path 提示 climb up；实测 climb path 无反应，climb up 到缓坡。
  5. 「拿着……葫芦去柳秀山庄」：缓坡 n;n;n 到山庄大门。
  6. knock gate -> 「ask yahuan about 葫芦」-> 丫鬟关门 -> 再次 knock gate 进庄（长廊）。
  7. 长廊 n;n 到正厅（实测中第一次 n;n 走过头到了尚武堂，s 回到正厅）。
  8. give hulu to you kunyi；依次 ask you kunyi about here / name / 葫芦 / 闯荡江湖。
  9. follow a shu 参观；到男浴室后 follow none。
 10. 洗澡：remove cloth、remove shoes 后 bath 提示「先把你衣物给脱了(remove all)吧！」；
     remove all 后 bath 成功。然后 wear cloth、wear shoes、wear jin nang，s;w 回正厅。
 11. ask you kunyi about 闯荡江湖 -> 尚武堂 fight wu shi（比武落败受伤）。
 12. 回东厢房 sleep。
 13. 正厅 ask you kunyi about 闯荡江湖 -> 出庄：正厅 s;s;s 到长廊，长廊 s 被门挡住，
     要先 open gate 再 s。票号在山庄大门 e。chazhang 显示存有一锭黄金，qu 1 gold。
 14. 药铺：山庄大门 s;s 到集镇小道，ne 药铺，buy jinchuang yao，eat jinchuang yao。
 15. 回正厅 ask 闯荡江湖 -> 尚武堂 bai wu shi；武师要钢剑和烧刀子，并给六两白银。
     酒铺：集镇小道 se，buy shaodaozi；铁匠铺：集镇小道 w，buy gang jian。
     回尚武堂 give gang jian to wu shi、give shaodaozi to wu shi（实测第一次 give 烧刀子没有生效，重给一次）。
 16. 再跑腿：杂货铺（集镇小道 e）buy shi he，酒铺 buy jitui，put jitui in shi he，give shi he to wu shi。
 17. bai wu shi，cha wu shi；九项功夫各学到 5 级：
     dodge force parry strike sword taiyi-jian taiyi-shengong taiyi-you taiyi-zhang。
 18. 激发：jifa force taiyi-shengong / dodge taiyi-you / strike taiyi-zhang / sword taiyi-jian /
     parry taiyi-jian。实测连续快速 jifa 会提示「你正忙着呢，现在切换不了任何功夫。」，要逐条间隔。
     然后 bei taiyi-zhang。
 19. 尚武堂再次 fight wu shi。
 20. wield jian，lian sword 1，领悟绝招「八方风雨」（perform sword.bafang）。
 21. 正厅 ask 闯荡江湖 -> 杀虎：出庄 s;s;s 到缓坡，climb down 回未明谷，w 到树林。
     第一次实测没有先 kill，只 perform sword.bafang，被老虎打晕，醒来在东厢房；
     第二次 kill lao hu 后 perform sword.bafang 两次，老虎死了。
 22. 回正厅 ask 闯荡江湖 -> 藏书阁（尚武堂 n）：get book from shujia，read book for 1。
 23. 正厅 ask 闯荡江湖 -> walk -c，walk xzl 到杏子林见游鲲翼。
 24. changegift <膂力> <悟性> <根骨> <身法> <福缘> <容貌>，只能改一次。
     必须显式传入 --gift，否则脚本停在这里，不替角色决定属性。
 25. 道别：任务要求「请输入chat* bye you」，随后 jq 要求「qq* visit」。
     这两条是任务指定的动作，脚本只在对应阶段发送，其余任何发言指令一律拒绝。
 26. 杏子林 s 到车马行，gu <目的地>，qu <目的地> 两次（第二次是确认「今日一别，再不能回」），
     到站后 xia。顾清和实测目的地是长安，落在三秦客栈，车夫给了路引。

出村检查点：下车后所在房间不再属于柳秀山庄（实测为三秦客栈），并核对 i 中是否有路引。

未实测、脚本保守处理的分支：
  - 女性角色的浴室（地图上有女浴室）：只实测了男性角色的男浴室，女性时脚本停下。
  - 学习过程中精神不足的提示：12-29 日志里没有出现，脚本在技能长时间不涨时停下。
  - 从扬州等其他目的地下车后的房间名：只实测了长安。

CLI（数据目录默认仓库根目录，可用 OPENXKX_DIR 指定以支持多号隔离）：
  OPENXKX_DIR=/path python3 -m quests.newbie_village status
  OPENXKX_DIR=/path python3 -m quests.newbie_village plan
  OPENXKX_DIR=/path python3 -m quests.newbie_village run [--gift "22 20 22 16 30 20"] [--dest changan] [--dry-run]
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
SPEECH_RE = re.compile(r"^\s*(chat|qq|rumou?r|say|tell|shout|reply|whisper|emote|party|menpai|family)\b", re.I)
QUEST_SPEECH = {"chat* bye you", "qq* visit"}

VILLAGE_ROOMS = {
    "未明谷", "乱石阵", "树林", "青石桥头", "缓坡", "集镇小道", "山庄大门", "长廊", "岩桂花园",
    "柳秀山庄正厅", "尚武堂", "藏书阁", "东厢房", "西厢房", "男浴室", "女浴室", "票号", "当铺",
    "药铺", "铁匠铺", "杂货铺", "酒铺", "杏子林", "车马行",
}

BASIC_SKILLS = ["force", "dodge", "parry", "strike", "sword"]
SPECIAL_SKILLS = ["taiyi-shengong", "taiyi-you", "taiyi-zhang", "taiyi-jian"]
LEARN_ORDER = ["force", "taiyi-shengong", "dodge", "parry", "strike", "sword",
               "taiyi-you", "taiyi-zhang", "taiyi-jian"]
JIFA = ["jifa force taiyi-shengong", "jifa dodge taiyi-you", "jifa strike taiyi-zhang",
        "jifa sword taiyi-jian", "jifa parry taiyi-jian"]
TARGET_LEVEL = 5.0

# (阶段, jq 关键字)。顺序从后往前匹配，避免「再次比武」被「比武」抢先。
STAGE_PATTERNS = [
    ("leave_carriage", ["车马行坐马车", "坐马车离开"]),
    ("qq_visit", ["qq* visit"]),
    ("farewell_xingzilin", ["杏子林"]),
    ("library", ["藏书阁"]),
    ("tiger", ["老虎"]),
    ("learn_bafang", ["八方风雨", "绝招"]),
    ("fight_again", ["再次比武"]),
    ("bei", ["bei taiyi-zhang", "空手"]),
    ("jifa", ["激发"]),
    ("learn", ["学习武师", "所有基本功夫"]),
    ("bai_after_errand", ["bai wushi,查看", "查看武师技能"]),
    ("errand_food", ["食盒", "鸡腿"]),
    ("errand_sword", ["钢剑", "烧刀子"]),
    ("bai", ["拜师学艺"]),
    ("ask_after_heal", ["伤治好"]),
    ("medicine", ["药铺", "买药"]),
    ("bank", ["票号"]),
    ("ask_after_sleep", ["闯荡江湖！"]),
    ("sleep", ["睡一觉", "厢房睡"]),
    ("fight", ["比武"]),
    ("dress", ["穿上衣服"]),
    ("bath", ["洗澡", "浴室"]),
    ("follow", ["follow a shu"]),
    ("ask_master", ["依次打听"]),
    ("give_hulu", ["give hulu"]),
    ("knock_again", ["再次敲门"]),
    ("ask_yahuan", ["yahuan", "丫鬟"]),
    ("knock", ["敲门"]),
    ("find_village", ["一问究竟"]),
    ("leave_valley", ["离开未明谷"]),
    ("explore", ["探索未明谷"]),
    ("eat_drink", ["喝饱吃足"]),
    ("check_hp", ["hp命令"]),
]

PLAN_STEPS = [
    "jq 判断阶段；hp 检查。",
    "未明谷：look river，get hulu，fill hulu，drink hulu，get ye guo / eat ye guo，直到吃饱喝足。",
    "探索：e;w、w;e、s;n 回到未明谷。",
    "look path，climb up 到缓坡；n;n;n 到山庄大门。",
    "knock gate，ask ya huan about 葫芦，knock gate 进庄；到正厅 give hulu to you kunyi。",
    "ask you kunyi about here / name / 葫芦 / 闯荡江湖；follow a shu，到男浴室 follow none。",
    "remove all，bath，wear cloth，wear shoes，wear jin nang；回正厅 ask 闯荡江湖。",
    "尚武堂 fight wu shi；东厢房 sleep；正厅 ask 闯荡江湖。",
    "出庄（长廊 open gate;s），山庄大门 e 票号 qu 1 gold；集镇小道 ne 药铺 buy/eat jinchuang yao；knock gate 回庄。",
    "正厅 ask 闯荡江湖；尚武堂 bai wu shi；买钢剑、烧刀子交给武师；买食盒、鸡腿 put jitui in shi he 交给武师。",
    "bai wu shi，cha wu shi，九项功夫学到 5 级；逐条 jifa；bei taiyi-zhang；再次 fight wu shi。",
    "wield jian，lian sword 1 领悟八方风雨；正厅 ask 闯荡江湖。",
    "去未明谷树林：wield jian，kill lao hu，perform sword.bafang；回正厅 ask 闯荡江湖。",
    "藏书阁 get book from shujia，read book for 1；正厅 ask 闯荡江湖。",
    "walk xzl 到杏子林；changegift（需 --gift）；chat* bye you；qq* visit。",
    "杏子林 s 车马行，gu <dest>，qu <dest> 两次，到站 xia；核对已离开柳秀山庄并检查路引。",
]


class VillageError(Exception):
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


def clean_jq(text):
    lines = []
    for line in strip_ansi(text).splitlines():
        s = line.strip()
        if not s or s == ">" or s.startswith("【北侠QQ群】") or s.startswith("> 【北侠QQ群】") \
                or s.startswith("【谣言】") or s.startswith("> 【谣言】") or s.startswith("【闲聊】"):
            continue
        lines.append(s)
    return "\n".join(lines)


def classify_stage(jq_text):
    t = clean_jq(jq_text)
    for stage, keys in STAGE_PATTERNS:
        if any(k in t for k in keys):
            return stage
    return None


def parse_skills(text):
    out = {}
    for m in re.finditer(r"\(([a-z\-]+)\)\s*│[^│]*│\s*([\d.]+)\s*/", strip_ansi(text)):
        out[m.group(1)] = float(m.group(2))
    return out


def parse_gender(score_text):
    m = re.search(r"性别：\s*(男|女)", strip_ansi(score_text))
    return m.group(1) if m else None


def parse_hp(text):
    t = strip_ansi(text)
    out = {}
    for key in ("食物", "饮水", "精神", "气血", "潜能", "经验"):
        m = re.findall(r"【%s】\s*(\d+)\s*(?:/\s*(\d+))?" % key, t)
        if m:
            out[key] = int(m[-1][0])
            if m[-1][1]:
                out[key + "上限"] = int(m[-1][1])
    return out


def has_luyin(inv_text):
    return "路引" in strip_ansi(inv_text)


def validate_gift(gift):
    parts = gift.split()
    if len(parts) != 6 or not all(p.isdigit() for p in parts):
        raise VillageError("changegift 需要 6 个整数：膂力 悟性 根骨 身法 福缘 容貌")
    nums = [int(p) for p in parts]
    if sum(nums[:4]) != 80 or any(n < 10 or n > 30 for n in nums[:4]):
        raise VillageError("前四项总和须为 80，每项 10–30")
    if any(n < 10 or n > 30 for n in nums[4:]):
        raise VillageError("福缘、容貌须在 10–30")
    return nums


class VillageBot:
    def __init__(self, bot, data_dir=None, sleep=time.sleep, log=None, gift=None,
                 dest="changan", max_minutes=60):
        self.bot = bot
        self.data_dir = data_dir or DATA_DIR
        self.sleep = sleep
        self._log = log
        self.gift = gift
        self.dest = dest
        self.sent = []
        self.room = None
        self.deadline = time.time() + max_minutes * 60 if max_minutes else None

    def log(self, msg):
        if self._log:
            self._log(msg)
        try:
            os.makedirs(self.data_dir, exist_ok=True)
            with open(os.path.join(self.data_dir, "newbie_village.log"), "a", encoding="utf-8") as f:
                f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
        except OSError:
            pass

    def send(self, cmd, wait=3.0, quest_speech=False):
        if SPEECH_RE.match(cmd) and not (quest_speech and cmd in QUEST_SPEECH):
            raise VillageError("禁止发言指令: %s" % cmd)
        self.sent.append(cmd)
        self.log(">>> " + cmd)
        out = self.bot.send(cmd, wait=wait) or ""
        if "系统喘气中" in out or "你说话太快" in out:
            self.sleep(2.0)
            out = self.bot.send(cmd, wait=wait) or ""
        name = room_name(out)
        if name:
            self.room = name
        return out

    def look(self):
        out = self.send("look")
        self.room = room_name(out) or self.room
        return out

    def jq(self):
        return self.send("jq", wait=3.5)

    def stage(self):
        return classify_stage(self.jq())

    def walk(self, steps):
        out = ""
        for d in steps:
            out = self.send(d)
        return out

    # ---------------- navigation ----------------
    def exit_manor(self):
        """从庄内走到山庄大门。长廊南边的大门要先 open gate。"""
        for _ in range(8):
            self.look()
            if self.room == "山庄大门":
                return
            if self.room in ("尚武堂", "藏书阁"):
                self.send("s")
            elif self.room in ("东厢房", "西厢房"):
                self.send("w" if self.room == "东厢房" else "e")
            elif self.room == "男浴室":
                self.send("s")
            elif self.room in ("柳秀山庄正厅", "岩桂花园"):
                self.send("s")
            elif self.room == "长廊":
                out = self.send("s")
                if "没有出路" in out or "撞在墙" in out:
                    self.send("open gate")
                    self.send("s")
            else:
                raise VillageError("不知道如何从 %s 出庄" % self.room)
        raise VillageError("出庄步数过多")

    def enter_manor(self):
        """从山庄大门外 knock gate 进庄。"""
        self.look()
        if self.room != "山庄大门":
            raise VillageError("不在山庄大门（当前 %s）" % self.room)
        self.send("knock gate", wait=4.0)
        self.send("n")
        self.look()
        if self.room != "长廊":
            self.send("knock gate", wait=4.0)
            self.send("n")
            self.look()
        if self.room != "长廊":
            raise VillageError("敲门后未能进入长廊（当前 %s）" % self.room)

    def goto_outside(self, target):
        """到庄外地点：集镇小道、票号、药铺、酒铺、铁匠铺、杂货铺、缓坡。"""
        self.look()
        if self.room in ("长廊", "岩桂花园", "柳秀山庄正厅", "尚武堂", "藏书阁", "东厢房", "西厢房", "男浴室"):
            self.exit_manor()
        if self.room == target:
            return
        if self.room == "票号":
            self.send("w")
        elif self.room == "当铺":
            self.send("e")
        elif self.room == "药铺":
            self.send("sw")
        elif self.room == "酒铺":
            self.send("nw")
        elif self.room == "铁匠铺":
            self.send("e")
        elif self.room == "杂货铺":
            self.send("w")
        elif self.room == "杏子林":
            self.send("e")
        elif self.room == "车马行":
            self.send("n")
            self.send("e")
        # 现在应在 山庄大门 / 集镇小道 / 缓坡
        for _ in range(4):
            self.look()
            if self.room == "集镇小道":
                break
            if self.room == "山庄大门":
                self.send("s")
            elif self.room == "缓坡":
                self.send("n")
            else:
                break
        if target == "集镇小道":
            return
        if target == "山庄大门":
            self.send("n")
        elif target == "缓坡":
            self.send("s")
        elif target == "票号":
            self.send("n")
            self.send("e")
        elif target == "药铺":
            self.send("ne")
        elif target == "酒铺":
            self.send("se")
        elif target == "铁匠铺":
            self.send("w")
        elif target == "杂货铺":
            self.send("e")
        else:
            raise VillageError("未知目的地 " + target)
        self.look()
        if self.room != target:
            raise VillageError("未能到达 %s（当前 %s）" % (target, self.room))

    def goto_inside(self, target):
        self.look()
        if self.room == target:
            return
        if self.room not in ("长廊", "岩桂花园", "柳秀山庄正厅", "尚武堂", "藏书阁", "东厢房", "西厢房", "男浴室"):
            self.goto_outside("山庄大门")
            self.enter_manor()
        for _ in range(8):
            self.look()
            if self.room == target:
                return
            if self.room == "男浴室":
                self.send("s")
            elif self.room in ("东厢房", "西厢房"):
                self.send("w" if self.room == "东厢房" else "e")
            elif self.room == "长廊":
                self.send("n")
            elif self.room == "岩桂花园":
                self.send("n")
            elif self.room == "柳秀山庄正厅":
                if target in ("尚武堂", "藏书阁"):
                    self.send("n")
                elif target == "东厢房":
                    self.send("e")
                elif target == "男浴室":
                    self.send("e")
                else:
                    self.send("s")
            elif self.room == "尚武堂":
                self.send("n" if target == "藏书阁" else "s")
            elif self.room == "藏书阁":
                self.send("s")
            else:
                raise VillageError("不知道如何从 %s 到 %s" % (self.room, target))
        raise VillageError("未能到达 %s（当前 %s）" % (target, self.room))

    def ask_master(self):
        self.goto_inside("柳秀山庄正厅")
        return self.send("ask you kunyi about 闯荡江湖", wait=4.0)

    # ---------------- stages ----------------
    def do_eat_drink(self):
        self.send("look river")
        inv = self.send("i")
        if "葫芦" not in strip_ansi(inv):
            self.send("get hulu")
        for _ in range(6):
            self.send("fill hulu")
            done = False
            for _ in range(6):
                out = self.send("drink hulu")
                if "吃饱喝足" in out:
                    done = True
                    break
            self.send("get ye guo")
            out = self.send("eat ye guo")
            if done or "吃饱喝足" in out:
                return
            hp = parse_hp(self.send("hp"))
            if hp.get("饮水", 0) >= hp.get("饮水上限", 300) and hp.get("食物", 0) >= hp.get("食物上限", 300):
                return
        raise VillageError("多次吃喝后仍未吃饱喝足")

    def do_explore(self):
        for a, b in (("e", "w"), ("w", "e"), ("s", "n")):
            self.send(a)
            self.send(b)
        self.look()

    def do_leave_valley(self):
        self.send("look path")
        for _ in range(4):
            self.send("climb up", wait=6.0)
            self.sleep(3.0)
            self.look()
            if self.room == "缓坡":
                return
        raise VillageError("climb up 后未到缓坡")

    def do_find_village(self):
        self.look()
        if self.room == "缓坡":
            self.walk(["n", "n", "n"])
        self.look()
        if self.room != "山庄大门":
            raise VillageError("未到山庄大门（当前 %s）" % self.room)

    def do_knock(self):
        self.send("knock gate", wait=4.0)

    def do_ask_yahuan(self):
        self.send("knock gate", wait=4.0)
        self.send("ask ya huan about 葫芦", wait=4.0)

    def do_knock_again(self):
        self.send("knock gate", wait=4.0)
        self.look()

    def do_give_hulu(self):
        self.goto_inside("柳秀山庄正厅")
        self.send("give hulu to you kunyi", wait=4.0)

    def do_ask_master_intro(self):
        self.goto_inside("柳秀山庄正厅")
        for topic in ("here", "name", "葫芦", "闯荡江湖"):
            self.send("ask you kunyi about " + topic, wait=4.0)

    def do_follow(self):
        self.goto_inside("柳秀山庄正厅")
        self.send("follow a shu", wait=4.0)
        for _ in range(12):
            self.sleep(4.0)
            self.look()
            if self.room in ("男浴室", "女浴室"):
                break
        self.send("follow none")
        self.look()
        if self.room not in ("男浴室", "女浴室"):
            raise VillageError("跟随阿姝后未到浴室（当前 %s）" % self.room)

    def do_bath(self):
        gender = parse_gender(self.send("score"))
        if gender == "女":
            raise VillageError("女性角色的浴室流程未实测，停止")
        self.look()
        if self.room != "男浴室":
            raise VillageError("不在男浴室（当前 %s）" % self.room)
        self.send("remove all")
        out = self.send("bath", wait=5.0)
        for _ in range(8):
            if "洗完了澡" in out:
                return
            self.sleep(4.0)
            out = self.send("look", wait=3.0) + out
        raise VillageError("没有看到洗澡完成提示")

    def do_dress(self):
        for c in ("wear cloth", "wear shoes", "wear jin nang", "wear all"):
            self.send(c)
        self.ask_master()

    def do_fight(self):
        self.goto_inside("尚武堂")
        self.send("fight wu shi", wait=6.0)
        for _ in range(20):
            self.sleep(3.0)
            out = self.send("hp")
            if "战斗" not in out:
                break

    def do_sleep(self):
        self.goto_inside("东厢房")
        self.send("sleep", wait=4.0)
        for _ in range(15):
            self.sleep(4.0)
            out = self.send("hp")
            if "一觉醒来" in out or "精神抖擞" in out:
                return
        raise VillageError("睡觉后没有醒来提示")

    def do_bank(self):
        self.goto_outside("票号")
        self.send("chazhang")
        self.send("qu 1 gold")

    def do_medicine(self):
        self.goto_outside("药铺")
        self.send("buy jinchuang yao")
        self.send("eat jinchuang yao")

    def do_bai(self):
        self.goto_inside("尚武堂")
        self.send("bai wu shi", wait=4.0)

    def do_errand_sword(self):
        inv = strip_ansi(self.send("i"))
        if "烧刀子" not in inv:
            self.goto_outside("酒铺")
            self.send("buy shaodaozi")
        inv = strip_ansi(self.send("i"))
        if "钢剑" not in inv:
            self.goto_outside("铁匠铺")
            self.send("buy gang jian")
        self.goto_inside("尚武堂")
        inv = strip_ansi(self.send("i"))
        if "钢剑" in inv:
            self.send("give gang jian to wu shi", wait=4.0)
        for _ in range(2):
            inv = strip_ansi(self.send("i"))
            if "烧刀子" not in inv:
                break
            self.send("give shaodaozi to wu shi", wait=4.0)

    def do_errand_food(self):
        inv = strip_ansi(self.send("i"))
        if "食盒" not in inv:
            self.goto_outside("杂货铺")
            self.send("buy shi he")
        inv = strip_ansi(self.send("i"))
        if "烤鸡腿" not in inv and "鸡腿" not in inv:
            self.goto_outside("酒铺")
            self.send("buy jitui")
        self.send("put jitui in shi he")
        self.goto_inside("尚武堂")
        self.send("give shi he to wu shi", wait=4.0)

    def do_bai_after_errand(self):
        self.goto_inside("尚武堂")
        self.send("bai wu shi", wait=4.0)
        self.send("cha wu shi")

    def do_learn(self):
        self.goto_inside("尚武堂")
        stagnant = 0
        for _ in range(80):
            if self.deadline and time.time() > self.deadline:
                raise VillageError("达到 --max-minutes 上限")
            skills = parse_skills(self.send("cha"))
            todo = [s for s in LEARN_ORDER if skills.get(s, 0) < TARGET_LEVEL]
            if not todo:
                return skills
            before = skills.get(todo[0], 0)
            self.send("xue wu shi for %s 1" % todo[0], wait=4.0)
            after = parse_skills(self.send("cha")).get(todo[0], 0)
            if after <= before:
                stagnant += 1
                if stagnant >= 6:
                    raise VillageError("学习 %s 长时间没有进步（精神不足等情况未实测），停止" % todo[0])
                self.sleep(3.0)
            else:
                stagnant = 0
        raise VillageError("学习次数过多")

    def do_jifa(self):
        for c in JIFA:
            for _ in range(3):
                out = self.send(c, wait=4.0)
                if "正忙" not in out:
                    break
                self.sleep(3.0)
            self.sleep(1.5)

    def do_bei(self):
        self.send("bei taiyi-zhang", wait=4.0)

    def do_learn_bafang(self):
        self.goto_inside("尚武堂")
        self.send("wield jian")
        for _ in range(10):
            out = self.send("lian sword 1", wait=6.0)
            if "八方风雨" in out:
                return
        raise VillageError("练习多次仍未领悟八方风雨")

    def do_tiger(self):
        self.goto_outside("缓坡")
        for _ in range(3):
            self.send("climb down", wait=8.0)
            self.sleep(3.0)
            self.look()
            if self.room == "未明谷":
                break
        self.send("w")
        self.look()
        if self.room != "树林":
            self.send("w")
            self.look()
        if self.room != "树林":
            raise VillageError("未到未明谷树林（当前 %s）" % self.room)
        self.send("wield jian")
        self.send("kill lao hu", wait=4.0)
        for _ in range(12):
            out = self.send("perform sword.bafang", wait=8.0)
            if "老虎死了" in out or "手刃了恶虎" in out:
                return
            if "眼前一黑" in out:
                raise VillageError("被老虎打晕，醒来后请重新运行")
            self.sleep(3.0)
        look = self.send("look")
        if "老虎(Lao hu)" not in look:
            return
        raise VillageError("老虎仍未死亡")

    def do_library(self):
        self.goto_inside("藏书阁")
        self.send("look shujia")
        self.send("get book from shujia")
        self.send("read book for 1", wait=4.0)

    def do_xingzilin(self):
        self.send("walk -c")
        self.send("walk xzl", wait=6.0)
        for _ in range(15):
            self.sleep(3.0)
            self.look()
            if self.room == "杏子林":
                return
        raise VillageError("walk xzl 后未到杏子林（当前 %s）" % self.room)

    def do_changegift(self):
        self.look()
        if self.room != "杏子林":
            raise VillageError("changegift 需要在杏子林（当前 %s）" % self.room)
        if not self.gift:
            raise VillageError("需要 --gift \"膂力 悟性 根骨 身法 福缘 容貌\"，changegift 只能用一次，脚本不代为决定")
        nums = validate_gift(self.gift)
        out = self.send("changegift " + " ".join(str(n) for n in nums), wait=4.0)
        if "成功" not in out and "chat* bye you" not in out:
            raise VillageError("changegift 回复未确认成功")

    def do_farewell(self):
        self.send("chat* bye you", wait=4.0, quest_speech=True)

    def do_qq_visit(self):
        self.send("qq* visit", wait=4.0, quest_speech=True)

    def do_leave(self):
        self.look()
        if self.room == "杏子林":
            self.send("s")
        self.look()
        if self.room != "车马行":
            raise VillageError("不在车马行（当前 %s）" % self.room)
        self.send("gu " + self.dest, wait=4.0)
        self.send("qu " + self.dest, wait=4.0)
        self.send("qu " + self.dest, wait=5.0)
        for _ in range(20):
            self.sleep(3.0)
            out = self.send("xia", wait=4.0)
            self.look()
            if self.room and self.room not in ("马车", "车马行"):
                inv = self.send("i")
                return {"room": self.room, "left_village": self.room not in VILLAGE_ROOMS,
                        "luyin": has_luyin(inv), "xia": strip_ansi(out)[:200]}
        raise VillageError("马车未能到达 " + self.dest)

    # ---------------- public ----------------
    def status(self):
        self.look()
        jq = self.jq()
        return {"room": self.room, "stage": classify_stage(jq), "jq": clean_jq(jq)[:400],
                "hp": parse_hp(self.send("hp"))}

    def run(self, dry_run=False, max_steps=60):
        result = {"ok": False, "steps": []}
        st = self.status()
        result["start"] = st
        if dry_run:
            result["ok"] = True
            result["plan"] = PLAN_STEPS
            return result
        stage = st["stage"]
        last = None
        same = 0
        for _ in range(max_steps):
            if self.deadline and time.time() > self.deadline:
                raise VillageError("达到 --max-minutes 上限")
            if stage is None:
                self.look()
                if self.room and self.room not in VILLAGE_ROOMS and self.room != "马车":
                    break
                raise VillageError("无法从 jq 判断阶段（当前 %s）" % self.room)
            same = same + 1 if stage == last else 0
            if same >= 3:
                raise VillageError("阶段 %s 连续未推进，停止" % stage)
            last = stage
            self.log("stage " + stage)
            if stage in ("check_hp",):
                self.send("hp")
            elif stage == "eat_drink":
                self.do_eat_drink()
            elif stage == "explore":
                self.do_explore()
            elif stage == "leave_valley":
                self.do_leave_valley()
            elif stage == "find_village":
                self.do_find_village()
            elif stage == "knock":
                self.do_knock()
            elif stage == "ask_yahuan":
                self.do_ask_yahuan()
            elif stage == "knock_again":
                self.do_knock_again()
            elif stage == "give_hulu":
                self.do_give_hulu()
            elif stage == "ask_master":
                self.do_ask_master_intro()
            elif stage == "follow":
                self.do_follow()
            elif stage == "bath":
                self.do_bath()
            elif stage == "dress":
                self.do_dress()
            elif stage in ("fight", "fight_again"):
                self.do_fight()
            elif stage == "sleep":
                self.do_sleep()
            elif stage in ("ask_after_sleep", "ask_after_heal"):
                self.ask_master()
            elif stage == "bank":
                self.do_bank()
            elif stage == "medicine":
                self.do_medicine()
            elif stage == "bai":
                self.do_bai()
            elif stage == "errand_sword":
                self.do_errand_sword()
            elif stage == "errand_food":
                self.do_errand_food()
            elif stage == "bai_after_errand":
                self.do_bai_after_errand()
            elif stage == "learn":
                self.do_learn()
            elif stage == "jifa":
                self.do_jifa()
            elif stage == "bei":
                self.do_bei()
            elif stage == "learn_bafang":
                self.do_learn_bafang()
            elif stage == "tiger":
                self.do_tiger()
            elif stage == "library":
                self.do_library()
            elif stage == "farewell_xingzilin":
                self.look()
                if self.room != "杏子林":
                    self.do_xingzilin()
                else:
                    self.do_changegift()
            elif stage == "qq_visit":
                self.do_qq_visit()
            elif stage == "leave_carriage":
                result["leave"] = self.do_leave()
                break
            result["steps"].append(stage)
            if stage == "farewell_xingzilin" and self.room == "杏子林":
                # changegift 之后任务要求 chat* bye you
                self.do_farewell()
                result["steps"].append("farewell")
            stage = self.stage()
        self.look()
        result["end_room"] = self.room
        if "leave" in result:
            result["ok"] = bool(result["leave"].get("left_village"))
        else:
            result["ok"] = bool(self.room and self.room not in VILLAGE_ROOMS)
        return result


def main(argv=None):
    ap = argparse.ArgumentParser(description="新手山庄（柳秀山庄）主线")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("status")
    sub.add_parser("plan")
    rp = sub.add_parser("run")
    rp.add_argument("--gift", default=None, help="changegift 六项，例如 '22 20 22 16 30 20'")
    rp.add_argument("--dest", default="changan")
    rp.add_argument("--dry-run", action="store_true")
    rp.add_argument("--max-minutes", type=float, default=60)
    args = ap.parse_args(argv)
    if args.cmd == "plan":
        print(json.dumps({"plan": PLAN_STEPS}, ensure_ascii=False, indent=1))
        return 0
    if args.cmd not in ("status", "run"):
        ap.print_help()
        return 1
    from base.bot import Bot
    vb = VillageBot(Bot(), gift=getattr(args, "gift", None), dest=getattr(args, "dest", "changan"),
                    max_minutes=getattr(args, "max_minutes", 60))
    try:
        if args.cmd == "status":
            print(json.dumps(vb.status(), ensure_ascii=False, indent=1))
            return 0
        res = vb.run(dry_run=args.dry_run)
    except VillageError as e:
        res = {"ok": False, "error": str(e), "room": vb.room}
    res["sent"] = len(vb.sent)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if res.get("ok") else 2


if __name__ == "__main__":
    sys.exit(main())
