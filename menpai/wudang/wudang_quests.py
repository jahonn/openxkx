#!/usr/bin/env python3
"""Wudang newbie quest & training automation on top of bot.py.

CLI:
  wudang_quests.py zhenfa         # Run 五行阵 from 十方堂, return, and turn in
  wudang_quests.py loop [N]       # Run up to N newbie quests from 十方堂
  wudang_quests.py learn_guxu     # From 紫霄殿, learn taoism/literate/force/etc.
  wudang_quests.py drink          # From 十方堂 -> 龟泉 -> drink -> 十方堂
"""
import json, os, re, sys, time

# Sect bots live in menpai/wudang/, so the repository root is two levels up.
# Adding it to sys.path lets the script run both as "python3 -m menpai.wudang.wudang_quests"
# and directly as "python3 menpai/wudang/wudang_quests.py".
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from base.bot import Bot

ELEMS = ["金", "木", "水", "火", "土"]


def _load_char_name():
    """Chinese character name from account.json, used to recognise own 阵法 messages."""
    base = os.environ.get("OPENXKX_DIR") or REPO_ROOT
    try:
        with open(os.path.join(base, "account.json"), encoding="utf-8") as f:
            return (json.load(f).get("name") or "").strip()
    except (OSError, ValueError):
        return ""


CHAR_NAME = _load_char_name()
NAME_RE = re.escape(CHAR_NAME) if CHAR_NAME else r"\S+?"
# 正五行 (相生): 金生水，水生木，木生火，火生土，土生金
ZHENG = {"金": "水", "水": "木", "木": "火", "火": "土", "土": "金"}
# 反五行 (相克): 金克木，木克土，土克水，水克火，火克金
FAN = {"金": "木", "木": "土", "土": "水", "水": "火", "火": "金"}

XIAOCHANG_DIRS = [
    ("w", "e"),
    ("e", "w"),
    ("nw", "se"),
    ("ne", "sw"),
    ("sw", "ne"),
    ("se", "nw"),
]

# Drill ended badly.  Seen 2026-12-24 15:01:40:
#   你和清悟撞到了一起，两个人都受伤了，出去疗疗伤再回来演习阵法吧。
#   你站错了方位，整个五行阵全都乱套了，大家只好都停下来！
# None of these matched the old failure words (演练失败/阵法大乱/走错).
ZHENFA_FAIL_RE = re.compile(
    r"演练失败|阵法大乱|走错|站错了方位|全都乱套|撞到了一起|出去疗疗伤|只好都停下来"
)
ZHENFA_INJURY_RE = re.compile(r"撞到了一起|受伤|疗疗伤")
ZHENFA_DONE_RE = re.compile(r"演练到此结束|演练完毕|阵法演练完成")


def _wait_zhenfa_end(bot, handle_chunk, maxwait=90, quiet=30):
    """Keep reading drill output until DONE/FAIL, `quiet` s of silence, or maxwait."""
    end = time.time() + maxwait
    last = time.time()
    while time.time() < end:
        chunk = bot.pull()
        if chunk:
            st = handle_chunk(chunk)
            if st:
                return st
            if any(l.strip() and not l.strip().startswith(">>> ") for l in chunk.splitlines()):
                last = time.time()
        elif time.time() - last > quiet:
            print("[ZHENFA] drill silent; treating as ended", flush=True)
            return None
        time.sleep(0.15)
    print("[ZHENFA] gave up waiting for drill end", flush=True)
    return None


