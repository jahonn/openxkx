#!/usr/bin/env python3
"""Wudang combat practice loop: free lian + dazuo, no potential spent.

Why: taiji-jian / tiyunzong / taiji-quan can be raised for free with
`lian <basic>` up to the basic skill level, and dazuo raises max_neili
(which also raises max_qi by max_neili/4).

Order per cycle:
  1. lian cuff  (raises taiji-quan; needs empty hands) -- taiji-jian cannot
     reach or exceed taiji-quan (taiji-jian.c valid_learn/practice_skill).
  2. lian sword (raises taiji-jian; needs a wielded sword)
  3. lian dodge (raises tiyunzong)
  4. a few dazuo rounds (raises max_neili toward the force cap)

Usage: practice_combat.py [max_minutes] [dazuo_target_max_neili]
Stop file: practice.stop in the data dir.
"""
import os
import re
import sys
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from base.bot import Bot
from menpai.wudang import train_wudang as tw

BASE_DIR = tw.BASE_DIR
STOP_PATH = os.path.join(BASE_DIR, "practice.stop")
log = tw.log

LIMIT_TEXTS = ("还没有", "无所助益", "没有用", "火候太浅", "不能通过练习")
NO_WEAPON_TEXTS = ("装备", "武器不对", "没有这样东西")


def skills_now(bot):
    sk = bot.skills()
    return {k: float(sk.get(k, 0.0)) for k in (
        "sword", "taiji-jian", "parry", "dodge", "tiyunzong", "force",
        "taiji-shengong", "cuff", "taiji-quan")}


def can_lian_cuff(sk, capped):
    return (not capped.get("cuff")
            and sk["taiji-quan"] < min(sk["cuff"], sk["sword"])
            and sk["taiji-quan"] <= sk["taiji-jian"] + 2)


def can_lian_sword(sk, capped):
    return (not capped.get("sword")
            and sk["taiji-jian"] < sk["sword"]
            and sk["taiji-jian"] < sk["taiji-quan"] - 0.005)


def can_lian_dodge(sk, capped):
    return not capped.get("dodge") and sk["tiyunzong"] < sk["dodge"]


def all_practice_done(sk, st, capped, target_nl):
    lian_left = (can_lian_cuff(sk, capped)
                 or can_lian_sword(sk, capped)
                 or can_lian_dodge(sk, capped))
    neili_done = bool(capped.get("dazuo")) or st.get("max_neili", 0) >= target_nl
    return (not lian_left) and neili_done


SWORD_IDS = ("qingfeng sword", "sword", "changjian", "jian", "zhujian")


def wield_sword(bot):
    # Prefer higher-tier swords (e.g. 青锋剑) before fallback 长剑 / 竹剑.
    out = ""
    for wid in SWORD_IDS:
        out = bot.send(f"wield {wid}", wait=2.0, quiet=0.4)
        if "没有这样东西" not in out:
            return out
    return out


def unequip(bot):
    for wid in SWORD_IDS:
        out = bot.send(f"unwield {wid}", wait=1.5, quiet=0.4)
        if "放下" in out or "收回" in out:
            return out


def hp_state(bot):
    """hpbrief with retries (it is sometimes throttled and returns nothing)."""
    for i in range(4):
        st = bot.hpbrief() or {}
        if st:
            return st
        time.sleep(1.5 + i)
    return {}


def dazuo_once(bot, st):
    amt = tw.compute_dazuo_amt(st["qi"], st["max_neili"], st["neili"])
    if amt < 10:
        return None
    bot._raw_send(f"dazuo {amt}")
    return tw.wait_dazuo_done(bot, timeout=45.0)


def recover_qi(bot, st):
    """Bring qi back up with yun recover; dazuo/sleep if neili is too low."""
    for _ in range(4):
        if st.get("qi", 0) >= st.get("max_qi", 1) * 0.6:
            return st
        if st.get("neili", 0) < 30:
            break
        bot.send("yun recover", wait=2.0, quiet=0.4)
        st = hp_state(bot) or st
    if st.get("qi", 0) < st.get("max_qi", 1) * 0.6 and st.get("neili", 0) < 30:
        # Neili exhausted: recover cannot work. Sleep restores qi and neili.
        log(f"qi {st.get('qi')}/{st.get('max_qi')} and neili {st.get('neili')} low, sleeping...")
        tw.safe_sleep(bot)
        st = hp_state(bot) or st
    elif st.get("qi", 0) < st.get("max_qi", 1) * 0.4:
        log(f"qi low ({st.get('qi')}/{st.get('max_qi')}), sleeping...")
        tw.safe_sleep(bot)
        st = hp_state(bot) or st
    return st


