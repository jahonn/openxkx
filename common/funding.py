"""练功资金管理：查询余额、取出零头，必要时在同一进程中去曲阜抄经。"""
import re

from quests import qufu_chaojing as q


INSUFFICIENT = (
    "没有存那么多的钱", "没有存这么多", "没有这么多", "没有那么多",
    "存款不足", "余额不足", "钱不够", "没有这么多存款",
)
BANK_FIELDS = (
    ("金条", 100000),
    ("黄金", 10000),
    ("白银", 100),
    ("铜板", 1),
)


def _personal(text):
    from common import continuous_train as ct
    return ct.clean(text)


def parse_bank(text):
    """解析个人存款为铜板；截断或未知回复返回 None，不当成 0。"""
    from common import free_train as ft
    t = ft.strip_ansi(text or "")
    lines = []
    for raw in t.splitlines():
        s = raw.strip().lstrip(">").strip()
        if s.startswith(">>>") or re.match(r"【[^】]+】", s):
            continue
        lines.append(s)

    # 钱庄 check 的回复含有「告诉你」，普通 clean() 会把它过滤掉。
    for s in reversed(lines):
        m = re.search(r"^钱眼开(?:翻了翻帐簿|[^：:]{0,20})，告诉你：[“「\"]?您在敝商号共存有(.*?)(?:，以阁下|[”」\"]|$)", s)
        if m:
            body = m.group(1).strip()
            if body in ("无", "0", "零"):
                return 0
            total = 0
            pos = 0
            pattern = re.compile(r"([零一二两三四五六七八九十百千万\d,]+?)\s*(?:锭|条|两|枚|文)\s*(金条|黄金|白银|铜板)")
            for part in pattern.finditer(body):
                if body[pos:part.start()].strip():
                    return None
                num = part.group(1).replace(",", "")
                total += q._num(num) * dict(BANK_FIELDS)[part.group(2)]
                pos = part.end()
            return total if pos and not body[pos:].strip() else None
        if re.match(r"^钱眼开.*您在敝商号没有存款", s):
            return 0

    starts = [i for i, s in enumerate(lines) if "存款详情" in s]
    if not starts:
        return None
    start = starts[-1]
    table = lines[start:]
    structured = lines[start].startswith("┌")
    if structured:
        ends = [i for i, s in enumerate(table) if s.startswith("└")]
        if not ends:
            return None
        table = table[:ends[0]]

    values = {}
    for s in table[1:]:
        for label, mult in BANK_FIELDS:
            m = re.search(r"(?:^|│|\s)" + label + r"\s*[：:]\s*([^│]*?)(?:│|$)", s)
            if not m:
                continue
            v = m.group(1).strip().replace(",", "")
            if v in ("无", "没有", "0"):
                values[label] = 0
                continue
            n = re.fullmatch(r"([零一二两三四五六七八九十百千万\d]+)\s*(锭|条|两|枚|文)", v)
            if not n:
                return None
            values[label] = q._num(n.group(1)) * mult
    required = [k for k, _ in BANK_FIELDS] if structured else ["黄金", "白银"]
    if any(k not in values for k in required):
        return None
    return sum(values.values())


QUEST_ALLOWED = re.compile(
    r"^(?:look|hp|hpbrief|i|score 存款|"
    r"node walk (?:yz_cj|cj_yz|sms_sjy|sjy_sms)|"
    r"ask sengren about (?:job|工号|done)|write jing|"
    r"report [\u4e00-\u9fff]{1,10}|eat (?:jitui|hu bing)|drink (?:jiudai|pot))$"
)


class FundingBot:
    """把曲阜任务的指令限制在抄经及往返路线内，并沿用练功进程的停止和验证检查。"""

    def __init__(self, trainer):
        self.t = trainer

    def __getattr__(self, name):
        return getattr(self.t.bot, name)

    def send(self, cmd, wait=4.0):
        from common import continuous_train as ct
        t = self.t
        if not QUEST_ALLOWED.fullmatch(cmd):
            raise ct.Halt("forbidden_command", cmd)
        t.check()
        t.scan_passive()
        if t.fainted:
            raise ct.Halt("fainted", "曲阜抄经途中昏倒")
        out = t.bot.send(cmd, wait=wait) or ""
        if cmd in ("ask sengren about job", "ask sengren about 工号"):
            personal = ct.clean(out)
            if "工号" in personal and "我看你是机器人吧" not in personal and "怎么又是你" not in personal:
                urls = q.URL_RE.findall(personal)
                if len(set(urls)) == 1:
                    t.job_url = urls[0]
        check_funding_text(t, out)
        t.scan_passive()
        if getattr(t.bot, "disconnected", False):
            raise ct.Halt("disconnected", "曲阜抄经途中连接断开")
        return out


