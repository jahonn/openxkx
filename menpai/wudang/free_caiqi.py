
#!/usr/bin/env python3
"""武当天柱峰下午夜/正午自由采气：不接门派任务、不消耗潜能、不战斗。

Wiki task/menpai：没有采气任务时，子午时辰同样可以采气，增加道家养生术
（以及可能的内力、精力上限），但不领任务奖励。
路线根据武当地图和 2026-12-25、2026-12-31 实测，经后门、南天门到天柱峰下。

  OPENXKX_DIR=/path python3 -m menpai.wudang.free_caiqi status
  OPENXKX_DIR=/path python3 -m menpai.wudang.free_caiqi run [--wait-minutes 10]
  OPENXKX_DIR=/path python3 -m menpai.wudang.free_caiqi home
"""
import argparse
import fcntl
import json
import os
import re
import signal
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from base.bot import Bot
from common.gps import norm_exits

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
OUT = [
    ("w", "右配殿"), ("w", "紫霄殿"), ("n", "后堂"), ("n", "前院"),
    ("n", "后院"), ("n", "后门"), ("nw", "南天门"), ("sed", "山路"),
    ("se", "山路"), ("swu", "乌鸦岭"), ("swd", "七星树"), ("s", "山路"),
    ("su", "朝天宫"), ("w", "一天门"), ("s", "会仙桥"), ("su", "天柱峰下"),
]
BACK = [
    ("nd", "会仙桥"), ("n", "一天门"), ("e", "朝天宫"), ("nd", "山路"),
    ("n", "七星树"), ("neu", "乌鸦岭"), ("ned", "山路"), ("nw", "山路"),
    ("nwu", "南天门"), ("se", "后门"), ("s", "后院"), ("s", "前院"),
    ("s", "后堂"), ("s", "紫霄殿"), ("e", "右配殿"), ("e", "客房"),
]
HOME = "客房"
PEAK = "天柱峰下"

# 三段同名山路按出口区分。
DANGER = re.compile(
    r"你(?:已经)?死了|^你的?眼前一黑|向你发动攻击|对你发动攻击|看起来想杀死你|"
    r"拦住你|拦住了你|挡住了你的去路|没有掌门的同意"
)
VERIFY = re.compile(r"fullme\.pkuxkx\.net/robot\.php|我看你是机器人吧")
BUSY = re.compile(r"你正忙着呢|你上一个动作还没有完成|你现在正忙|压根快不起来|你的动作还没有完成")
DONE = re.compile(r"另一番|进一步的理解|采气完毕|采气结束|完成了采气|睁开眼睛|睁开了眼睛|采气完成|收功")
GATHER_TIMEOUT = 150
GATHER_RECHECK = 20
REFUSED = re.compile(r"仅子午|只有子午|不是子午|不懂|不能采气|已经采过|刚刚采|什么？|每天子午|稍有嘈杂|你现在正忙")


class Stop(Exception):
    pass


def server(text):
    out = []
    for line in ANSI.sub("", text or "").splitlines():
        line = line.lstrip("> ").rstrip()
        if not line or line.startswith(">>>") or line.startswith("["):
            continue
        if re.match(r"^【", line) and not re.match(r"^【(?:精神|气血|食物|饮水|精力|内力)", line):
            continue
        if re.match(r"^[^│\s]{1,6}【", line) or re.search(r"(?:QQ群|谣言)】", line):
            continue
        out.append(line)
    return "\n".join(out)


def room(text):
    lines = server(text).splitlines()
    result = (None, frozenset())
    for i, line in enumerate(lines):
        m = re.match(r"^\s*([\u4e00-\u9fff]+)\s+-\s*(.*)$", line)
        if not m:
            continue
        block = re.sub(r"\s+", "", "".join(lines[i:i + 30]))
        ex = re.search(r"这里(?:明显的|唯一的)?(?:出口|方向)有([^。]*)。", block)
        if ex:
            result = (m.group(1), frozenset(norm_exits(ex.group(1))))
    return result


def build_graph():
    # 用索引节点区分同名山路。
    ids = [HOME] + ["o%d" % i for i in range(len(OUT))]
    names = {HOME: HOME}
    graph = {HOME: []}
    for i, (cmd, name) in enumerate(OUT):
        a, b = ids[i], ids[i + 1]
        names[b] = name
        graph.setdefault(b, [])
    for i, (cmd, name) in enumerate(OUT):
        graph[ids[i]].append((cmd, ids[i + 1]))
    back_ids = list(reversed(ids))
    for i, (cmd, name) in enumerate(BACK):
        assert names[back_ids[i + 1]] == name
        graph[back_ids[i]].append((cmd, back_ids[i + 1]))
    return names, graph