def lian(bot, basic, rounds, state):
    """Practice one basic skill's mapped special. Returns False if capped."""
    if state.get("capped", {}).get(basic):
        return False
    for _ in range(rounds):
        st = hp_state(bot)
        if st:
            st = recover_qi(bot, st)
        out = tw.strip_echo(bot.send(f"lian {basic} 20", wait=3.0, quiet=0.5))
        if "内力不足" in out:
            st = hp_state(bot)
            if st and st["qi"] >= 60:
                dazuo_once(bot, st)
            else:
                tw.safe_sleep(bot)
            continue
        if any(t in out for t in LIMIT_TEXTS):
            log(f"lian {basic}: capped/blocked: {out[-100:]}")
            state.setdefault("capped", {})[basic] = True
            return False
        if "必须空手" in out:
            unequip(bot)
            continue
        if any(t in out for t in NO_WEAPON_TEXTS):
            wield_sword(bot)
            continue
        if "太累" in out or "体力" in out or "内力不够" in out:
            st = bot.hpbrief() or {}
            if st:
                recover_qi(bot, st)
            continue
        if not out:
            tw.ensure_at_zixiao(bot)
    return True


def dazuo_rounds(bot, n, target, state=None):
    for _ in range(n):
        if state and state.get("capped", {}).get("dazuo"):
            return
        st = hp_state(bot)
        if not st:
            log("dazuo: hpbrief unavailable, skipping round")
            continue
        if st["max_neili"] >= target:
            return
        if st["qi"] < 40:
            st = recover_qi(bot, st)
        out = dazuo_once(bot, st)
        if out is None:
            tw.safe_sleep(bot)
            continue
        if "瓶颈" in out or "内力修为似乎已经" in out:
            log(f"dazuo: neili cap reached at max_neili={st['max_neili']}")
            if state is not None:
                state.setdefault("capped", {})["dazuo"] = True
            return


def main():
    max_minutes = float(sys.argv[1]) if len(sys.argv) > 1 else 600.0
    target_nl = int(sys.argv[2]) if len(sys.argv) > 2 else 1200
    tw.acquire_single_instance()
    bot = Bot(min_gap=0.7, quiet=0.5)
    if not tw.ensure_at_zixiao(bot):
        log("practice: cannot reach 紫霄殿")
        sys.exit(1)
    for cmd in ("jifa cuff taiji-quan", "jifa sword taiji-jian", "jifa parry taiji-jian",
                "jifa dodge tiyunzong", "jifa force taiji-shengong"):
        bot.send(cmd, wait=1.5, quiet=0.4)
    start = time.time()
    state = {}
    sk = skills_now(bot)
    st0 = bot.hpbrief() or {}
    log(f"=== PRACTICE START skills={sk} max_neili={st0.get('max_neili')} max_qi={st0.get('max_qi')} pot={st0.get('pot')} ===")
    cycle = 0
    while time.time() - start < max_minutes * 60:
        if os.path.exists(STOP_PATH):
            log("practice.stop found; stopping")
            break
        cycle += 1
        tw.maybe_fullme(bot)
        if cycle % 3 == 1:
            tw.check_supply(bot)
        capped = state.get("capped", {})
        did_lian = False
        # 1. taiji-quan via lian cuff (empty hands), only while it gates taiji-jian
        if can_lian_cuff(sk, capped):
            unequip(bot)
            lian(bot, "cuff", 3, state)
            wield_sword(bot)
            did_lian = True
        # 2. taiji-jian via lian sword
        # taiji-jian cannot reach taiji-quan; practising earlier only wastes qi.
        if can_lian_sword(sk, state.get("capped", {})):
            wield_sword(bot)
            lian(bot, "sword", 4, state)
            did_lian = True
        # 3. tiyunzong via lian dodge
        if can_lian_dodge(sk, state.get("capped", {})):
            lian(bot, "dodge", 4, state)
            did_lian = True
        # 4. dazuo
        dazuo_rounds(bot, 3, target_nl, state=state)
        if did_lian or cycle % 10 == 0:
            sk = skills_now(bot)
        st = bot.hpbrief() or {}
        log("cycle %d: taiji-jian %.2f/%.0f taiji-quan %.2f/%.0f tiyunzong %.2f/%.0f parry %.2f "
            "max_neili %s max_qi %s qi %s pot %s" % (
                cycle, sk["taiji-jian"], sk["sword"], sk["taiji-quan"], sk["cuff"],
                sk["tiyunzong"], sk["dodge"], sk["parry"], st.get("max_neili"),
                st.get("max_qi"), st.get("qi"), st.get("pot")))
        if all_practice_done(sk, st, state.get("capped", {}), target_nl):
            log("all practice targets capped; stopping")
            break
    wield_sword(bot)
    log("=== PRACTICE FINISHED ===")


if __name__ == "__main__":
    main()
