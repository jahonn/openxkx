#!/usr/bin/env python3
"""通用零潜能基础练功脚本（新号可复用）。

两种模式都不消耗潜能：
  climb  扬州中央广场大榕树 ``climb tree``，免费练基本轻功，默认练到 50；
  read   休息室 / 客店 ``sleep`` + ``du shu for N`` 循环，免费读《说文解字》
         练读书写字，默认练到 101；出现「过于疲倦」自动睡觉。

共同特性：
  * 数据目录默认仓库根目录，可用 OPENXKX_DIR 指定，实现多号隔离；
  * 定期检查 hp：食物 / 饮水偏低时自动吃喝，必要时调用 common.fullme.solve_fullme；
  * ``--max-minutes`` 限时，到时安全退出；收到 SIGINT/SIGTERM 或发现停止文件
    free_train.stop 也会安全退出；循环在前台运行，不留后台进程；
  * 日志写入数据目录 free_train.log。

CLI:
  python3 common/free_train.py --mode climb [--target 50] [--max-minutes 60]
  python3 common/free_train.py --mode read [--target 101] [--read-count 8] [--max-minutes 60]
"""
import argparse
import os
import re
import signal
import sys
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

DEFAULT_TARGET = {"climb": 50.0, "read": 101.0}
SKILL_ID = {"climb": "dodge", "read": "literate"}


def data_dir():
    return os.environ.get("OPENXKX_DIR") or REPO_ROOT


def strip_ansi(text):
    return ANSI_RE.sub("", text or "")


def parse_hp(text):
    """解析 hp 输出：食物/饮水/精神/气血/精力 及上限。"""
    text = strip_ansi(text)
    d = {}
    for key in ("精神", "气血", "食物", "饮水", "精力", "内力", "潜能", "经验"):
        m = re.findall(r"【%s】\s*(-?\d+)\s*(?:/\s*(\d+))?" % key, text)
        if m:
            cur, mx = m[-1]
            d[key] = int(cur)
            if mx:
                d[key + "上限"] = int(mx)
    m = re.search(r"【状态】\s*([^│\n]+)", text)
    if m:
        d["状态"] = m.group(1).strip()
    return d


def parse_skill(text, skill_id):
    """从 skills 输出读取某技能等级，如 基本轻功(dodge) ... 23.09/50。"""
    text = strip_ansi(text)
    m = re.findall(r"\(%s\)\s*│[^│]*│\s*([0-9]+(?:\.[0-9]+)?)\s*/" % re.escape(skill_id), text)
    return float(m[-1]) if m else None


def classify_climb(text):
    t = strip_ansi(text)
    if "进步了" in t or "窍门" in t or "往上爬了一点" in t:
        return "ok"
    if "正忙着" in t or "正忙着呢" in t:
        return "busy"
    if "什么？" in t:
        return "no_tree"
    if "太累" in t or "没有力气" in t or "体力不支" in t:
        return "tired"
    if "fullme" in t and "robot.php" in t:
        return "fullme"
    return "other"


def classify_read(text):
    t = strip_ansi(text)
    if "会影响别的客人" in t:
        return "no_read_here"
    if "文盲" in t:
        return "illiterate"
    if "指令格式" in t:
        return "bad_format"
    if "过于疲倦" in t:
        return "tired"
    if "研读了" in t or "进步了" in t:
        return "ok"
    if "正忙着" in t:
        return "busy"
    if "没有这本书" in t or "你要读什么" in t:
        return "no_book"
    return "other"


def classify_sleep(text):
    t = strip_ansi(text)
    if "不是你能睡" in t or "不能在这里睡" in t or "没有床" in t:
        return "no_bed"
    if "醒来" in t:
        return "woke"
    if "梦乡" in t or "开始睡觉" in t or "躺" in t:
        return "asleep"
    if "睡不着" in t or "刚睡过" in t:
        return "cannot"
    return "other"


class StopRequested(Exception):
    pass