NAMES, GRAPH = build_graph()
MOUNTAIN = {
    frozenset(["nwu", "se"]): "o7",
    frozenset(["ned", "nw", "swu", "wu"]): "o8",
    frozenset(["e", "n", "su"]): "o11",
}


def locate(name, exits):
    if name == "客房":
        if set(exits) == {"w"}:
            return HOME
        raise Stop("不在东侧休息客房")
    if name == "山路":
        node = MOUNTAIN.get(frozenset(exits))
        if node:
            return node
        raise Stop("未知山路，停止移动")
    for k, v in NAMES.items():
        if v == name:
            return k
    raise Stop("当前位置不在采气路线上：%s" % name)


def path(start, target):
    from collections import deque
    q = deque([(start, [])])
    seen = {start}
    while q:
        cur, p = q.popleft()
        if cur == target:
            return p
        for cmd, nxt in GRAPH[cur]:
            if nxt not in seen:
                seen.add(nxt)
                q.append((nxt, p + [(cmd, nxt)]))
    raise Stop("没有可用路线")


def game_period(text):
    m = re.search(r"侠纪年[^\n]*?日\s*([^\s]+)时分", ANSI.sub("", text or ""))
    return m.group(1) if m else None


def is_open(period):
    return bool(period and any(k in period for k in ("正午", "午夜", "子时", "午时")))


def snapshot(hp, skills):
    from base.bot import Bot as B
    h = B.parse_hp(ANSI.sub("", hp or ""))
    s = B.parse_skills(ANSI.sub("", skills or ""))
    return {
        "exp": h.get("经验"), "pot": h.get("潜能"),
        "qi": h.get("气血"), "max_qi": h.get("气血上限"),
        "jing": h.get("精神"), "max_jing": h.get("精神上限"),
        "food": h.get("食物"), "food_max": h.get("食物上限"),
        "water": h.get("饮水"), "water_max": h.get("饮水上限"),
        "max_neili": h.get("内力上限"), "max_jingli": h.get("精力上限"),
        "taoism": s.get("taoism"),
        "tired": "疲倦" in ANSI.sub("", hp or ""),
    }


