#!/usr/bin/env python3
"""Wudang 紫霄殿 training automation: dazuo (内力) + learn taoism/literate from 谷虚道长.

Usage:
  train_wudang.py dazuo [target_neili]
  train_wudang.py learn [taoism_target] [literate_target]
  train_wudang.py all [target_neili] [taoism_target] [literate_target]
"""
import fcntl, os, re, sys, time

# Sect bots live in menpai/wudang/, so the repository root is two levels up.
# Adding it to sys.path lets the script run both as "python3 -m menpai.wudang.train_wudang"
# and directly as "python3 menpai/wudang/train_wudang.py".
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from base.bot import Bot

BASE_DIR = os.environ.get("OPENXKX_DIR") or REPO_ROOT
LOCK_PATH = os.path.join(BASE_DIR, "train.lock")
_lock_fh = None


def acquire_single_instance():
    """Refuse to start if another trainer instance holds the lock."""
    global _lock_fh
    _lock_fh = open(LOCK_PATH, "a+")
    try:
        fcntl.flock(_lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        _lock_fh.seek(0)
        print(f"another trainer instance is running (pid {_lock_fh.read().strip()}); exiting", flush=True)
        sys.exit(3)
    _lock_fh.seek(0); _lock_fh.truncate()
    _lock_fh.write(str(os.getpid())); _lock_fh.flush()

BED_FROM_ZIXIAO = ["e", "e"]
BACK_FROM_BED = ["w", "w"]
FOOD_FROM_ZIXIAO = ["w", "w"]
BACK_FROM_FOOD = ["e", "e"]
GUIQUAN_FROM_ZIXIAO = ["n", "n", "e"]
BACK_FROM_GUIQUAN = ["w", "s", "s"]


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def strip_echo(text):
    return "\n".join(l for l in text.splitlines() if not l.strip().startswith(">>>")).strip()


# "你附近没有 guxu 这个人" / "这里没有这个人" / "没有 guxu 这个人": teacher not in this room.
TEACHER_MISSING_RE = re.compile(r"附近没有|没有这个人|没有\s*\S{0,12}\s*这个人")


def teacher_missing(text):
    return bool(TEACHER_MISSING_RE.search(text or ""))


# ---------------------------------------------------------------- fullme
# The trainer solves fullme captchas itself (Gemini, via common.fullme), so it no
# longer depends on an hourly inspection. Checks only run at safe points between
# commands (top of a learn/dazuo round, after waking up), never while asleep or
# while a dazuo is in progress.
try:
    from common import fullme as fullme_mod
except Exception:  # pragma: no cover - solver unavailable: keep training
    fullme_mod = None

FULLME_PERIOD = float(os.environ.get("OPENXKX_FULLME_PERIOD", 15 * 60 + 30))  # <5M: refill every 15 min
FULLME_CHECK_GAP = 20.0          # seconds between session.log scans
FULLME_FAIL_WAIT = 5 * 60        # after a failed solve
FULLME_COOLDOWN_WAIT = 15 * 60   # after the game reports its own cooldown
FULLME_STATE = os.path.join(BASE_DIR, "fullme_train.state")
SESSION_LOG = os.path.join(BASE_DIR, "session.log")

LOW_ACTIVITY_TEXT = "活跃度已经偏低"
FULLME_SUCCESS_TEXT = "精神一振"
FULLME_PENDING_TEXT = "之前请求的fullme还没有完成"
_LOG_TS_RE = re.compile(r"^>>> \[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] (.*)")

_fm = {
    "offset": None,        # bytes of session.log already scanned
    "last_success": None,  # epoch of last 精神一振 (persisted)
    "next_try": 0.0,       # backoff after failures
    "last_check": 0.0,
    "need": None,          # reason string when a captcha must be solved
    "failures": 0,
}


def _fm_load_state():
    try:
        with open(FULLME_STATE, encoding="utf-8") as f:
            v = float(f.read().strip())
            if _fm["last_success"] is None or v > _fm["last_success"]:
                _fm["last_success"] = v
    except (OSError, ValueError):
        pass


def _fm_save_state():
    try:
        tmp = FULLME_STATE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(str(_fm["last_success"] or 0))
        os.replace(tmp, FULLME_STATE)
    except OSError:
        pass


def fullme_scan_text(text, now=None):
    """Update watcher state from new session.log text. Pure apart from _fm."""
    now = time.time() if now is None else now
    stamp = now
    for line in (text or "").splitlines():
        m = _LOG_TS_RE.match(line.strip())
        if m:
            try:
                stamp = time.mktime(time.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"))
            except ValueError:
                stamp = now
            continue
        if line.lstrip().startswith("【"):
            continue  # other players' chat
        if FULLME_SUCCESS_TEXT in line:
            _fm["last_success"] = max(_fm["last_success"] or 0, stamp)
            _fm["need"] = None
            _fm_save_state()
        elif "fullme.pkuxkx.net/robot.php" in line:
            _fm["need"] = _fm["need"] or "captcha link seen"
        elif FULLME_PENDING_TEXT in line:
            _fm["need"] = _fm["need"] or "unfinished fullme"
        elif LOW_ACTIVITY_TEXT in line:
            _fm["need"] = _fm["need"] or "low activity notice"
        elif "太遗憾了" in line:
            # captcha abandoned; it can be requested again later
            if _fm["need"] in ("captcha link seen", "unfinished fullme"):
                _fm["need"] = None


def _fm_read_new():
    try:
        size = os.path.getsize(SESSION_LOG)
    except OSError:
        return
    if _fm["offset"] is None:
        # First scan: look back a little so a captcha issued just before a restart is noticed.
        _fm["offset"] = max(0, size - 400000)
    if size < _fm["offset"]:
        _fm["offset"] = 0
    if size == _fm["offset"]:
        return
    with open(SESSION_LOG, "rb") as f:
        f.seek(_fm["offset"])
        data = f.read()
    _fm["offset"] += len(data)
    text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", data.decode("utf-8", "replace"))
    fullme_scan_text(text)


def fullme_due(now=None):
    """Reason to run the solver now, or None."""
    now = time.time() if now is None else now
    if now < _fm["next_try"]:
        return None
    if _fm["need"]:
        return _fm["need"]
    last = _fm["last_success"]
    if last is None:
        _fm["last_success"] = now  # unknown history: start the 15 min clock now
        _fm_save_state()
        return None
    if now - last >= FULLME_PERIOD:
        return "periodic (last success %d min ago)" % int((now - last) // 60)
    return None


def maybe_fullme(bot, solver=None):
    """Safe-point hook: solve fullme when needed. Never raises; never blocks training long."""
    if fullme_mod is None and solver is None:
        return False
    if getattr(bot, "asleep", False):
        return False
    now = time.time()
    try:
        if now - _fm["last_check"] >= FULLME_CHECK_GAP or _fm["offset"] is None:
            _fm["last_check"] = now
            if _fm["last_success"] is None:
                _fm_load_state()
            _fm_read_new()
        reason = fullme_due()
        if not reason:
            return False
        log(f"fullme: solving ({reason})")
        solve = solver or fullme_mod.solve_fullme
        try:
            ok = bool(solve(bot))
        except Exception as e:
            ok = False
            if fullme_mod:
                fullme_mod.solve_fullme.last_status = "error"
            log(f"fullme: solver error {type(e).__name__}")
        status = getattr(fullme_mod.solve_fullme, "last_status", None) if fullme_mod else None
        _fm_read_new()
        if ok:
            log("fullme: solved automatically")
            _fm["need"] = None
            _fm["failures"] = 0
            _fm["last_success"] = max(_fm["last_success"] or 0, time.time())
            _fm_save_state()
            return True
        _fm["failures"] += 1
        wait = FULLME_COOLDOWN_WAIT if status == "cooldown" else FULLME_FAIL_WAIT
        if status == "nokey":
            wait = 60 * 60
        _fm["next_try"] = time.time() + wait
        if status == "cooldown" and not _fm["need"]:
            # periodic attempt hit the game cooldown: count from now
            _fm["last_success"] = time.time()
        log(f"fullme: not solved (status={status}); training continues, retry in {int(wait // 60)} min")
        return False
    except Exception as e:
        log(f"fullme: check error {type(e).__name__}; training continues")
        _fm["next_try"] = time.time() + FULLME_FAIL_WAIT
        return False


def ensure_at_zixiao(bot):
    """Ensure online and standing in 紫霄殿."""
    if not bot.ensure_online():
        log("ensure_online failed!")
        return False
    for _ in range(4):
        out = strip_echo(bot.send("look", wait=3.0, quiet=0.6))
        if not out:
            if not bot.ensure_online():
                return False
            continue
        if "紫霄殿 -" in out or "谷虚道长" in out:
            return True
        if "十方堂 -" in out:
            bot.send("n", wait=3.0, quiet=0.5)
        elif "右配殿 -" in out:
            bot.send("w", wait=3.0, quiet=0.5)
        elif "左配殿 -" in out:
            bot.send("e", wait=3.0, quiet=0.5)
        elif "大通铺" in out:
            for d in BACK_FROM_BED:
                bot.send(d, wait=2.5, quiet=0.5)
        elif "素宴" in out:
            for d in BACK_FROM_FOOD:
                bot.send(d, wait=2.5, quiet=0.5)
        elif "后堂 -" in out:
            bot.send("s", wait=3.0, quiet=0.5)
        elif "龟泉 -" in out:
            for d in BACK_FROM_GUIQUAN:
                bot.send(d, wait=2.5, quiet=0.5)
        else:
            log(f"Unexpected room during ensure_at_zixiao: {out[:160]}")
            return False
    out = strip_echo(bot.send("look", wait=3.0, quiet=0.6))
    return "紫霄殿 -" in out or "谷虚道长" in out


_last_sleep_ts = 0.0


def safe_sleep(bot, maxwait=80):
    global _last_sleep_ts
    """Walk from 紫霄殿 to east 客房, sleep until awake, reconnect if needed, return to 紫霄殿."""
    if not ensure_at_zixiao(bot):
        return False
    elapsed = time.time() - _last_sleep_ts
    if _last_sleep_ts > 0 and elapsed < 62:
        wait_cd = int(62 - elapsed) + 1
        log(f"waiting {wait_cd}s for sleep cooldown before walking to bed...")
        time.sleep(wait_cd)
    for d in BED_FROM_ZIXIAO:
        bot.send(d, wait=2.5, quiet=0.5)
    out = bot.send("sleep", wait=4.0, quiet=0.6)
    if "这里不是你能睡的地方" in out:
        log("sleep aborted: wrong room, recovering to 紫霄殿")
        ensure_at_zixiao(bot)
        return False
    if "刚睡过" in out or "睡不着" in out or "三分钟" in out:
        log("sleep cooldown, waiting 25s...")
        time.sleep(25)
        out = bot.send("sleep", wait=4.0, quiet=0.6)

    end = time.time() + maxwait
    buf = out
    woke = "醒来" in buf
    while not woke and time.time() < end:
        time.sleep(1.5)
        chunk = bot.pull()
        if chunk:
            buf += chunk
            if "醒来" in buf:
                woke = True
                break
    if woke:
        _last_sleep_ts = time.time()
    else:
        log("sleep: no wake message within timeout, verifying connection...")
        bot.ensure_online()
    time.sleep(0.8)
    for d in BACK_FROM_BED:
        bot.send(d, wait=2.5, quiet=0.5)
    ok = ensure_at_zixiao(bot)
    maybe_fullme(bot)  # awake and back in 紫霄殿: safe point
    return ok


def check_supply(bot, force_food=False):
    hp = bot.hp()
    if not hp:
        return
    food = hp.get("食物", 200)
    water = hp.get("饮水", 200)
    if food < 120 or force_food:
        # First try eating any carried food in inventory
        full_local = False
        for item in ["shanhu baicai", "baicai", "shanyao", "zhou"]:
            for _ in range(4):
                out = bot.send(f"eat {item}", wait=2.0, quiet=0.4)
                if "太饱" in out or "再也吃不下" in out:
                    full_local = True
                    break
                if "没有" in out or "不能吃" in out:
                    break
            if full_local:
                break
        if full_local:
            hp2 = bot.hp()
            if hp2 and hp2.get("食物", 0) >= 180:
                log(f"ate carried food, food now {hp2.get('食物')}")
                force_food = False
                food = hp2.get("食物", 200)
    if food < 120 or force_food:
        log(f"food low ({food}), walking to west 客房 for 素宴")
        if ensure_at_zixiao(bot):
            for d in FOOD_FROM_ZIXIAO:
                bot.send(d, wait=2.5, quiet=0.5)
            for item in ["zhou", "baicai", "shanyao", "zhou"]:
                bot.send(f"get {item}", wait=2.5, quiet=0.4)
                full = False
                for _ in range(5):
                    out = bot.send(f"eat {item}", wait=2.5, quiet=0.4)
                    if "太饱" in out or "再也吃不下" in out:
                        full = True
                        break
                    if "没有" in out:
                        break
                if full:
                    break
            for d in BACK_FROM_FOOD:
                bot.send(d, wait=2.5, quiet=0.5)
            ensure_at_zixiao(bot)
    if water < 120:
        log(f"water low ({water}), walking to 龟泉")
        if ensure_at_zixiao(bot):
            for d in GUIQUAN_FROM_ZIXIAO:
                bot.send(d, wait=2.5, quiet=0.5)
            bot.send("drink", wait=3.0, quiet=0.6)
            for d in BACK_FROM_GUIQUAN:
                bot.send(d, wait=2.5, quiet=0.5)
            ensure_at_zixiao(bot)


def compute_dazuo_amt(qi, max_neili, neili):
    """Return a safe dazuo amount that satisfies PKUXKX's qi >= amt * 11 // 10 check.

    Observed on mud.pkuxkx.net: at qi=364, amt=331 succeeds (331*11//10=364)
    while amt=334/338/349 fail with '你现在的气太少了，无法产生内息运行全身经脉。'.
    """
    need = max(10, 2 * max_neili - neili + 5)
    safe_cap = min(qi - 15, (qi * 10) // 11 - 1)
    if safe_cap < 10:
        return 0
    return min(safe_cap, need)


def wait_dazuo_done(bot, timeout=40.0):
    end = time.time() + timeout
    buf = ""
    while time.time() < end:
        chunk = bot.pull()
        if chunk:
            buf += chunk
            if re.search(r"站了起来|内力上限增加了|瓶颈|无法打坐|气血不足|你现在的气太少了|无法产生内息|内力修为似乎已经|你现在正忙|你不能在这里打坐|没法打坐|你现在精不够", buf):
                time.sleep(0.5)
                buf += bot.pull()
                return buf
        time.sleep(0.25)
    return buf


def do_dazuo(bot, target_neili=100, max_rounds=20000):
    log(f"=== DAZUO START (target max_neili={target_neili}) ===")
    if not ensure_at_zixiao(bot):
        return False
    check_supply(bot)
    no_gain = 0
    for r in range(1, max_rounds + 1):
        maybe_fullme(bot)
        st = bot.hpbrief()
        if not st:
            time.sleep(2.0)
            st = bot.hpbrief()
            if not st:
                if not ensure_at_zixiao(bot):
                    return False
                st = bot.hpbrief()
                if not st:
                    return False

        max_nl = st["max_neili"]
        nl = st["neili"]
        qi = st["qi"]
        max_qi = st["max_qi"]
        if max_nl >= target_neili:
            log(f"Reached target max_neili={max_nl} >= {target_neili}")
            return True

        if r % 15 == 0:
            check_supply(bot)

        if qi < 30:
            if nl >= 25 and max_nl > 20:
                bot.send("yun recover", wait=2.5, quiet=0.5)
                continue
            else:
                log(f"qi low ({qi}/{max_qi}) & neili ({nl}/{max_nl}), sleeping...")
                safe_sleep(bot)
                continue

        amt = compute_dazuo_amt(qi, max_nl, nl)
        if amt < 10:
            safe_sleep(bot)
            continue

        bot._raw_send(f"dazuo {amt}")
        out = wait_dazuo_done(bot, timeout=45.0)
        if not strip_echo(out):
            log("empty dazuo output, checking connection...")
            if not ensure_at_zixiao(bot):
                return False
            continue
        if "瓶颈" in out or ("无法继续" in out and "内力" in out) or "内力修为似乎已经" in out:
            log(f"Hit neili cap at max_neili={max_nl}")
            return True
        if "气血不足" in out:
            safe_sleep(bot)
            continue
        # Progress is judged from hpbrief, not from the round text: a dazuo that
        # only builds current 内力 (towards 2*max) prints no "内力增加了", and the
        # old text check stopped after 8 such rounds (2026-12-24 19:04, stuck at 199).
        st_after = bot.hpbrief() or {}
        nl_after = st_after.get("neili", nl)
        max_after = st_after.get("max_neili", max_nl)
        if max_after > max_nl or nl_after > nl or "内力增加了" in out or "内力上限增加了" in out:
            no_gain = 0
            if r % 5 == 0:
                log(f"round {r}: max_neili {max_after}, neili {nl_after} (amt={amt}, qi={qi})")
        else:
            no_gain += 1
            if no_gain >= 30:
                log(f"No neili gain for {no_gain} rounds (max_neili={max_after}, neili={nl_after}), stopping dazuo.")
                return True
    return True


def do_learn_skills(bot, targets):
    log(f"=== LEARN START: {targets} ===")
    if not ensure_at_zixiao(bot):
        return False
    check_supply(bot)
    for skill, target in targets:
        skills = bot.skills()
        cur = skills.get(skill, 0.0)
        log(f"Skill {skill}: current={cur}, target={target}")
        if cur >= target:
            continue

        fails = 0
        for rnd in range(1, 1200):
            maybe_fullme(bot)
            if rnd % 12 == 0:
                check_supply(bot)

            out = bot.send(f"xue guxu for {skill} 5", wait=3.5, quiet=0.5)
            clean = strip_echo(out)
            if not clean:
                log("empty xue output, reconnecting & verifying 紫霄殿...")
                if not ensure_at_zixiao(bot):
                    return False
                continue

            if "太饿" in clean or "饥肠辘辘" in clean or "饿得" in clean or "太渴" in clean or "口干舌燥" in clean:
                check_supply(bot, force_food=("饿" in clean))
                continue

            if "太累了" in clean or "精神不济" in clean or "没有精神" in clean:
                reg = bot.send("yun regenerate", wait=2.5, quiet=0.5)
                if "内力不够" in reg or "真气不足" in reg or "没有内力" in reg or "无法运功" in reg or "枯竭" in reg:
                    log(f"tired learning {skill} & low neili, sleeping...")
                    safe_sleep(bot)
                else:
                    # jing was just refilled; only dazuo in-place when jing>=45 and qi>=45
                    st = bot.hpbrief()
                    if st:
                        qi = st.get("qi", 0)
                        jing = st.get("jing", 0)
                        max_jing = max(1, st.get("max_jing", 125))
                        nl = st.get("neili", 0)
                        max_nl = st.get("max_neili", 100)
                        # PKUXKX dazuo requires jing >= ~70% of max_jing regardless of amt
                        if jing * 100 >= max_jing * 75 and nl < 55 and qi >= 45:
                            amt = min(qi - 20, max(25, max_nl - nl + 5))
                            if amt >= 10:
                                log(f"post-regen low neili ({nl}/{max_nl}), qi={qi}, jing={jing}/{max_jing} -> dazuo {amt} in-place")
                                bot._raw_send(f"dazuo {amt}")
                                wait_dazuo_done(bot, timeout=35.0)
                        elif jing < 45 and nl < 25:
                            log(f"post-regen jing={jing} & neili={nl}/{max_nl} both low, sleeping...")
                            safe_sleep(bot)
                continue

            if "潜能不够" in clean or ("不够" in clean and "潜能" in clean):
                log("Out of potential, stopping.")
                return True

            if any(k in clean for k in ("无法再教", "程度已经不输", "没有办法学习", "高于你的师父", "只能学到", "缺乏实战经验", "无法领会", "没有这项技能", "不传授")):
                log(f"Reached teacher/prereq cap for {skill}: {clean[-120:]}")
                break

            if teacher_missing(clean):
                # Not a skill problem: we are simply not in 紫霄殿 (e.g. left in 客房
                # after sleeping / reconnecting). Walk back and retry the same skill;
                # never count this as non-progress.
                log(f"guxu not here while learning {skill}, recovering to 紫霄殿...")
                if not ensure_at_zixiao(bot):
                    log("ensure_at_zixiao failed; retrying w;w back toward 紫霄殿")
                    for d in BACK_FROM_BED:
                        bot.send(d, wait=2.5, quiet=0.5)
                    if not ensure_at_zixiao(bot):
                        log("still cannot reach 紫霄殿; waiting 10s before retrying")
                        time.sleep(10)
                continue

            if "进步" in clean or "心得" in clean:
                fails = 0
            else:
                fails += 1
                if fails >= 5:
                    log(f"5 consecutive non-progress on {skill}, stopping: {clean[-120:]}")
                    break

            if rnd % 8 == 0:
                sk = bot.skills()
                cur = sk.get(skill, cur)
                log(f"{skill} now {cur:.2f} / {target}")
                if cur >= target:
                    log(f"{skill} reached target {target}!")
                    break
    return True


def main():
    acquire_single_instance()
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    bot = Bot(min_gap=0.7, quiet=0.5)
    if not ensure_at_zixiao(bot):
        log("Cannot connect/login or reach 紫霄殿!")
        sys.exit(1)
    maybe_fullme(bot)

    if mode == "dazuo":
        tgt = int(sys.argv[2]) if len(sys.argv) > 2 else 100
        do_dazuo(bot, target_neili=tgt)
    elif mode == "learn":
        t_tao = int(sys.argv[2]) if len(sys.argv) > 2 else 60
        t_lit = int(sys.argv[3]) if len(sys.argv) > 3 else 60
        do_learn_skills(bot, [("taoism", t_tao), ("literate", t_lit)])
    elif mode == "martial":
        tgt = int(sys.argv[2]) if len(sys.argv) > 2 else 20
        if len(sys.argv) > 3 and sys.argv[3].strip():
            skill_names = [s.strip() for s in sys.argv[3].split(",") if s.strip()]
        else:
            skill_names = [
                "taiji-jian", "parry", "tiyunzong", "dodge",
                "sword", "taiji-shengong", "force",
                "cuff", "taiji-quan",
            ]
        do_learn_skills(bot, [(s, tgt) for s in skill_names])
    elif mode == "all":
        tgt_nl = int(sys.argv[2]) if len(sys.argv) > 2 else 100
        t_tao = int(sys.argv[3]) if len(sys.argv) > 3 else 60
        t_lit = int(sys.argv[4]) if len(sys.argv) > 4 else 60
        do_dazuo(bot, target_neili=tgt_nl)
        # basics/specials first (server cap ~11 at exp 146), then knowledge skills
        basics = [("force", 11), ("taiji-shengong", 11), ("dodge", 11), ("tiyunzong", 11),
                  ("parry", 11), ("sword", 11), ("cuff", 11)]
        do_learn_skills(bot, basics + [("taoism", t_tao), ("literate", t_lit)])
        # keep training afterwards: cycle dazuo + taoism/literate forever
        while True:
            do_dazuo(bot, target_neili=tgt_nl)
            do_learn_skills(bot, [("taoism", t_tao), ("literate", t_lit)])
            log("cycle done; sleeping 60s before next cycle")
            time.sleep(60)
    log("=== TRAIN FINISHED ===")


if __name__ == "__main__":
    main()