class FreeTrainer:
    def __init__(self, bot, mode="climb", target=None, max_minutes=None, data_dir_=None,
                 read_count=8, check_every=10, food_ratio=0.35, water_ratio=0.35,
                 eat_cmds=("eat jitui",), drink_cmds=("drink jiudai", "drink pot"),
                 fullme_solver=None, use_fullme=True, sleep=time.sleep, clock=time.time,
                 log=None, max_stall=30):
        if mode not in ("climb", "read"):
            raise ValueError("mode must be climb or read")
        self.bot = bot
        self.mode = mode
        self.target = float(target if target is not None else DEFAULT_TARGET[mode])
        self.max_minutes = max_minutes
        self.dir = data_dir_ or data_dir()
        self.read_count = read_count
        self.check_every = max(1, check_every)
        self.food_ratio = food_ratio
        self.water_ratio = water_ratio
        self.eat_cmds = tuple(eat_cmds)
        self.drink_cmds = tuple(drink_cmds)
        self.fullme_solver = fullme_solver
        self.use_fullme = use_fullme
        self.sleep = sleep
        self.clock = clock
        self._log = log
        self.max_stall = max_stall
        self.stop = False
        self.iterations = 0
        self.level = None
        self.skill_stale = False
        self.reason = None

    # ---------- logging ----------
    def log(self, msg):
        line = "[%s] [%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), self.mode, msg)
        if self._log:
            self._log(line)
        try:
            with open(os.path.join(self.dir, "free_train.log"), "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass

    def send(self, cmd, wait=4.0):
        return self.bot.send(cmd, wait=wait) or ""

    # ---------- stop conditions ----------
    def request_stop(self, *_):
        self.stop = True

    def time_up(self, start):
        return self.max_minutes is not None and (self.clock() - start) >= self.max_minutes * 60

    def stop_file(self):
        return os.path.exists(os.path.join(self.dir, "free_train.stop"))

    # ---------- status ----------
    def skill_level(self):
        out = self.send("skills", wait=5.0)
        if "刚查看过" in out:
            self.sleep(4)
            out = self.send("skills", wait=5.0)
        lvl = parse_skill(out, SKILL_ID[self.mode])
        self.skill_stale = lvl is None
        if lvl is not None:
            self.level = lvl
        return lvl

    def maintain(self):
        """检查食物 / 饮水 / 精神，必要时补给。返回 hp dict。"""
        hp = parse_hp(self.send("hp", wait=4.0))
        food, fmax = hp.get("食物"), hp.get("食物上限")
        water, wmax = hp.get("饮水"), hp.get("饮水上限")
        low_food = food is not None and fmax and food < fmax * self.food_ratio
        low_water = water is not None and wmax and water < wmax * self.water_ratio
        if low_food:
            for c in self.eat_cmds:
                out = self.send(c)
                self.log("eat: %s -> %s" % (c, " ".join(strip_ansi(out).split())[:60]))
        if low_water:
            for c in self.drink_cmds:
                out = self.send(c)
                self.log("drink: %s -> %s" % (c, " ".join(strip_ansi(out).split())[:60]))
                if "没有" not in out and "什么" not in out:
                    break
        if (low_food or low_water) and self.use_fullme:
            self.try_fullme()
        return hp

    def try_fullme(self):
        solver = self.fullme_solver
        if solver is None:
            try:
                from common import fullme
                solver = fullme.solve_fullme
            except Exception as e:  # pragma: no cover
                self.log("fullme unavailable: %s" % e)
                return False
        try:
            ok = bool(solver(self.bot))
        except Exception as e:
            self.log("fullme error: %s" % type(e).__name__)
            return False
        self.log("fullme -> %s" % ok)
        return ok

    def sleep_once(self, maxwait=120):
        out = self.send("sleep", wait=5.0)
        st = classify_sleep(out)
        if st == "no_bed":
            return "no_bed"
        if st == "cannot":
            self.sleep(10)
            return "cannot"
        end = self.clock() + maxwait
        buf = out
        while "醒来" not in buf and self.clock() < end:
            self.sleep(2)
            pull = getattr(self.bot, "pull", None)
            if pull:
                buf += pull() or ""
            if self.stop:
                break
        return "woke" if "醒来" in buf else "timeout"

    # ---------- loops ----------
    def run(self):
        start = self.clock()
        self.log("start target=%s max_minutes=%s dir=%s" % (self.target, self.max_minutes, self.dir))
        stall = 0
        try:
            self.maintain()
            self.skill_level()
            while True:
                if self.stop:
                    self.reason = "signal"
                    break
                if self.stop_file():
                    self.reason = "stop_file"
                    break
                if self.time_up(start):
                    self.reason = "max_minutes"
                    break
                if self.level is not None and self.level >= self.target:
                    self.reason = "target_reached"
                    break
                before = self.level
                status = self.step()
                self.iterations += 1
                if status in ("fatal",):
                    break
                # 每轮核对技能等级，到达目标后尽快停下；等级长时间不涨则安全退出。
                self.skill_level()
                if status == "no_progress":
                    stall += 1
                elif (not self.skill_stale and self.level is not None and before is not None
                      and self.level <= before and status == "ok"):
                    stall += 1
                elif status == "ok":
                    stall = 0
                if stall >= self.max_stall:
                    self.reason = "no_progress"
                    break
                if self.iterations % self.check_every == 0:
                    self.maintain()
                    self.log("progress level=%s iterations=%d" % (self.level, self.iterations))
        except StopRequested:
            self.reason = "signal"
        except KeyboardInterrupt:
            self.reason = "keyboard"
        finally:
            try:
                self.skill_level()
            except Exception:
                pass
            self.log("stop reason=%s level=%s iterations=%d" % (self.reason, self.level, self.iterations))
        return {"reason": self.reason, "level": self.level, "iterations": self.iterations}

    def step(self):
        return self.step_climb() if self.mode == "climb" else self.step_read()

    def step_climb(self):
        out = self.send("climb tree", wait=4.0)
        st = classify_climb(out)
        if st == "ok":
            return "ok"
        if st == "busy":
            self.sleep(2)
            return "busy"
        if st == "no_tree":
            room = self.send("look", wait=4.0)
            if "大榕树" not in room:
                self.reason = "not_at_tree"
                self.log("climb tree -> 什么？ and no 大榕树 here; stopping")
                return "fatal"
            return "no_progress"
        if st == "tired":
            self.sleep_once()
            return "tired"
        if st == "fullme":
            self.try_fullme()
            return "fullme"
        self.log("unexpected climb reply: %s" % " ".join(strip_ansi(out).split())[:100])
        return "no_progress"

    def step_read(self):
        out = self.send("du shu for %d" % self.read_count, wait=8.0)
        st = classify_read(out)
        if st == "ok":
            return "ok"
        if st == "tired":
            r = self.sleep_once()
            if r == "no_bed":
                self.reason = "no_bed"
                return "fatal"
            return "tired"
        if st == "busy":
            self.sleep(2)
            return "busy"
        if st in ("no_read_here", "illiterate", "bad_format", "no_book"):
            self.reason = st
            self.log("read stopped: %s" % st)
            return "fatal"
        self.log("unexpected read reply: %s" % " ".join(strip_ansi(out).split())[:100])
        return "no_progress"


def main(argv=None):
    ap = argparse.ArgumentParser(description="通用零潜能基础练功")
    ap.add_argument("--mode", choices=("climb", "read"), required=True)
    ap.add_argument("--target", type=float, default=None)
    ap.add_argument("--max-minutes", type=float, default=None)
    ap.add_argument("--read-count", type=int, default=8)
    ap.add_argument("--check-every", type=int, default=10)
    ap.add_argument("--no-fullme", action="store_true")
    args = ap.parse_args(argv)
    from base.bot import Bot
    trainer = FreeTrainer(Bot(), mode=args.mode, target=args.target, max_minutes=args.max_minutes,
                          read_count=args.read_count, check_every=args.check_every,
                          use_fullme=not args.no_fullme)
    signal.signal(signal.SIGTERM, trainer.request_stop)
    signal.signal(signal.SIGINT, trainer.request_stop)
    res = trainer.run()
    print(res)
    return 0


if __name__ == "__main__":
    sys.exit(main())