class FreeCaiqi:
    def __init__(self, bot, base, clock=time.time, sleep=time.sleep, max_minutes=20):
        self.bot = bot
        self.base = base
        self.clock = clock
        self.sleep = sleep
        self.deadline = clock() + max_minutes * 60
        self.stopping = False
        self.returning = False
        self.initial_pot = None

    def log(self, msg):
        line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
        print(line, flush=True)
        with open(os.path.join(self.base, "free_caiqi.log"), "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def check_stop(self):
        if self.returning:
            return
        if self.stopping or os.path.exists(os.path.join(self.base, "free_caiqi.stop")):
            raise Stop("收到停止请求")
        if self.clock() >= self.deadline:
            raise Stop("达到运行时限")

    def inspect(self, text):
        t = server(text)
        for line in t.splitlines():
            if VERIFY.search(line):
                raise Stop("游戏要求验证，停止操作")
            if DANGER.search(line):
                raise Stop("发现危险或阻拦：" + line[:120])
        return t

    def send(self, cmd):
        allowed = {"look", "hp", "skills", "time", "caiqi", "sleep"}
        dirs = {c for c, _ in OUT + BACK}
        if cmd not in allowed and cmd not in dirs:
            raise Stop("拒绝发送未授权指令：" + cmd)
        max_attempts = 20 if (self.returning and cmd in dirs) else 4
        busy_sleep = 3 if (self.returning and cmd in dirs) else 2
        for attempt in range(max_attempts):
            out = self.bot.send(cmd, wait=5.0, quiet=0.6) or ""
            t = self.inspect(out)
            captured = getattr(self, "_gather_capture", None)
            if captured is not None and cmd in ("hp", "skills"):
                captured.extend(l for l in t.splitlines() if DONE.search(l))
            if any(BUSY.search(l) for l in t.splitlines()) and cmd != "caiqi":
                self.sleep(busy_sleep)
                continue
            return t
        raise Stop("角色持续忙碌：" + cmd)

    def where(self):
        for _ in range(3):
            name, exits = room(self.send("look"))
            if name:
                return locate(name, exits)
            self.sleep(1)
        raise Stop("无法识别当前位置")

    def go(self, target):
        cur = self.where()
        replans = 0
        while cur != target:
            self.check_stop()
            cmd, nxt = path(cur, target)[0]
            t = self.send(cmd)
            name, exits = room(t)
            if name != NAMES[nxt]:
                actual = self.where()
            else:
                actual = locate(name, exits)
            if actual != nxt:
                replans += 1
                self.log("移动未按预期完成：%s -> %s，实际 %s" % (cmd, NAMES[nxt], NAMES[actual]))
                if replans > 2:
                    raise Stop("连续移动失败")
            cur = actual
        self.log("到达 " + NAMES[target])

    def state(self):
        req = ("exp", "pot", "qi", "max_qi", "jing", "max_jing", "food", "water")
        hp = ""
        for attempt in range(4):
            hp = self.send("hp")
            h = snapshot(hp, "")
            if all(h[k] is not None for k in req):
                break
            if attempt < 3:
                self.sleep(8 if "频繁" in hp else 2)
        skills = ""
        for attempt in range(4):
            skills = self.send("skills")
            if Bot.parse_skills(skills):
                break
            if attempt < 3:
                self.sleep(6 if ("刚查看过" in skills or "频繁" in skills) else 2)
        st = snapshot(hp, skills)
        missing = [k for k in req if st[k] is None]
        if missing:
            raise Stop("无法读取角色状态：" + ",".join(missing))
        if self.initial_pot is None:
            self.initial_pot = st["pot"]
        elif st["pot"] < self.initial_pot:
            raise Stop("检测到潜能下降：%s -> %s" % (self.initial_pot, st["pot"]))
        return st

    @staticmethod
    def _gained(before, after):
        if not before or not after:
            return True
        for k in ("taoism", "max_neili", "max_jingli"):
            b, a = before.get(k), after.get(k)
            if b is not None and a is not None and a > b:
                return True
        return False

    def gather(self, before=None):
        self._last_gather_state = None
        self._gather_reason = None
        self._gather_capture = []
        try:
            return self._gather(before)
        finally:
            self._gather_capture = None

    def _gather(self, before=None):
        out = self.send("caiqi")
        buf = out
        if any(REFUSED.search(l) for l in out.splitlines()):
            self.log("采气被拒绝：" + " | ".join(l for l in out.splitlines() if REFUSED.search(l)))
            self._gather_reason = "refused"
            return False
        # 他人和自己的完成提示可能完全相同；他人完成不能缩短本次采气的等待时限。
        started = self.clock()
        end = started + GATHER_TIMEOUT
        next_check = started + 80
        while self.clock() < end:
            if any(DONE.search(l) for l in buf.splitlines()):
                done_msg = " | ".join(l for l in buf.splitlines() if DONE.search(l))
                if before is not None:
                    self._gather_capture = []
                    st = self.state()
                    # 查询 hp/skills 期间也可能收到自身完成提示，保留这些消息。
                    pending = self._gather_capture
                    self._gather_capture = []
                    if self._gained(before, st):
                        self._last_gather_state = st
                        self.log("采气完成：" + done_msg)
                        return True
                    self.log("检测到采气完成提示但自身属性未变化，继续等待自身采气完成：" + done_msg)
                    buf = "\n".join(pending)
                    next_check = min(end, self.clock() + GATHER_RECHECK)
                    if buf:
                        continue
                else:
                    self.log("采气完成：" + done_msg)
                    return True
            elif before is not None and self.clock() >= next_check:
                # 底层客户端发指令前可能丢弃异步输出，定期核对自身属性作为兜底。
                self._gather_capture = []
                st = self.state()
                pending = self._gather_capture
                self._gather_capture = []
                if self._gained(before, st):
                    self._last_gather_state = st
                    detail = " | ".join(pending)
                    self.log("采气完成：" + (detail or "复查自身属性已增加"))
                    return True
                buf += "\n" + "\n".join(pending)
                next_check = self.clock() + GATHER_RECHECK
                if pending:
                    continue
            chunk = self.bot.wait_output(5.0, quiet=2.0) or ""
            t = self.inspect(chunk)
            buf += "\n" + t
            # 采气期间收到停止请求也先等当前动作结束，再返回安全房间。
        if before is not None:
            st = self.state()
            self._last_gather_state = st
            if self._gained(before, st):
                self.log("采气完成：最终复查自身属性已增加")
                return True
        self._gather_reason = "timeout"
        self.log("等待采气完成超时，未确认自身收益，记为失败")
        return False

    def run(self, wait_minutes=0, wait_at_peak=False):
        result = {"ok": False}
        start = self.where()
        before = self.state()
        result["before"] = before
        if start == HOME and before.get("tired"):
            self.send("sleep")
            self.sleep(3)
            before = self.state()
        if (before["qi"] < .8 * before["max_qi"] or before["jing"] < .8 * before["max_jing"]):
            raise Stop("气血或精神不足 80%，不出发")
        if before["food_max"] and before["water_max"]:
            if before["food"] < .4 * before["food_max"] or before["water"] < .4 * before["water_max"]:
                raise Stop("食物或饮水不足 40%，请先补给")
        wait_end = min(self.deadline, self.clock() + wait_minutes * 60)
        while True:
            self.check_stop()
            period = game_period(self.send("time"))
            if is_open(period) or wait_at_peak:
                break
            if self.clock() >= wait_end:
                self.log("当前不是子午时辰（%s），不出发" % period)
                result["reason"] = "outside_time"
                return result
            self.sleep(min(15, max(0, wait_end - self.clock())))
        danger = False
        try:
            self.go(NAMES_PEAK)
            period = game_period(self.send("time"))
            peak_wait_end = min(self.deadline, self.clock() + wait_minutes * 60)
            while not is_open(period) and wait_at_peak and self.clock() < peak_wait_end:
                self.check_stop()
                self.sleep(10)
                period = game_period(self.send("time"))
            if not is_open(period):
                result["reason"] = "outside_time"
                self.log("到达时已过子午时辰")
            else:
                result["ok"] = self.gather(before=before)
                if not result["ok"]:
                    result["reason"] = getattr(self, "_gather_reason", None) or "not_completed"
            after = getattr(self, "_last_gather_state", None) or self.state()
            result["after"] = after
            self.log("变化：" + json.dumps({
                k: [before[k], after[k]] for k in ("exp", "pot", "taoism", "max_neili", "max_jingli")
            }, ensure_ascii=False))
        except Stop as e:
            result["reason"] = str(e)
            self.log("停止：" + str(e))
            if "验证" in str(e):
                danger = True
        finally:
            if not danger:
                self.returning = True
                try:
                    self.go(HOME)
                    result["home"] = True
                except Stop as e:
                    result["home"] = False
                    self.log("未能确认返回客房：" + str(e))
        return result

    def home(self):
        self.returning = True
        self.go(HOME)
        return {"home": True}


NAMES_PEAK = "o%d" % (len(OUT) - 1)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("action", choices=["status", "run", "home"])
    p.add_argument("--wait-minutes", type=float, default=0)
    p.add_argument("--max-minutes", type=float, default=20)
    p.add_argument("--wait-at-peak", action="store_true", help="先到天柱峰下，再等待子午时辰")
    a = p.parse_args(argv)
    base = os.environ.get("OPENXKX_DIR")
    if not base:
        p.error("请设置 OPENXKX_DIR 指定角色目录")
    from menpai.wudang.sustain_practice import conflicting_bots
    conflicts = conflicting_bots()
    if conflicts:
        print("其他脚本正在控制该角色：%s" % conflicts)
        return 3
    lock = open(os.path.join(base, "sustain.lock"), "a+")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("sustain.lock 被占用")
        lock.close()
        return 3
    try:
        bot = Bot(min_gap=.8, quiet=.6, auto_reconnect=False)
        job = FreeCaiqi(bot, base, max_minutes=a.max_minutes)

        def term(signum, frame):
            job.stopping = True
        signal.signal(signal.SIGTERM, term)
        signal.signal(signal.SIGINT, term)
        if a.action == "status":
            result = {"period": game_period(job.send("time")), "state": job.state()}
        elif a.action == "home":
            result = job.home()
        else:
            result = job.run(wait_minutes=a.wait_minutes, wait_at_peak=a.wait_at_peak)
        print(json.dumps(result, ensure_ascii=False))
        if a.action == "run":
            return 0 if result.get("ok") and result.get("home") else 1
        return 0
    except Stop as e:
        print("停止：%s" % e)
        return 1
    finally:
        lock.close()


if __name__ == "__main__":
    sys.exit(main())