def do_zhenfa(bot, turn_in=True):
    """Assume standing at 十方堂. Enter a free 小校场, complete 阵法, return to 十方堂."""
    entered_back = None
    start_out = ""
    for go, back in XIAOCHANG_DIRS:
        out = bot.send(go, wait=3.0, quiet=0.8)
        if "小校场" not in out:
            continue
        start_out = bot.send("zhenfa", wait=3.5, quiet=1.0)
        if "正有人在演练阵法" in start_out or "已经有人" in start_out:
            bot.send(back, wait=2.5, quiet=0.6)
            continue
        entered_back = back
        break

    if not entered_back:
        print("[ZHENFA] No free 小校场 found", flush=True)
        return False

    rule = None       # "正" or "反"
    my_pos = None
    last_move_t = 0.0
    last_activity = time.time()
    try:
        bot.zhenfa_injured = False
        bot.zhenfa_status = None
    except Exception:
        pass

    def handle_chunk(text):
        nonlocal rule, my_pos, last_move_t, last_activity
        for raw in text.split("\n"):
            line = raw.strip()
            if not line or line.startswith(">>>"):
                continue
            last_activity = time.time()

            # Completion / failure
            if "演练到此结束" in line or "演练完毕" in line or "阵法演练完成" in line:
                print(f"[ZHENFA] DONE: {line}", flush=True)
                return "DONE"
            if ZHENFA_FAIL_RE.search(line):
                print(f"[ZHENFA] FAIL: {line}", flush=True)
                if ZHENFA_INJURY_RE.search(text):
                    try:
                        bot.zhenfa_injured = True
                    except Exception:
                        pass
                return "FAIL"

            # Rule updates from instructor announcements ONLY
            if "今天练『正五行阵』" in line or "按照『正五行阵』开始走位" in line or "变为『正五行阵』" in line:
                rule = "正"
            elif "今天练『反五行阵』" in line or "按照『反五行阵』开始走位" in line or "变为『反五行阵』" in line:
                rule = "反"

            # Initial position assignment: "<your character name>一会儿站在金位。"
            # Prefer the character's Chinese name from account.json ("name"); fall back
            # to matching any name when it is not configured.
            m_init = re.search(NAME_RE + r"一会儿站在(金|木|水|火|土)位", line)
            if m_init:
                target = m_init.group(1)
                print(f"[ZHENFA] INIT -> zouwei {target}", flush=True)
                bot._raw_send(f"zouwei {target}")
                my_pos = target
                last_move_t = time.time()
                continue

            # Step command from instructor:
            # "大家从自己现在的位置按照『正五行阵』的要求往下走一步。"
            # "大家从自己现在的位置按照『反五行阵』的要求往下走一步。"
            m_step = re.search(r"按照『(正|反)五行阵』的要求往下走一步", line)
            if m_step and my_pos:
                cur_rule = m_step.group(1)
                rule = cur_rule
                nxt = ZHENG[my_pos] if cur_rule == "正" else FAN[my_pos]
                print(f"[ZHENFA] STEP({cur_rule}) {my_pos}->{nxt} -> zouwei {nxt}", flush=True)
                bot._raw_send(f"zouwei {nxt}")
                my_pos = nxt
                last_move_t = time.time()
                continue

        return None

    status = handle_chunk(start_out)
    deadline = time.time() + 120
    while status is None and time.time() < deadline:
        chunk = bot.pull()
        if chunk:
            status = handle_chunk(chunk)
        else:
            if time.time() - last_activity > 25:
                print("[ZHENFA] timeout quiet 25s", flush=True)
                break
            time.sleep(0.15)

    # If the drill neither finished nor failed within the limits, it may still be
    # running: leaving is refused ("你正在演习阵法") and stray direction moves inside
    # 小校场 can put us on a wrong spot.  Keep listening instead of walking off.
    if status is None:
        status = _wait_zhenfa_end(bot, handle_chunk)
    try:
        bot.zhenfa_status = status
    except Exception:
        pass

    # Return to 十方堂
    back_out = bot.send(entered_back, wait=3.0, quiet=0.8)
    if "正在演习阵法" in back_out:
        print("[ZHENFA] still drilling after wait; listening for the end", flush=True)
        status2 = _wait_zhenfa_end(bot, handle_chunk, maxwait=90)
        status = status or status2
        try:
            bot.zhenfa_status = status
        except Exception:
            pass
        bot.send(entered_back, wait=3.0, quiet=0.8)
    if status == "DONE" and turn_in:
        time.sleep(1.0)
        res = bot.send("ask chongxu about success", wait=4.0, quiet=1.0)
        print(f"[TURNIN]\n{res.strip()}", flush=True)
        return True
    return status == "DONE"


def drink_guiquan(bot, from_room="shifang"):
    """Walk to 龟泉, drink, and return."""
    if from_room == "shifang":
        go = ["n", "n", "n", "e"]
        back = ["w", "s", "s", "s"]
    else:  # zixiao
        go = ["n", "n", "e"]
        back = ["w", "s", "s"]
    for d in go:
        bot.send(d, wait=2.5, quiet=0.6)
    out = bot.send("drink", wait=3.0, quiet=0.8)
    print(f"[DRINK] {out.strip()}", flush=True)
    for d in back:
        bot.send(d, wait=2.5, quiet=0.6)


def do_liandan(bot, turn_in=True):
    """Assume standing at 十方堂. Go to 丹房 (n;n;n;n;e;s), tend furnace, return."""
    # From 十方堂 -> 紫霄殿(n) -> 后堂(n) -> 前院(n) -> 后院(n) -> 东厢走廊(e) -> 茶室(s)??
    # Wait: map shows 东厢走廊 -> 俞岱岩住处(e) -> 丹房(s)!
    go = ["n", "n", "n", "n", "e", "e", "s"]
    back = ["n", "w", "w", "s", "s", "s", "s"]
    for d in go:
        out = bot.send(d, wait=2.5, quiet=0.6)
    print(f"[LIANDAN] arrived: {out[:200]}", flush=True)
    return False


def quest_loop(bot, max_quests=3):
    done = 0
    for i in range(max_quests):
        # Check hp/water first
        hp = bot.hp()
        if hp and hp.get("water", 300) < 80:
            drink_guiquan(bot, "shifang")
        time.sleep(2.5)
        out = bot.send("ask chongxu about quest", wait=4.0, quiet=1.0)
        print(f"[QUEST #{i+1}]\n{out.strip()}", flush=True)
        if "阵法演练" in out or "五行阵" in out:
            ok = do_zhenfa(bot, turn_in=True)
            if ok:
                done += 1
        elif "现在还没有新的工作" in out or "请稍等" in out:
            time.sleep(10)
            continue
        else:
            print("[LOOP] Encountered non-zhenfa quest; stopping loop for inspection.", flush=True)
            break
    return done


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "zhenfa"
    bot = Bot(min_gap=0.9, quiet=0.8)
    if cmd == "zhenfa":
        ok = do_zhenfa(bot, turn_in=True)
        sys.exit(0 if ok else 1)
    elif cmd == "loop":
        n = int(sys.argv[2]) if len(sys.argv) > 2 else 3
        cnt = quest_loop(bot, n)
        print(f"[LOOP DONE] completed={cnt}", flush=True)
    elif cmd == "drink":
        drink_guiquan(bot, "shifang")