def strip_job_url(t, text):
    url = getattr(t, "job_url", None)
    if getattr(t, "funding", False) and url:
        return re.sub(re.escape(url) + r"(?!\d)", "", text or "")
    return text or ""


def check_funding_text(t, text):
    from common import continuous_train as ct
    personal = ct.clean(strip_job_url(t, text))
    if ct.verification(personal) or "我看你是机器人吧" in personal or "怎么又是你" in personal:
        raise ct.Halt("verification_required", "曲阜抄经期间游戏要求验证，等待人工处理")
    t.observe(ct.clean(text))
    for line in ct.clean(text).splitlines():
        if re.match(r"^你的?.*(?:死亡了|死了)|^看起来.+想杀死你！?$", line) or \
                re.match(r"^你(?:已经)?(?:正在战斗|被.+攻击)", line):
            raise ct.Halt("unsafe_status", line)
        title = ct.ROOM_TITLE_RE.match(line)
        if title and title.group(1).startswith("皇城"):
            raise ct.Halt("unsafe_status", "曲阜路线出现皇城地点：" + title.group(1))
    if t.fainted:
        raise ct.Halt("fainted", "曲阜抄经途中昏倒")


class FundingMixin:
    def bank_balance(self):
        from common import continuous_train as ct
        last = ""
        for attempt in range(3):
            self.send("score 存款", 4)
            last = self.last_raw
            value = parse_bank(last)
            if value is not None:
                return value
            self.log("钱庄余额读取失败（第%d次）：%s" % (attempt + 1, ct.ContinuousTrainer.response_text(last)))
            if attempt < 2:
                self.wait(3 * (attempt + 1))
        # score 不可用时到钱庄用 check 再核对一次。
        self.go("bank")
        self.send("check", 4)
        value = parse_bank(self.last_raw)
        if value is not None:
            return value
        self.fail("bank_unavailable", "读取钱庄余额", self.last_raw or last, 4)

    def _withdraw(self, cmd, inv, bank):
        from common import continuous_train as ct
        last = ""
        for attempt in range(3):
            if self.location != "bank":
                self.go("bank")
            before = inv["money"]
            last = self.send(cmd, 4)
            inv = self.inv()
            if inv["money"] > before:
                self.log("钱庄取款成功 %s 现金=%d铜" % (cmd, inv["money"]))
                return inv, "ok"
            if any(x in last for x in INSUFFICIENT):
                self.log("钱庄取款被拒 %s：%s" % (cmd, ct.ContinuousTrainer.response_text(last)))
                return inv, "insufficient"
            if ct.TRANSIENT_RE.search(last):
                if attempt < 2:
                    self.retry_transient(cmd, last, attempt)
                    inv = self.inv()
                    if inv["money"] > before:
                        return inv, "ok"
                    now_bank = self.bank_balance()
                    if now_bank != bank:
                        self.log("钱庄余额已变化，重新核对取款结果：%d -> %d铜" % (bank, now_bank))
                        return inv, "changed"
                    continue
                self.fail("no_money", cmd, last, attempt + 1)

            # 回复不明时只复查，不盲目再次取款。
            self.wait(3)
            inv = self.inv()
            if inv["money"] > before:
                self.log("钱庄取款成功 %s 现金=%d铜" % (cmd, inv["money"]))
                return inv, "ok"
            now_bank = self.bank_balance()
            if now_bank != bank:
                self.log("钱庄余额已变化，重新核对取款结果：%d -> %d铜" % (bank, now_bank))
                return inv, "changed"
            self.fail("withdrawal_uncertain", cmd, last, attempt + 1)
        self.fail("no_money", cmd, last, 3)

    def ensure_money(self, min_copper, withdraw_silver=10, minimum=None):
        """先查实际余额；不足 10 两时取出余款，总资金不够时自动抄经赚钱。"""
        from common import continuous_train as ct
        inv = self.inv()
        if inv["money"] >= min_copper:
            return inv
        essential = min_copper if minimum is None else min(min_copper, max(1, minimum))
        earned = False

        for attempt in range(4):
            bank = self.bank_balance()
            inv = self.inv()
            self.log("资金核对：随身现金=%d铜，钱庄存款=%d铜，需要=%d铜" %
                     (inv["money"], bank, min_copper))
            if inv["money"] >= min_copper:
                return inv

            if self.auto_earn and inv["money"] + bank < essential:
                if earned:
                    raise ct.Halt("no_money", "抄经后资金仍不足：随身%d铜，钱庄%d铜，至少需要%d铜" %
                                  (inv["money"], bank, essential))
                if self.funding_error:
                    raise ct.Halt("no_money", "本次运行此前抄经赚钱失败：" + self.funding_error)
                earned = True
                self.earn_money(self.earn_rounds)
                inv = self.inv()
                continue

            if bank <= 0:
                raise ct.Halt("no_money", "钱庄余额为 0，随身现金=%d铜，需要=%d铜" %
                              (inv["money"], essential))

            desired = max(withdraw_silver, (min_copper - inv["money"] + 99) // 100)
            desired = min(desired, 30)
            silver = min(desired, bank // 100)
            if silver >= 1:
                cmd = "qu %d silver" % silver
                if silver < desired:
                    self.log("钱庄存款不足，改为取出剩余的%d两白银" % silver)
            else:
                # 只剩不足一两的铜板。
                cmd = "qu %d coin" % bank
            self.go("bank")
            inv, result = self._withdraw(cmd, inv, bank)
            if result in ("insufficient", "changed"):
                continue
            if inv["money"] >= min_copper:
                return inv

            # 取完整两后，若还剩铜板且现金仍不够，再取铜板。
            remaining = self.bank_balance()
            if 0 < remaining < 100 and silver >= 1:
                inv, result = self._withdraw("qu %d coin" % remaining, inv, remaining)
                if result in ("insufficient", "changed"):
                    continue
                if inv["money"] >= min_copper:
                    return inv
            if self.auto_earn and inv["money"] + remaining < essential:
                continue
            detail = "取款后现金=%d铜，钱庄剩余=%d铜，预计需要=%d铜" % (
                inv["money"], remaining, min_copper)
            self.log(detail)
            raise ct.Halt("no_money", detail)
        raise ct.Halt("no_money", "多次核对钱庄余额后仍未能取款，需要%d铜" % min_copper)

    def _quest_location(self, cb):
        room = None
        for attempt in range(3):
            room = cb.where()
            if room:
                return room
            if attempt < 2:
                self.wait(2)
        return room

    def _return_from_qufu(self, cb):
        from common import continuous_train as ct
        for attempt in range(2):
            out = ""
            room = None
            for look in range(3):
                out = cb.look()
                room = q.room_name(out)
                if room:
                    break
                self.wait(2)
            known = ct.identify(out)
            if known:
                self.location = known
                if known != "square":
                    self.go("square")
                return
            self.location = None
            try:
                if room == "经石峪":
                    cb.node_walk("sjy_sms", expect="石门寺")
                    room = cb.room
                if room == "石门寺":
                    cb.node_walk("cj_yz", expect="中央广场")
                out = cb.look()
                known = ct.identify(out)
                if known == "square":
                    self.location = "square"
                    self.log("曲阜抄经已返回扬州中央广场")
                    return
                detail = "返程后位置为 %s" % (q.room_name(out) or "未知")
            except q.ChaojingError as e:
                detail = str(e)
            self.log("曲阜返程失败（第%d次）：%s" % (attempt + 1, detail))
            if attempt == 0:
                self.wait(5)
        raise ct.Halt("navigation_failed", "曲阜抄经后未能返回扬州：" + detail)

    def _prepare_funding_supplies(self):
        """出发前只用随身食物和水，避免递归购买。"""
        hp = self.get_hp()
        inv = self.inv()
        for _ in range(6):
            if hp["食物"] >= hp["食物上限"] * .75:
                break
            food = next((k for k in ("jitui", "hu bing") if inv.get(k, 0)), None)
            if not food:
                break
            out = self.send("eat " + food, 3)
            if "吃得干干净净" in out:
                inv = self.inv()
            new = self.get_hp()
            if new["食物"] <= hp["食物"]:
                break
            hp = new
        for _ in range(6):
            if hp["饮水"] >= hp["饮水上限"] * .75:
                break
            container = next((c for c in ("jiudai", "pot")
                              if inv.get(c) and self.container_state(c, inv) == "water"), None)
            if not container:
                break
            self.send("drink " + container, 3)
            new = self.get_hp()
            if new["饮水"] <= hp["饮水"]:
                break
            hp = new
        water_available = any(inv.get(c) and self.container_state(c, inv) == "water"
                              for c in ("jiudai", "pot"))
        if not water_available:
            self.go("tea")
            self.send("fillall", 4)
            if hp["饮水"] < hp["饮水上限"] * .55:
                self.send("drink", 4)
                hp = self.get_hp()
        return hp

    def earn_money(self, rounds=None):
        from common import continuous_train as ct
        rounds = self.earn_rounds if rounds is None else rounds
        if self.funding:
            raise ct.Halt("funding_busy", "已在进行曲阜抄经")
        self.check_age(force=True)
        self.log("开始自动赚钱：曲阜抄经，计划%d轮" % rounds)
        initial_bank = self.bank_balance()
        self._prepare_funding_supplies()
        self.go("square")
        if self.compact_hp and not self.compact_enabled:
            self.compact_status()
        self.save_state("earning")

        done = 0
        failed = 0
        errors = []
        cb = q.ChaojingBot(
            FundingBot(self), data_dir=self.dir,
            fullme_solver=self._stop_for_verification,
            password_reader=self.funding_password_reader,
            image_fetcher=self.funding_image_fetcher,
            sleep=lambda seconds: self.wait(seconds),
        )
        # 限制单轮内部尝试次数，外层也限制失败次数。
        self.funding = True
        self.job_url = None
        try:
            try:
                arrived = False
                for attempt in range(2):
                    try:
                        out = cb.look()
                        if q.room_name(out) != "石门寺":
                            if ct.identify(out) != "square":
                                raise q.ChaojingError("出发位置未知：%s" % (q.room_name(out) or "未知"))
                            self.location = None
                            cb.node_walk("yz_cj", expect="石门寺")
                        arrived = True
                        break
                    except q.ChaojingError as e:
                        errors.append("前往石门寺第%d次失败：%s" % (attempt + 1, e))
                        self.log(errors[-1])
                        if attempt == 0:
                            self.wait(5)
                if arrived:
                    while done < rounds and failed < 2:
                        self.check()
                        if done or failed:
                            self.check_age(force=True)
                        try:
                            if self._quest_location(cb) != "石门寺":
                                raise q.ChaojingError("抄经前不在石门寺（当前 %s）" % (cb.room or "未知"))
                            result = cb.run_round(max_attempts=2)
                        except q.ChaojingError as e:
                            result = {"ok": False, "reason": str(e)}
                        if result.get("ok"):
                            done += 1
                            self.log("曲阜抄经完成 %d/%d 轮，钱庄存款=%s两" %
                                     (done, rounds, result.get("deposit_silver")))
                            self.save_state("earning")
                        else:
                            failed += 1
                            reason = result.get("reason") or result.get("error") or "未知原因"
                            errors.append(str(reason))
                            self.log("曲阜抄经失败（第%d/2次）：%s；位置=%s" %
                                     (failed, reason, cb.room or "未知"))
                            if failed < 2:
                                self.wait(5)
            except ct.Halt:
                raise
            # 正常完成或普通任务失败时返回扬州；验证、死亡、断线和停止请求立即停下。
            self._return_from_qufu(cb)
        finally:
            self.funding = False
            self.job_url = None

        bank = self.bank_balance()
        self.log("自动赚钱结束：完成%d/%d轮，钱庄存款=%d铜（变化%+d铜）%s" %
                 (done, rounds, bank, bank - initial_bank,
                  "；失败原因：" + "；".join(errors) if errors else ""))
        if done == 0 or bank <= initial_bank:
            self.funding_error = "；".join(errors) or "抄经后钱庄余额未增加"
            raise ct.Halt("no_money", "曲阜抄经赚钱失败：" + self.funding_error)
        return done

    @staticmethod
    def _stop_for_verification(_bot):
        from common import continuous_train as ct
        raise ct.Halt("verification_required", "游戏要求验证，等待人工处理")

    def fund_run(self):
        """独立执行一次储备抄经；与持续练功共用进程锁。"""
        import os
        from common import continuous_train as ct
        self.start_time = self.clock()
        try:
            p = os.path.join(self.dir, "session.log")
            self.event_offset = os.path.getsize(p) if os.path.exists(p) else None
            self.check_age(force=True)
            done = self.earn_money(self.earn_rounds)
            self.location = "square"
            self.send("save", 4)
            self.save_state("stopped", "funding_completed")
            return {"reason": "funding_completed", "rounds": done,
                    "bank_copper": self.bank_balance()}
        except ct.Halt as e:
            self.log("自动赚钱停止 reason=%s detail=%s" % (e.reason, e.detail))
            self.save_state("stopped", e.reason)
            return {"reason": e.reason, "detail": e.detail}
