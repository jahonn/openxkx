"""Reusable combat engine for OpenXKX bots.

Provides:
- Vitals & combat-output parsers (damage/qi%, victory, unconscious, flee, multi-aggro).
- Pre-combat preparation (wimpy, safe jiali, weapon check/re-wield, pre-combat exert buffs).
- Out-of-combat recovery (exert heal / recover / regenerate / dazuo).
- Real-time in-combat state machine (exert recover/regenerate, perform rotation on cooldown,
  dynamic jiali throttling, tactical retreat on low qi/neili/flee-failure/multi-aggro).
- Wudang sword preset verified against PKUXKX LPC sources:
    * exert powerup (taiji-shengong >= 40, neili >= 100; 0 busy pre-combat, 3s busy in combat)
    * exert recover / exert regenerate / exert heal (heal resets jiali to 0)
    * perform sword.chan (taiji-jian >= 40, taiji-shengong >= 40, neili >= 400, cost 100)
    * perform sword.lian (taiji-jian >= 50, taiji-shengong >= 60, neili >= 400, cost ~330)
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
import time
from typing import Callable, Optional, Sequence, Tuple


OUTCOME_VICTORY = "victory"
OUTCOME_RETREAT = "retreat"
OUTCOME_MULTI_AGGRO = "multi_aggro"
OUTCOME_UNCONSCIOUS = "unconscious"
OUTCOME_MISSING_TARGET = "missing_target"
OUTCOME_TIMEOUT = "timeout"

UNCONSCIOUS_MARKERS = (
    "太极真意阁",
    "眼前一黑",
    "濒临昏迷",
    "接著什么也不知道了",
)

FLEE_TRIGGER_MARKERS = (
    "你逃跑失败",
    "看来该找机会逃跑了",
)

DISARM_MARKERS = (
    "脱手而飞",
    "落在了地上",
    "兵器被震飞",
    "断为两截",
)

AGGRO_RE = re.compile(r"想杀死你|扑了上来|和你打了起来")

QISHI_RE = re.compile(r"气势：(\d+)%")
QISHI_LOW_RE = re.compile(r"蓄势不足，目前只积累了(\d+)%气势")

# force/recover.c and force/regenerate.c spend 100 neili per in-combat use.
COMBAT_RECOVER_NEILI_COST = 100
# jiali spends roughly the jiali value per connecting hit; keep a margin for hits
# landed between the last hpbrief and the perform.
PERFORM_NEILI_MARGIN = 60


@dataclass(frozen=True)
class PerformSpec:
    """Configuration for a single in-combat perform command."""

    cmd: str
    cooldown: float = 10.0
    min_neili: int = 400
    min_qi_pct: float = 0.55
    # PKUXKX performs need a minimum 气势 (verified via `verify taiji-jian.chan`:
    # 缠 needs 8%, 连 needs 12%). Casting earlier only yields「你蓄势不足」.
    min_qishi: int = 0


@dataclass
class CombatConfig:
    """Tunable parameters for CombatEngine."""

    wimpy: int = 50
    jiali_cap: int = 25
    jiali_min_neili: int = 250
    retreat_qi_pct: float = 0.60
    retreat_eff_qi_pct: float = 0.70
    retreat_neili: int = 80
    recover_qi_pct: float = 0.85
    recover_jing_pct: float = 0.85
    pre_buffs: Tuple[Tuple[str, int], ...] = ()
    performs: Tuple[PerformSpec, ...] = ()
    max_round_seconds: float = 45.0
    retreat_on_multi_aggro: bool = True
    weapon_cmds: Tuple[str, ...] = ("wield sword", "wield jian", "wield zhujian")


@dataclass
class CombatResult:
    """Structured outcome of a single combat engagement."""

    outcome: str
    reason: str = ""
    rounds_elapsed: float = 0.0
    performs_used: int = 0
    recovers_used: int = 0


def wudang_sword_config(
    *,
    wimpy: int = 50,
    jiali_cap: int = 25,
    retreat_qi_pct: float = 0.60,
    retreat_eff_qi_pct: float = 0.70,
    retreat_neili: int = 80,
    use_performs: bool = True,
    use_powerup: bool = True,
) -> CombatConfig:
    """Verified Wudang sword combat preset (taiji-shengong + taiji-jian >= 50/60)."""
    pre_buffs: Tuple[Tuple[str, int], ...] = (
        (("yun powerup", 250),) if use_powerup else ()
    )
    performs: Tuple[PerformSpec, ...] = (
        (
            PerformSpec("perform taiji-jian.chan", cooldown=4.0, min_neili=400, min_qi_pct=0.40, min_qishi=8),
            PerformSpec("perform taiji-jian.lian", cooldown=12.0, min_neili=480, min_qi_pct=0.40, min_qishi=12),
        )
        if use_performs
        else ()
    )
    return CombatConfig(
        wimpy=wimpy,
        jiali_cap=jiali_cap,
        jiali_min_neili=250,
        retreat_qi_pct=retreat_qi_pct,
        retreat_eff_qi_pct=retreat_eff_qi_pct,
        retreat_neili=retreat_neili,
        recover_qi_pct=0.85,
        recover_jing_pct=0.85,
        pre_buffs=pre_buffs,
        performs=performs,
    )


# ---------------------------------------------------------------- pure parsers


def parse_combat_qi_pct(text: str, char_name: str) -> Optional[int]:
    """Return the latest combat-line qi% for char_name, or None if absent."""
    if not text or not char_name:
        return None
    hits = re.findall(rf"『{re.escape(char_name)}\([^』]*气血:(\d+)%/", text)
    return int(hits[-1]) if hits else None


def detect_target_killed(text: str, target_name: str = "") -> bool:
    """Detect whether the combat target died in the given output chunk."""
    if not text:
        return False
    if "你消灭了武当山周围" in text:
        return True
    if target_name and f"{target_name}死了" in text:
        return True
    if not target_name and ("死了。" in text or "死了\n" in text):
        return True
    return False


def detect_unconscious(text: str) -> bool:
    """Detect knockout or rescue to 太极真意阁."""
    return bool(text and any(m in text for m in UNCONSCIOUS_MARKERS))


def detect_flee_trigger(text: str, room_hints: Sequence[str] = ()) -> bool:
    """Detect wimpy flee, flee failure, or unexpected room exit."""
    if not text:
        return False
    if any(m in text for m in FLEE_TRIGGER_MARKERS):
        return True
    return any(h and h in text for h in room_hints)


def parse_qishi(text: str) -> Optional[int]:
    """Return the latest own 气势 percentage reported in combat text, or None."""
    if not text:
        return None
    hits = QISHI_RE.findall(text) + QISHI_LOW_RE.findall(text)
    if not hits:
        return None
    # Use the last occurrence in text order.
    last = None
    for m in re.finditer(r"气势：(\d+)%|蓄势不足，目前只积累了(\d+)%气势", text):
        last = int(m.group(1) or m.group(2))
    return last


def count_aggro_lines(text: str) -> int:
    """Count active aggro notices in a combat output chunk."""
    if not text:
        return 0
    return len(AGGRO_RE.findall(text))


def has_wielded_weapon(inv_text: str) -> bool:
    """Check PKUXKX inventory output for an equipped main weapon ([主兵])."""
    if not inv_text or "[主兵] --" in inv_text:
        return False
    if "主兵" not in inv_text:
        return True
    line = inv_text.split("主兵", 1)[0].splitlines()[-1]
    return "--" not in line


def compute_safe_jiali(
    max_neili: int,
    neili: int,
    *,
    cap: int = 25,
    min_neili: int = 250,
) -> int:
    """Compute a conservative jiali value that will not starve exert recover."""
    if cap <= 0 or max_neili < 400 or neili < min_neili:
        return 0
    return min(cap, max(10, max_neili // 25))


# ---------------------------------------------------------------- engine


class CombatEngine:
    """Stateful, reusable combat controller built on top of base.bot.Bot."""

    def __init__(
        self,
        bot,
        config: Optional[CombatConfig] = None,
        *,
        send_fn: Optional[Callable[..., str]] = None,
        log_fn: Optional[Callable[[str], None]] = None,
    ):
        self.bot = bot
        self.config = config or wudang_sword_config()
        self._send = send_fn or bot.send
        self._log = log_fn or (lambda msg: None)
        self._perform_cd: dict[str, float] = {}
        self._active_jiali: Optional[int] = None
        self._last_vitals: dict = {}
        self._last_vitals_at: float = 0.0
        self._qishi: Optional[int] = None

    def read_vitals(self, retries: int = 2) -> dict:
        """Read hpbrief, tolerating the server's hpbrief throttle.

        Live logs show a second `hpbrief` sent within ~2s of the previous one is
        silently ignored (no `#a,b,c` reply).  Returning {} in that case made
        prepare() compute jiali 0 and skip powerup.  Retry after the throttle
        window, then fall back to the most recent successful reading.
        """
        for attempt in range(retries + 1):
            st = self.bot.hpbrief() or {}
            if st.get("max_qi", 0) > 0 or st.get("max_neili", 0) > 0:
                self._last_vitals = dict(st)
                self._last_vitals_at = time.monotonic()
                return dict(st)
            if attempt < retries:
                time.sleep(2.5)
        if self._last_vitals and time.monotonic() - self._last_vitals_at < 120.0:
            self._log("combat: hpbrief unavailable; reusing last successful vitals")
            return dict(self._last_vitals)
        return {}

    def ensure_weapon(
        self,
        inventory_fn: Optional[Callable[[], str]] = None,
        fallback_fn: Optional[Callable[[], bool]] = None,
    ) -> bool:
        """Ensure a weapon is wielded; re-wield from bag or call fallback_fn."""
        get_inv = inventory_fn or (lambda: self._send("i", wait=2.0))
        if has_wielded_weapon(get_inv()):
            return True
        for cmd in self.config.weapon_cmds:
            out = self._send(cmd, wait=2.0)
            if any(k in out for k in ("装备", "抽出一", "握在手中")):
                return True
        if has_wielded_weapon(get_inv()):
            return True
        if fallback_fn is not None and fallback_fn():
            return has_wielded_weapon(get_inv())
        return False

    def _spend_cached_neili(self, amount: int) -> None:
        if self._last_vitals and "neili" in self._last_vitals:
            self._last_vitals["neili"] = max(0, int(self._last_vitals.get("neili", 0)) - int(amount))

    def set_jiali(self, value: int) -> None:
        """Set jiali only when it actually changes."""
        if self._active_jiali == value:
            return
        self._send(f"jiali {value}", wait=1.5, quiet=0.3)
        self._active_jiali = value

    def prepare(
        self,
        *,
        apply_buffs: bool = True,
        check_weapon: bool = True,
        inventory_fn: Optional[Callable[[], str]] = None,
        weapon_fallback_fn: Optional[Callable[[], bool]] = None,
    ) -> bool:
        """Configure wimpy, safe jiali, weapon, and pre-combat buffs (0 busy)."""
        st = self.read_vitals()
        mnl = st.get("max_neili", 0)
        nl = st.get("neili", 0)
        self._send(f"wimpy {self.config.wimpy}", wait=2.0)
        self._active_jiali = None  # force sync before fight
        if st:
            jiali = compute_safe_jiali(
                mnl,
                nl,
                cap=self.config.jiali_cap,
                min_neili=self.config.jiali_min_neili,
            )
            self.set_jiali(jiali)
        else:
            # Unknown vitals: do not clobber jiali with 0 based on a failed read.
            self._log("combat: vitals unknown before fight; leaving jiali unchanged")
        weapon_ok = (
            self.ensure_weapon(
                inventory_fn=inventory_fn,
                fallback_fn=weapon_fallback_fn,
            )
            if check_weapon
            else True
        )
        if apply_buffs:
            self.apply_pre_buffs(st=st)
        return weapon_ok

    def apply_pre_buffs(self, st: Optional[dict] = None) -> None:
        """Cast pre-combat buffs (e.g. yun powerup) when neili is sufficient.

        If vitals could not be read, still attempt the buff: a failed read is not
        evidence of low neili, and an already-active powerup is refused harmlessly.
        """
        if not self.config.pre_buffs:
            return
        cur = st if st else self.read_vitals()
        known = bool(cur)
        nl = cur.get("neili", 0)
        for cmd, min_nl in self.config.pre_buffs:
            if (not known) or nl >= min_nl:
                out = self._send(cmd, wait=2.0, quiet=0.4)
                if "提升自己的战斗力" in out:
                    nl = max(0, nl - 100)
                    if self._last_vitals:
                        self._last_vitals["neili"] = nl
                elif "已经在运功中" in out:
                    self._log("combat: powerup already active")
                else:
                    self._log("combat: powerup not confirmed: " + " ".join(out.split())[:80])

    def recover(
        self,
        *,
        min_qi_pct: float = 0.90,
        min_neili_pct: float = 0.75,
        max_rounds: int = 16,
        min_jing_pct: float = 0.0,
    ) -> bool:
        """Heal wounds, restore qi/jing, and dazuo neili back up in a safe room.

        min_jing_pct is measured against max_jing.  The server's wimpy flee
        triggers when jing/max_jing (not jing/eff_jing) drops to the wimpy
        ratio (inherit/char/char.c), and 冰魄寒毒 wounds eff_jing while leaving
        jing == eff_jing, so the old jing < eff_jing check never noticed.
        2027-01-02 22:14: jing was 136/243 (56%) with wimpy 65, and the next
        土匪头 round fled on the first heartbeat into 小树林.
        """
        for _ in range(max_rounds):
            st = self.bot.hpbrief()
            if not st:
                self.bot.ensure_online()
                continue
            mq = st.get("max_qi", 0)
            eq = st.get("eff_qi", mq)
            qi = st.get("qi", mq)
            mj = st.get("max_jing", 0)
            ej = st.get("eff_jing", mj)
            jing = st.get("jing", ej)
            mnl = st.get("max_neili", 0)
            nl = st.get("neili", 0)
            if mq <= 0:
                continue
            if eq < mq * 0.90 and nl >= 50:
                out = self._send("yun heal", wait=8.0, quiet=1.5)
                self._active_jiali = 0  # taiji-shengong/heal.c resets jiali to 0
                if "战斗中" in out:
                    return False
                continue
            if qi < eq * min_qi_pct and nl >= 30:
                self._send("yun recover", wait=2.5, quiet=0.5)
                continue
            if ej > 0 and jing < ej * 0.85 and nl >= 30:
                self._send("yun regenerate", wait=2.5, quiet=0.5)
                continue
            if min_jing_pct > 0 and mj > 0 and jing < mj * min_jing_pct:
                if jing < ej * 0.98 and nl >= 30:
                    self._send("yun regenerate", wait=2.5, quiet=0.5)
                else:
                    # eff_jing itself is wounded; regenerate cannot lift jing
                    # above it.  Wait for natural recovery / poison to wear off.
                    time.sleep(3.0)
                continue
            if mnl > 0 and nl < mnl * min_neili_pct:
                amt = min(qi - 25, max(10, mnl - nl + 30), 150)
                if amt >= 10:
                    out = self._send(
                        f"dazuo {amt}",
                        wait=25.0,
                        quiet=1.0,
                        until=r"运功完毕|站了起来|你的气不足|战斗中|正在战斗",
                    )
                    if "战斗中" in out or "正在战斗" in out:
                        return False
                    self._send("yun recover", wait=2.5, quiet=0.5)
                    continue
            jing_ok = (
                min_jing_pct <= 0
                or mj <= 0
                or jing >= mj * min_jing_pct
            )
            if (
                qi >= mq * min_qi_pct
                and eq >= mq * 0.85
                and (mnl == 0 or nl >= mnl * min_neili_pct)
                and jing_ok
            ):
                return True
            time.sleep(1.5)
        st = self.bot.hpbrief() or {}
        mq = st.get("max_qi", 0)
        mnl = st.get("max_neili", 0)
        mj = st.get("max_jing", 0)
        if min_jing_pct > 0 and mj > 0 and st.get("jing", mj) < mj * min_jing_pct:
            self._log(
                f"combat: jing {st.get('jing')}/{mj} still below {int(min_jing_pct * 100)}% of max_jing; not safe to fight (wimpy flees on low jing)"
            )
            return False
        return bool(
            mq > 0
            and st.get("qi", 0) >= mq * 0.75
            and st.get("eff_qi", 0) >= mq * 0.75
            and (mnl == 0 or st.get("neili", 0) >= min(mnl * 0.50, 150))
        )

    def _maybe_perform(self, st: dict, now: float) -> bool:
        """Execute at most one ready perform according to priority, vitals and 气势."""
        mq = st.get("max_qi", 0)
        qi = st.get("qi", mq)
        nl = st.get("neili", 0)
        qi_pct = (qi / mq) if mq > 0 else 1.0
        for spec in self.config.performs:
            if spec.min_qishi > 0 and (self._qishi is None or self._qishi < spec.min_qishi):
                continue
            if st and (nl < spec.min_neili + PERFORM_NEILI_MARGIN or qi_pct < spec.min_qi_pct):
                continue
            last = self._perform_cd.get(spec.cmd, 0.0)
            if now - last < spec.cooldown:
                continue
            self._perform_cd[spec.cmd] = now
            out = self._send(spec.cmd, wait=1.5, quiet=0.3)
            self._log("combat: " + spec.cmd + " -> " + " ".join(out.split())[:100])
            q = parse_qishi(out)
            if q is not None:
                self._qishi = q
            if "内力不足" in out or "内力不够" in out:
                # Server refused for neili: cached value was too high. Mark it low so
                # we do not immediately retry the same perform.
                if self._last_vitals:
                    self._last_vitals["neili"] = min(int(self._last_vitals.get("neili", 0)), spec.min_neili - 1)
                self._perform_cd[spec.cmd] = now + spec.cooldown
                continue
            if "蓄势不足" in out:
                # Not enough 气势 yet; retry once it builds up.
                self._perform_cd[spec.cmd] = 0.0
                continue
            if "自顾不暇" in out:
                # Target already busy (e.g. chan); check next perform or wait.
                continue
            if "没有" in out and "绝招" in out:
                # Disable unsupported perform for this session.
                self._perform_cd[spec.cmd] = now + 3600.0
                continue
            return True
        return False

    def engage(
        self,
        target_id: Optional[str],
        *,
        char_name: str = "",
        target_name: str = "",
        on_retreat: Optional[Callable[[], None]] = None,
        verify_fn: Optional[Callable[[], Optional[str]]] = None,
        retreat_room_hints: Sequence[str] = (),
        max_seconds: Optional[float] = None,
    ) -> CombatResult:
        """Engage a target in combat until victory, retreat, unconscious, or timeout.

        verify_fn: optional callback invoked when combat output goes quiet; may return
            OUTCOME_VICTORY, OUTCOME_RETREAT, OUTCOME_UNCONSCIOUS, or None to keep waiting.
        """
        started = time.monotonic()
        budget = max_seconds if max_seconds is not None else self.config.max_round_seconds
        deadline = started + budget
        performs_used = 0
        recovers_used = 0
        self._qishi = None  # 气势 resets between fights

        out = ""
        if target_id:
            out = self._send(f"kill {target_id}", wait=2.5, quiet=0.5)
            if "这里没有这个人" in out:
                return CombatResult(
                    outcome=OUTCOME_MISSING_TARGET,
                    reason="target not in room",
                    rounds_elapsed=time.monotonic() - started,
                )

        while time.monotonic() < deadline:
            chunk = self.bot.wait_output(1.0, quiet=0.3)
            combined = (out + "\n" + chunk) if out else chunk
            out = ""

            if detect_target_killed(combined, target_name):
                self._send("yun recover", wait=1.5, quiet=0.3)
                return CombatResult(
                    outcome=OUTCOME_VICTORY,
                    reason="target defeated",
                    rounds_elapsed=time.monotonic() - started,
                    performs_used=performs_used,
                    recovers_used=recovers_used,
                )

            if detect_unconscious(combined):
                if hasattr(self.bot, "is_unconscious") and self.bot.is_unconscious():
                    self.bot.wait_until_awake()
                return CombatResult(
                    outcome=OUTCOME_UNCONSCIOUS,
                    reason="knocked out / rescued",
                    rounds_elapsed=time.monotonic() - started,
                    performs_used=performs_used,
                    recovers_used=recovers_used,
                )

            if self.config.retreat_on_multi_aggro and count_aggro_lines(combined) >= 2:
                if on_retreat:
                    on_retreat()
                return CombatResult(
                    outcome=OUTCOME_MULTI_AGGRO,
                    reason="surrounded by multiple attackers",
                    rounds_elapsed=time.monotonic() - started,
                    performs_used=performs_used,
                    recovers_used=recovers_used,
                )

            if detect_flee_trigger(combined, retreat_room_hints):
                if on_retreat:
                    on_retreat()
                return CombatResult(
                    outcome=OUTCOME_RETREAT,
                    reason="wimpy/escape trigger",
                    rounds_elapsed=time.monotonic() - started,
                    performs_used=performs_used,
                    recovers_used=recovers_used,
                )

            if any(m in combined for m in DISARM_MARKERS):
                self._log("combat: weapon disarmed/broken, attempting re-wield")
                self.ensure_weapon()

            hit_pct = parse_combat_qi_pct(combined, char_name)
            if hit_pct is not None and hit_pct <= int(self.config.retreat_qi_pct * 100):
                if on_retreat:
                    on_retreat()
                return CombatResult(
                    outcome=OUTCOME_RETREAT,
                    reason=f"heavy hit left {hit_pct}% qi",
                    rounds_elapsed=time.monotonic() - started,
                    performs_used=performs_used,
                    recovers_used=recovers_used,
                )

            q = parse_qishi(combined)
            if q is not None:
                self._qishi = q

            # Cast a ready perform before spending the tick on hpbrief/recover:
            # 气势 is known from combat text, and recover previously took every
            # tick once qi dropped below 85%, starving performs entirely.
            if self._maybe_perform(self._last_vitals or {}, time.monotonic()):
                performs_used += 1
                continue

            st = self.read_vitals(retries=0)
            mq = st.get("max_qi", 0)
            eq = st.get("eff_qi", mq)
            qi = st.get("qi", mq)
            ej = st.get("eff_jing", st.get("max_jing", 0))
            jing = st.get("jing", ej)
            nl = st.get("neili", 0)

            mj = st.get("max_jing", 0)
            jing_flee_pct = (self.config.wimpy + 5) / 100.0
            if mq > 0 and (
                qi < mq * self.config.retreat_qi_pct
                or eq < mq * self.config.retreat_eff_qi_pct
                or nl < self.config.retreat_neili
                or (mj > 0 and jing < mj * jing_flee_pct)
            ):
                if on_retreat:
                    on_retreat()
                return CombatResult(
                    outcome=OUTCOME_RETREAT,
                    reason=f"low vitals (qi={qi}/{mq} eff={eq} nl={nl})",
                    rounds_elapsed=time.monotonic() - started,
                    performs_used=performs_used,
                    recovers_used=recovers_used,
                )

            # Throttle jiali down to 0 if neili drops below reserve
            if nl < self.config.jiali_min_neili and (self._active_jiali or 0) > 0:
                self.set_jiali(0)

            if mq > 0 and qi < eq * self.config.recover_qi_pct and nl >= 40:
                self._send("yun recover", wait=1.5, quiet=0.3)
                recovers_used += 1
                # kungfu/skill/force/recover.c: in combat recover costs 100 neili.
                # Keep the cached vitals honest so the next perform check does not
                # use the pre-recover neili (18:18:01 recover 489 -> ~389, then
                # 太极剑·缠 refused with 「你的内力不足」 at 18:18:06).
                self._spend_cached_neili(COMBAT_RECOVER_NEILI_COST)
            elif ej > 0 and jing < ej * self.config.recover_jing_pct and nl >= 40:
                self._send("yun regenerate", wait=1.5, quiet=0.3)
                recovers_used += 1
                self._spend_cached_neili(COMBAT_RECOVER_NEILI_COST)

            if not chunk.strip() and verify_fn is not None:
                verdict = verify_fn()
                if verdict is not None:
                    if verdict == OUTCOME_RETREAT and on_retreat:
                        on_retreat()
                    return CombatResult(
                        outcome=verdict,
                        reason="verify_fn",
                        rounds_elapsed=time.monotonic() - started,
                        performs_used=performs_used,
                        recovers_used=recovers_used,
                    )

        if on_retreat:
            on_retreat()
        return CombatResult(
            outcome=OUTCOME_TIMEOUT,
            reason="round time budget elapsed",
            rounds_elapsed=time.monotonic() - started,
            performs_used=performs_used,
            recovers_used=recovers_used,
        )
