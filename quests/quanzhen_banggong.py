#!/usr/bin/env python3
"""全真帮工（重阳宫宫门杂役道人扫地任务）模块化脚本。

依据顾清和 2026-12-29 10:41–17:53 实测（session.log）：共完成 9 轮，
每轮回到宫门时自动结算；17:53 再 ask 时杂役道人回复「你的经验够多了，去别处看看吧。」

实测流程：
  1. 重阳宫「宫门」找 全真教道长 杂役道人(Zayi daoren)，
     ask zayi daoren about job（只写 ask zayi 会回复「这里没有这个人。」）。
     接到任务时：「你去把从山下石阶到宫门的一段路去扫(sao)干净。」
     第一次接任务时「杂役道人给你一把大扫把。」
  2. 必须先 wield da saoba 把大扫把握在手中，否则 sao 回复「什么？」。
  3. 宫门 sd 下到第一段石阶。石阶共 7 段，下行依次：
       sd(宫门) -> s -> sd -> sd -> se -> s -> se -> se 到「西村口」。
     上行依次：nw(西村口) -> nw -> n -> nw -> nu -> nu -> n -> nu 回「宫门」。
     所有石阶房间都叫「石阶」，脚本用出口组合判断所在段：
       1 northup/south   2 southdown/north   3 northup/southdown  4 southeast/northup
       5 south/northwest 6 north/southeast   7 southeast/northwest/eastdown
  4. 每段反复 sao（约 30 秒一次），直到「这里已经被打扫的一尘不染了。」再往下走。
     清扫中移动会提示「你的动作还没有完成，不能移动。」；连续 sao 会提示「你正忙着呢。」
     宫门本身不能扫（sao 回复「什么？」）。
  5. 扫完最后一段后沿上行路线回宫门，逐段 sao 复核（已干净则直接「一尘不染」）。
     从第 1 段 nu 回宫门时自动结算：
       杂役道人说道：「这么快就打扫完了？后生可畏啊。」完成任务后，你被奖励了：经验、潜能……
  6. 补给：宫门 n;n;e;e;n 到「斋堂」，zuo 坐下吃饭，实测食物、饮水都回到 320。
     灶房 drink 实测回复「你身上也没有东西可以解渴。」，所以不用灶房喝水。

未实测、脚本里保守处理的分支：
  - 已接任务但身上没有大扫把时怎么补领：日志里没有出现，脚本会停下并报告。
  - 女性浴室等与本任务无关。
  - 经验上限的具体数值：只知道 17:53 出现「你的经验够多了」。

CLI（数据目录默认仓库根目录，可用 OPENXKX_DIR 指定以支持多号隔离）：
  OPENXKX_DIR=/path python3 -m quests.quanzhen_banggong status
  OPENXKX_DIR=/path python3 -m quests.quanzhen_banggong plan
  OPENXKX_DIR=/path python3 -m quests.quanzhen_banggong run [--rounds 1] [--dry-run] [--max-minutes 90]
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
EXIT_RE = re.compile(r"这里(?:明显的|唯一的)?(?:方向|出口)有\s*([^。\n]+)。")

JOB_CMD = "ask zayi daoren about job"
BROOM_ID = "da saoba"
GATE = "宫门"
STAIR = "石阶"
VILLAGE = "西村口"
DINING = "斋堂"

JOB_ASSIGNED = "扫(sao)干净"
JOB_CLOSED = "经验够多了"
REWARD_MARK = "这么快就打扫完了"
CLEAN = "一尘不染"
SWEEPING = "开始清扫"
BUSY = "你正忙着呢"
MOVE_BUSY = "动作还没有完成"
NO_BROOM_REPLY = "什么？"

# 出口组合 -> (段号, 下行方向, 上行方向)，全部来自 12-29 实测 look。
STAIR_EXITS = {
    frozenset({"northup", "south"}): (1, "s", "nu"),
    frozenset({"southdown", "north"}): (2, "sd", "n"),
    frozenset({"northup", "southdown"}): (3, "sd", "nu"),
    frozenset({"southeast", "northup"}): (4, "se", "nu"),
    frozenset({"south", "northwest"}): (5, "s", "nw"),
    frozenset({"north", "southeast"}): (6, "se", "n"),
    frozenset({"southeast", "northwest", "eastdown"}): (7, "se", "nw"),
}
DOWN_FROM_GATE = "sd"
UP_FROM_VILLAGE = "nw"
GATE_TO_DINING = ["n", "n", "e", "e", "n"]
DINING_TO_GATE = ["s", "w", "w", "s", "s"]
SUPPLY_THRESHOLD = 120

PLAN_STEPS = [
    "look：确认在重阳宫宫门、石阶或西村口；不在这些地方时停止，不自动赶路（去全真的路线未在本脚本中实测固化）。",
    "hp：食物或饮水低于 %d 时，先回宫门，n;n;e;e;n 到斋堂 zuo，再 s;w;w;s;s 回宫门。" % SUPPLY_THRESHOLD,
    "在宫门 ask zayi daoren about job；「你的经验够多了」表示任务已关闭，停止。",
    "i：确认有大扫把；wield da saoba。",
    "sd 下石阶，逐段 sao 到「一尘不染」再按出口下行，直到下一段是西村口。",
    "沿上行路线回宫门，逐段 sao 复核；回到宫门看到「这么快就打扫完了」即本轮完成。",
    "重复到指定轮数；全程前台运行，可用 --max-minutes 限制时长。",
]


class BanggongError(Exception):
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


def parse_exits(text):
    exits = None
    for m in EXIT_RE.finditer(strip_ansi(text)):
        exits = frozenset(x.strip() for x in re.split(r"[、,，]|和", m.group(1)) if x.strip())
    return exits


def stair_info(exits):
    if not exits:
        return None
    return STAIR_EXITS.get(frozenset(exits))


def classify_job(text):
    t = strip_ansi(text)
    if JOB_CLOSED in t:
        return "closed"
    if JOB_ASSIGNED in t or "大扫把" in t and "给你" in t:
        return "assigned"
    if "这里没有这个人" in t:
        return "no_npc"
    return "unknown"


def classify_sweep(text):
    t = strip_ansi(text)
    if CLEAN in t:
        return "clean"
    if BUSY in t:
        return "busy"
    if SWEEPING in t:
        return "sweeping"
    if re.search(r"^\s*什么？", t, re.M):
        return "cannot"
    return "other"


def parse_reward(text):
    t = strip_ansi(text)
    if REWARD_MARK not in t and "完成任务后，你被奖励了" not in t:
        return None
    out = {}
    for key in ("经验", "潜能", "江湖声望", "内力"):
        m = re.search(r"([零一二两三四五六七八九十百千万\d]+)点%s" % key, t)
        if m:
            out[key] = m.group(1)
    m = re.search(r"入门任务获得了([零一二两三四五六七八九十百千万\d]+)点经验", t)
    if m:
        out["累计入门任务经验"] = m.group(1)
    return out


def parse_hp(text):
    t = strip_ansi(text)
    out = {}
    for key in ("食物", "饮水", "潜能", "经验"):
        m = re.findall(r"【%s】\s*(\d+)" % key, t)
        if m:
            out[key] = int(m[-1])
    return out


def has_broom(inv_text):
    return "大扫把" in strip_ansi(inv_text)


def broom_wielded(inv_text):
    for line in strip_ansi(inv_text).splitlines():
        if "大扫把" in line and "[主兵]" in line:
            return True
    return False


def is_fullme_challenge(text):
    t = strip_ansi(text)
    if "工号" in t:
        return False
    return "robot.php" in t or "怎么又是你" in t or "我看你是机器人吧" in t


class BanggongBot:
    def __init__(self, bot, data_dir=None, fullme_solver=None, sleep=time.sleep, log=None,
                 max_minutes=90):
        self.bot = bot
        self.data_dir = data_dir or DATA_DIR
        self.fullme_solver = fullme_solver
        self.sleep = sleep
        self._log = log
        self.sent = []
        self.room = None
        self.exits = None
        self.deadline = time.time() + max_minutes * 60 if max_minutes else None

    def log(self, msg):
        if self._log:
            self._log(msg)
        try:
            os.makedirs(self.data_dir, exist_ok=True)
            with open(os.path.join(self.data_dir, "quanzhen_banggong.log"), "a", encoding="utf-8") as f:
                f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
        except OSError:
            pass

    def check_time(self):
        if self.deadline and time.time() > self.deadline:
            raise BanggongError("达到 --max-minutes 上限，停止")

    def send(self, cmd, wait=4.0):
        if SPEECH_RE.match(cmd):
            raise BanggongError("禁止发言指令: %s" % cmd)
        self.sent.append(cmd)
        self.log(">>> " + cmd)
        out = self.bot.send(cmd, wait=wait) or ""
        if "系统喘气中" in out or "你说话太快" in out:
            self.sleep(2.0)
            out = self.bot.send(cmd, wait=wait) or ""
        name = room_name(out)
        if name:
            self.room = name
            ex = parse_exits(out)
            if ex:
                self.exits = ex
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
        out = self.send("look", wait=3.0)
        name = room_name(out)
        if name:
            self.room = name
        ex = parse_exits(out)
        if ex:
            self.exits = ex
        return out

    def move(self, direction):
        for _ in range(6):
            out = self.send(direction, wait=3.0)
            if MOVE_BUSY in out:
                self.sleep(8.0)
                continue
            return out
        raise BanggongError("移动 %s 一直提示动作未完成" % direction)

    # ---------------- supplies ----------------
    def goto_gate_up(self):
        """从石阶或西村口沿上行路线回到宫门。"""
        for _ in range(12):
            self.look()
            if self.room == GATE:
                return
            if self.room == VILLAGE:
                self.move(UP_FROM_VILLAGE)
                continue
            info = stair_info(self.exits)
            if self.room != STAIR or not info:
                raise BanggongError("无法从 %s 回到宫门" % self.room)
            self.move(info[2])
        raise BanggongError("回宫门步数过多")

    def ensure_supplies(self):
        hp = parse_hp(self.send("hp", wait=3.0))
        if hp.get("食物", 999) >= SUPPLY_THRESHOLD and hp.get("饮水", 999) >= SUPPLY_THRESHOLD:
            return hp
        self.log("supplies low %s; going to 斋堂" % hp)
        self.goto_gate_up()
        for d in GATE_TO_DINING:
            self.move(d)
        self.look()
        if self.room != DINING:
            raise BanggongError("未能到达斋堂（当前 %s）" % self.room)
        for _ in range(3):
            self.send("zuo", wait=3.0)
            hp = parse_hp(self.send("hp", wait=3.0))
            if hp.get("食物", 0) >= SUPPLY_THRESHOLD and hp.get("饮水", 0) >= SUPPLY_THRESHOLD:
                break
        for d in DINING_TO_GATE:
            self.move(d)
        self.look()
        if self.room != GATE:
            raise BanggongError("斋堂返回后未到宫门（当前 %s）" % self.room)
        return hp

    # ---------------- broom ----------------
    def ensure_broom(self):
        inv = self.send("i", wait=3.0)
        if not has_broom(inv):
            raise BanggongError("身上没有大扫把；补领方式未实测，停止")
        if not broom_wielded(inv):
            self.send("wield " + BROOM_ID, wait=3.0)
            inv = self.send("i", wait=3.0)
            if not broom_wielded(inv):
                raise BanggongError("大扫把未能握在手中")
        return True

    # ---------------- sweeping ----------------
    def sweep_here(self, max_sweeps=40):
        """在当前石阶反复 sao，直到一尘不染。返回清扫次数。"""
        n = 0
        cannot = 0
        while n < max_sweeps:
            self.check_time()
            out = self.send("sao", wait=34.0)
            kind = classify_sweep(out)
            if kind == "clean":
                return n
            if kind == "busy":
                self.sleep(6.0)
                continue
            if kind == "cannot":
                cannot += 1
                if cannot == 1:
                    self.ensure_broom()
                    continue
                raise BanggongError("sao 回复「什么？」，当前 %s" % self.room)
            n += 1
        raise BanggongError("本段石阶清扫次数过多")

    def sweep_down(self):
        """从宫门向下逐段清扫，直到下一段是西村口。"""
        self.look()
        if self.room == GATE:
            self.move(DOWN_FROM_GATE)
        visited = []
        for _ in range(12):
            self.look()
            if self.room == VILLAGE:
                self.move(UP_FROM_VILLAGE)
                self.look()
            if self.room != STAIR:
                raise BanggongError("下行时离开了石阶（当前 %s）" % self.room)
            info = stair_info(self.exits)
            if not info:
                raise BanggongError("无法识别石阶段（出口 %s）" % sorted(self.exits or []))
            self.sweep_here()
            visited.append(info[0])
            if info[0] == 7:
                return visited
            self.move(info[1])
        raise BanggongError("下行步数过多")

    def return_up(self):
        """从第 7 段沿上行路线回宫门，逐段复核；返回宫门回复文本。"""
        for _ in range(12):
            self.look()
            if self.room == GATE:
                return ""
            info = stair_info(self.exits)
            if self.room != STAIR or not info:
                raise BanggongError("上行时不在石阶（当前 %s）" % self.room)
            self.sweep_here()
            out = self.move(info[2])
            if parse_reward(out) is not None:
                return out
            if info[0] == 1:
                return out
        raise BanggongError("上行步数过多")

    # ---------------- public ----------------
    def status(self):
        self.look()
        hp = parse_hp(self.send("hp", wait=3.0))
        inv = self.send("i", wait=3.0)
        info = stair_info(self.exits) if self.room == STAIR else None
        return {
            "room": self.room,
            "exits": sorted(self.exits or []),
            "stair_segment": info[0] if info else None,
            "hp": hp,
            "has_broom": has_broom(inv),
            "broom_wielded": broom_wielded(inv),
        }

    def run(self, rounds=1, dry_run=False):
        result = {"ok": False, "rounds": []}
        self.look()
        if self.room not in (GATE, STAIR, VILLAGE):
            raise BanggongError("当前在 %s，不在重阳宫宫门/石阶/西村口；请先到宫门" % self.room)
        if dry_run:
            result["ok"] = True
            result["plan"] = PLAN_STEPS
            result["status"] = self.status()
            return result
        for r in range(rounds):
            self.check_time()
            self.ensure_supplies()
            self.goto_gate_up()
            job = classify_job(self.send(JOB_CMD, wait=4.0))
            if job == "closed":
                result["closed"] = "杂役道人：你的经验够多了，去别处看看吧。"
                result["ok"] = bool(result["rounds"])
                return result
            if job != "assigned":
                raise BanggongError("接任务回复无法识别: %s" % job)
            self.ensure_broom()
            visited = self.sweep_down()
            out = self.return_up()
            reward = parse_reward(out)
            if reward is None:
                self.look()
                reward = parse_reward(out)
            entry = {"round": r + 1, "segments": visited, "reward": reward}
            result["rounds"].append(entry)
            self.log("round %d reward=%s" % (r + 1, reward))
            if reward is None:
                raise BanggongError("回到宫门但没有看到任务奖励，停止检查")
        result["ok"] = True
        return result


def main(argv=None):
    ap = argparse.ArgumentParser(description="全真帮工（杂役道人扫地）")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("status")
    sub.add_parser("plan")
    rp = sub.add_parser("run")
    rp.add_argument("--rounds", type=int, default=1)
    rp.add_argument("--dry-run", action="store_true")
    rp.add_argument("--max-minutes", type=float, default=90)
    args = ap.parse_args(argv)
    if args.cmd == "plan":
        print(json.dumps({"plan": PLAN_STEPS}, ensure_ascii=False, indent=1))
        return 0
    if args.cmd not in ("status", "run"):
        ap.print_help()
        return 1
    from base.bot import Bot
    bb = BanggongBot(Bot(), max_minutes=getattr(args, "max_minutes", 90))
    try:
        if args.cmd == "status":
            print(json.dumps(bb.status(), ensure_ascii=False, indent=1))
            return 0
        res = bb.run(rounds=args.rounds, dry_run=args.dry_run)
    except BanggongError as e:
        res = {"ok": False, "error": str(e), "room": bb.room}
    res["sent"] = len(bb.sent)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if res.get("ok") else 2


if __name__ == "__main__":
    sys.exit(main())
