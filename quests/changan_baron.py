#!/usr/bin/env python3
"""长安男爵（缉拿罪犯）免战破案脚本。

男爵任务在长安京兆府侧厅发布：``ask shaoyin about 任务信息`` 查看任务表，
``record <任务标识>`` 领取（可能触发 fullme 验证），到案发点附近向路人
``ask <路人> about 消息`` 收集线索，最后 ``testify <路人id>`` 向官府指认，
回侧厅 ``ask shaoyin about 领赏`` 领奖。

推理规则（已在游戏内多次验证，与 Wiki「男爵任务」任务技巧一致）：
  * 无辜路人要么不说，要么说真话（真盗贼满足该特征）；
  * 盗贼要么不说，要么说假话（盗贼自己不满足该特征）；
  * 推论 1：路人 A 提供特征 X，则除 A 以外所有不满足 X 的路人都不是盗贼；
  * 推论 2：路人 A 提供特征 X 且 A 自身满足 X，则 A 不是盗贼，且 X 为真。

安全约束：本脚本**绝不**发送 ``ask <id> about 盗贼``（会进入战斗），只使用
免战的 ``testify``；只有在唯一锁定、所有已发现路人都已询问、询问人数达到
证据下限时才指认。

CLI（数据目录默认仓库根目录，可用 OPENXKX_DIR 指定以支持多号隔离）：
  python3 quests/changan_baron.py list                 查看任务列表
  python3 quests/changan_baron.py solve [--dry-run]    解当前已领取的任务
  python3 quests/changan_baron.py run [--rounds N] [--priority 挑战,普通,简单]
  python3 quests/changan_baron.py offline LOG [--ansi RAW]   离线复盘日志
"""
import argparse
import json
import os
import re
import sys
import time
from collections import deque

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

DATA_DIR = os.environ.get("OPENXKX_DIR") or REPO_ROOT

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\\\)|\x1b[()][A-Za-z0-9]")


def strip_ansi(text):
    return ANSI_RE.sub("", text or "")


# --------------------------------------------------------------------------
# 外观解析
# --------------------------------------------------------------------------

# 路人描述行 -> (性别, 身高, 体型)。来源：Wiki 男爵任务特征对照表，并与
# 已用 2026-12-30 的真实 look 输出逐条核对。
DESC_TABLE = {
    "这是一位身材异常魁梧高大的行人": ("female", "tall", "fat"),
    "这是一位娇小玲珑的行人": ("female", "short", "slim"),
    "这是一位身材丰满矮小的行人": ("female", "short", "fat"),
    "这是一个丰胸细腰，身材苗条挺拔的行人": ("female", "tall", "slim"),
    "这是一位宛如一根竹竿的行人": ("male", "tall", "slim"),
    "这是一位矮小粗胖的行人": ("male", "short", "fat"),
    "这是一位高大魁梧的行人": ("male", "tall", "fat"),
    "这是一位矮小灵活的行人": ("male", "short", "slim"),
}
DESC_RE = re.compile(r"这是一[位个][^。\n]*行人。")

# ANSI 前景色 -> 深浅。深色组 黑30 红31 蓝34 紫35；浅色组 绿32 黄33 青36 白37。
DARK_COLORS = {30, 31, 34, 35}
LIGHT_COLORS = {32, 33, 36, 37}

CLOTH_SILK = ("丝织长衫", "丝绸短襦", "绸袍", "丝织儒衫", "丝织襦衫", "轻罗纱", "旗袍", "粉红绸衫", "绸衫")
CLOTH_PADDED = ("鹤氅", "长袄", "棉袄", "狼皮袄", "短袄", "比甲", "夹袄", "皮袄")
CLOTH_CLOTH = ("坎肩", "圆领衫", "灰布衫", "灰马褂", "百褶裙", "蓝马褂", "短打劲装", "天蓝锦袍", "布衣", "布衫", "马褂")

SHOE_BOOT = ("牛皮短靴", "马靴", "女式短靴", "女式长靴", "薄底快靴", "七星剑靴")
SHOE_CLOTH = ("绣花小鞋", "绣花鞋", "锦鞋", "凤鞋", "千层底布鞋", "布鞋", "麻鞋")
SHOE_SANDAL = ("木屐", "草鞋", "破鞋", "凉鞋")

CN_NUM = {"十": 10, "二十": 20, "三十": 30, "四十": 40, "五十": 50, "六十": 60,
          "七十": 70, "八十": 80, "九十": 90}


def age_group(years):
    """年龄段：40 以下青年，40-60（不含 60）中年，60 及以上老年。"""
    if years is None:
        return None
    if years < 40:
        return "young"
    if years < 60:
        return "middle"
    return "old"


def _classify_item(name, groups):
    for group, names in groups:
        for n in names:
            if n in name:
                return group
    return None


def cloth_material(name):
    return _classify_item(name or "", (("silk", CLOTH_SILK), ("padded", CLOTH_PADDED), ("cloth", CLOTH_CLOTH)))


def shoe_style(name):
    return _classify_item(name or "", (("boot", SHOE_BOOT), ("cloth", SHOE_CLOTH), ("sandal", SHOE_SANDAL)))


def _color_before(raw_line, item_name):
    """Return the ANSI foreground colour code in effect at item_name, or None."""
    idx = raw_line.find(item_name)
    if idx < 0:
        return None
    code = None
    for m in re.finditer(r"\x1b\[([0-9;]*)m", raw_line[:idx]):
        params = m.group(1).split(";")
        if params == [""]:
            code = None
            continue
        i = 0
        while i < len(params):
            p = params[i]
            if p == "":
                i += 1
                continue
            p = int(p)
            if p == 0:
                code = None
            elif 30 <= p <= 37:
                code = p
            elif p == 39:
                code = None
            elif p in (38, 48) and i + 1 < len(params):
                if params[i + 1] == "5":
                    i += 2
                elif params[i + 1] == "2":
                    i += 4
            i += 1
    return code


def color_group(code):
    if code in DARK_COLORS:
        return "dark"
    if code in LIGHT_COLORS:
        return "light"
    return None


def _item_line(text, verb):
    lines = (text or "").splitlines()
    for line in lines:
        if verb in line and "□" in line:
            return line
    for line in lines:
        if verb in line:
            return line
    return None


def _item_name(line, verb):
    if not line:
        return None
    m = re.search(re.escape(verb) + r"\s*(.+?)\s*\(", line)
    if m:
        return m.group(1).strip()
    m = re.search(re.escape(verb) + r"\s*(\S+)", line)
    return m.group(1).strip() if m else None


def parse_npc_profile(look_text, ansi_text=None, npc_id=None):
    """解析 ``look <npc>`` 输出为结构化外观。

    look_text 可以是去掉颜色的 session.log 文本；衣服/鞋子的深浅只能从带 ANSI
    的文本得到：传入 ansi_text（session.raw.log 中对应片段），或 look_text 本身
    带 ANSI。无法判断的字段为 None。
    """
    raw = look_text or ""
    if ansi_text is None and "\x1b[" in raw:
        ansi_text = raw
    text = strip_ansi(raw)
    p = {
        "id": npc_id, "name": None, "is_pedestrian": False,
        "gender": None, "genders": [], "eunuch": False,
        "age": None, "age_years": None, "height": None, "build": None,
        "cloth_name": None, "cloth_material": None, "cloth_color": None,
        "shoe_name": None, "shoe_style": None, "shoe_color": None,
        "hair": None, "desc": None,
    }
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if re.search(r"\bLV\s+\d+", line):
            for nxt in lines[i + 1:i + 3]:
                m = re.search(r"([^\s()]+)\(([A-Za-z][A-Za-z '\-]*)\)\s*$", nxt.strip())
                if m:
                    p["name"] = m.group(1)
                    if not p["id"]:
                        p["id"] = m.group(2).strip().lower()
                    break
            break
    m = DESC_RE.search(text)
    desc_gender = None
    if m:
        p["desc"] = m.group(0)
        key = m.group(0).rstrip("。")
        if key in DESC_TABLE:
            p["is_pedestrian"] = True
            desc_gender, p["height"], p["build"] = DESC_TABLE[key]
    pronoun = None
    m = re.search(r"(他|她)看起来约([一二三四五六七八九十]+)多?岁", text)
    if m:
        pronoun = m.group(1)
        years = CN_NUM.get(m.group(2))
        if years is not None:
            p["age_years"] = years
            p["age"] = age_group(years)
    if pronoun is None:
        if "她" in text and "他" not in text:
            pronoun = "她"
        elif "他" in text:
            pronoun = "他"
    pron_gender = {"他": "male", "她": "female"}.get(pronoun)
    if desc_gender:
        # 太监：女性体态描述 + 男性代词「他」，男女特征都算符合。
        if desc_gender == "female" and pron_gender == "male":
            p["eunuch"] = True
            p["gender"] = "eunuch"
            p["genders"] = ["male", "female"]
        else:
            p["gender"] = desc_gender
            p["genders"] = [desc_gender]
    elif pron_gender:
        p["gender"] = pron_gender
        p["genders"] = [pron_gender]

    for line in lines:
        if "头发" in line or "短发" in line:
            if re.search(r"灰白|花白|白发|全白", line):
                p["hair"] = "gray"
            elif "黑" in line:
                p["hair"] = "black"
            break
        if "光光的脑袋" in line:
            p["hair"] = "bald"
            break

    p["cloth_name"] = _item_name(_item_line(text, "身穿一件"), "身穿一件")
    p["cloth_material"] = cloth_material(p["cloth_name"])
    p["shoe_name"] = _item_name(_item_line(text, "脚蹬一双"), "脚蹬一双")
    p["shoe_style"] = shoe_style(p["shoe_name"])
    if ansi_text:
        want_name = p["name"]
        raw_lines = ansi_text.splitlines()
        # If the ANSI text is a longer tail (raw log), keep only the last look
        # block of this NPC.
        if want_name:
            starts = [i for i, l in enumerate(raw_lines)
                      if want_name + "(" in strip_ansi(l) and "□" not in l]
            if starts:
                raw_lines = raw_lines[starts[-1]:starts[-1] + 25]
        for raw_line in raw_lines:
            plain = strip_ansi(raw_line)
            if p["cloth_name"] and "身穿一件" in plain and p["cloth_color"] is None:
                p["cloth_color"] = color_group(_color_before(raw_line, p["cloth_name"]))
            if p["shoe_name"] and "脚蹬一双" in plain and p["shoe_color"] is None:
                p["shoe_color"] = color_group(_color_before(raw_line, p["shoe_name"]))
    return p


# --------------------------------------------------------------------------
# 线索解析
# --------------------------------------------------------------------------

NO_INFO_MARKERS = ("我啥消息也不了解", "你已经问过了", "就了解那么多消息")

# (正则, 特征, 取值)。顺序重要：先匹配更具体的说法。
CLUE_PATTERNS = [
    (r"女盗贼|女流浪者|女人|女子|女性", "gender", "female"),
    (r"男子|男人|男性|流浪汉", "gender", "male"),
    (r"高个子|个子很高|身材高大", "height", "tall"),
    (r"矮个子|个子不太高|个子很矮|身材矮小", "height", "short"),
    (r"竹竿|猴子|偏瘦|很瘦|瘦子", "build", "slim"),
    (r"发胖|发福|胖子|很胖|有点胖|身材胖", "build", "fat"),
    (r"非常年轻|年轻人|青年|年纪很轻", "age", "young"),
    (r"中年|老大不小", "age", "middle"),
    (r"头发花白|白发苍苍|老年人|埋入棺材", "age", "old"),
    (r"浅色衣服|身穿浅色", "cloth_color", "light"),
    (r"深色衣服|身穿深色", "cloth_color", "dark"),
    (r"丝绸", "cloth_material", "silk"),
    (r"夹袄|棉袄", "cloth_material", "padded"),
    (r"布衣", "cloth_material", "cloth"),
    (r"浅色鞋子|浅色的鞋", "shoe_color", "light"),
    (r"深色鞋子|深色的鞋", "shoe_color", "dark"),
    (r"凉鞋", "shoe_style", "sandal"),
    (r"布鞋", "shoe_style", "cloth"),
    (r"靴子", "shoe_style", "boot"),
]


def parse_clue(ask_text):
    """解析 ``ask <npc> about 消息`` 的回复。

    status: "clue"（给出特征）、"none"（不说 / 已问过）、"absent"（这里没有这个人）、
    "unknown"（说了话但无法识别特征）。speaker 为说话人中文名。
    """
    text = strip_ansi(ask_text or "")
    res = {"status": "unknown", "speaker": None, "feature": None, "value": None, "text": ""}
    m = re.search(r"你向(.+?)问道", text)
    if m:
        res["speaker"] = m.group(1).strip()
    if "这里没有这个人" in text:
        res["status"] = "absent"
        return res
    if "你说话太快" in text:
        res["status"] = "too_fast"
        return res
    quotes = re.findall(r"说道：「(.*?)」", text, re.S)
    said = " ".join(q.strip() for q in quotes)
    res["text"] = said
    if any(k in said for k in NO_INFO_MARKERS):
        res["status"] = "none"
        return res
    if not quotes:
        return res
    for pat, feat, val in CLUE_PATTERNS:
        if re.search(pat, said):
            res.update(status="clue", feature=feat, value=val)
            return res
    return res


# --------------------------------------------------------------------------
# 排除法求解
# --------------------------------------------------------------------------

FEATURE_CN = {
    ("gender", "male"): "男", ("gender", "female"): "女",
    ("height", "tall"): "高", ("height", "short"): "矮",
    ("build", "slim"): "瘦", ("build", "fat"): "胖",
    ("age", "young"): "青年", ("age", "middle"): "中年", ("age", "old"): "老年",
    ("cloth_color", "light"): "浅色衣服", ("cloth_color", "dark"): "深色衣服",
    ("cloth_material", "silk"): "丝绸衣服", ("cloth_material", "cloth"): "布衣",
    ("cloth_material", "padded"): "夹袄",
    ("shoe_color", "light"): "浅色鞋子", ("shoe_color", "dark"): "深色鞋子",
    ("shoe_style", "boot"): "靴子", ("shoe_style", "cloth"): "布鞋",
    ("shoe_style", "sandal"): "凉鞋",
}


def feature_cn(feature, value):
    return FEATURE_CN.get((feature, value), "%s=%s" % (feature, value))


def satisfies(profile, feature, value):
    """True/False；外观未知时返回 None（不能据此排除）。"""
    if profile is None:
        return None
    if feature == "gender":
        gs = profile.get("genders") or ([profile["gender"]] if profile.get("gender") else [])
        if not gs:
            return None
        return value in gs
    v = profile.get(feature)
    if v is None:
        return None
    return v == value


def _norm_profiles(profiles):
    out = {}
    if isinstance(profiles, dict):
        items = list(profiles.items())
    else:
        items = [(p.get("id") or p.get("name"), p) for p in profiles]
    for k, p in items:
        p = dict(p)
        key = k or p.get("id") or p.get("name")
        p.setdefault("id", key)
        out[key] = p
    return out


def _norm_clues(clues):
    out = []
    for c in clues or []:
        if isinstance(c, dict):
            if c.get("status") not in (None, "clue"):
                continue
            sp, f, v = c.get("speaker"), c.get("feature"), c.get("value")
        else:
            sp, f, v = c[0], c[1], c[2]
        if sp is None or f is None:
            continue
        out.append((sp, f, v))
    return out


def solve_thief(profiles, clues, asked=None, min_asked=5, unasked=None):
    """排除法求解盗贼。

    profiles: {id: profile} 或 profile 列表。
    clues: [(speaker, feature, value)] 或 parse_clue 结果；speaker 可为 id 或中文名。
    asked: 已询问人数（默认按已发现人数减去 unasked 计算）。
    unasked: 已发现但尚未询问的路人。
    min_asked: 证据下限（实测只问 4～5 人时 testify 提示「没有采集到足够的证据」）。
    """
    profs = _norm_profiles(profiles)
    alias = {}
    name_to_id = {}
    for pid, p in profs.items():
        name_to_id[pid] = pid
        if p.get("name"):
            name_to_id.setdefault(p["name"], pid)

    # 「look luren」会落到房间里第一个路人身上，之后又按名字 look 一次：按中文名去重。
    by_name = {}
    for pid in list(profs):
        nm = profs[pid].get("name")
        if not nm:
            continue
        if nm in by_name:
            keep, drop = by_name[nm], pid
            if keep == "luren":
                keep, drop = pid, keep
                by_name[nm] = keep
            profs.pop(drop, None)
            alias[drop] = keep
        else:
            by_name[nm] = pid

    innocent = {pid: [] for pid in profs}
    support = {pid: [] for pid in profs}
    unknown_notes = []

    def label(pid):
        p = profs.get(pid) or {}
        return p.get("name") or str(pid)

    for sp, f, v in _norm_clues(clues):
        sp = alias.get(sp, sp)
        sid = name_to_id.get(sp, sp)
        if sid not in profs:
            # 「ask guo about 消息」这类缩写：按 id 前缀匹配唯一路人
            pref = [pid for pid in profs if str(pid).startswith(str(sp) + " ") or str(pid) == str(sp)]
            if len(pref) == 1:
                sid = pref[0]
        fcn = feature_cn(f, v)
        sp_sat = satisfies(profs.get(sid), f, v)
        if sid not in profs:
            support.setdefault(sid, [])
            innocent.setdefault(sid, [])
        if sp_sat is True:
            innocent[sid].append("自己说「%s」且自身符合，说明说的是真话，必无辜" % fcn)
        elif sp_sat is False:
            support[sid].append("自己说「%s」但自身不符合，可能是说谎的盗贼" % fcn)
        else:
            support[sid].append("自己说「%s」但自身该特征未知" % fcn)
        for pid, p in profs.items():
            if pid == sid:
                continue
            sat = satisfies(p, f, v)
            if sat is False:
                innocent[pid].append("不符合 %s 所述的「%s」" % (label(sid), fcn))
            elif sat is None:
                unknown_notes.append("%s 的「%s」外观未知，无法据 %s 的线索排除" % (label(pid), f, label(sid)))

    candidates = [pid for pid in profs if not innocent.get(pid)]
    unasked = list(unasked or [])
    n_asked = asked if asked is not None else (len(profs) - len(unasked))
    diagnosis = []
    missed = False
    if not profs:
        missed = True
        diagnosis.append("没有收集到任何路人外观")
    if profs and not candidates:
        missed = True
        diagnosis.append("所有已发现路人都被排除，盗贼很可能在未搜索到的相邻房间")
    if unasked:
        diagnosis.append("还有 %d 个已发现路人未询问：%s" % (len(unasked), "、".join(map(str, unasked))))
    if n_asked < min_asked:
        missed = True
        diagnosis.append("已询问 %d 人，少于证据下限 %d，疑似漏搜周边房间或证据不足" % (n_asked, min_asked))
    if len(candidates) > 1:
        diagnosis.append("候选不唯一：%s" % "、".join(label(c) for c in candidates))
    eliminated_others = any(innocent[p] for p in profs if not candidates or p != candidates[0])
    if len(candidates) == 1 and len(profs) > 1 and not eliminated_others:
        diagnosis.append("没有任何排除发生，唯一候选并不可靠")

    unique = len(candidates) == 1
    thief = candidates[0] if unique else None
    safe = bool(unique and not missed and not unasked and n_asked >= min_asked
                and (len(profs) == 1 or eliminated_others))
    reasons = {}
    for pid in profs:
        r = []
        if innocent.get(pid):
            r.extend("排除：" + x for x in innocent[pid])
        else:
            r.append("未被任何线索排除")
            r.extend(support.get(pid) or [])
        reasons[pid] = r
    return {
        "candidates": candidates,
        "candidate_names": [label(c) for c in candidates],
        "innocent": {pid: v for pid, v in innocent.items() if v},
        "reasons": reasons,
        "thief": thief,
        "thief_name": label(thief) if thief else None,
        "unique": unique,
        "asked_count": n_asked,
        "missed_rooms_suspected": missed,
        "diagnosis": diagnosis + unknown_notes,
        "safe_to_testify": safe,
    }


# --------------------------------------------------------------------------
# 任务列表 / 奖励解析
# --------------------------------------------------------------------------

TASK_RE = re.compile(r"^\s*(\d+_\d+)\s+缉拿罪犯「(简单|普通|挑战|困难)」\s+(\S+)\s+(\S+)\s+(\S+)", re.M)
DIFFICULTIES = ("简单", "普通", "挑战", "困难")
# 免战指认奖励（实测：简单 2、普通 4、挑战 12、困难 24）
TESTIFY_REWARD = {"简单": 2, "普通": 4, "挑战": 12, "困难": 24}
DEFAULT_PRIORITY = ("挑战", "普通", "简单")


def parse_task_list(text):
    tasks = []
    for m in TASK_RE.finditer(strip_ansi(text or "")):
        tasks.append({"id": m.group(1), "difficulty": m.group(2), "status": m.group(3),
                      "start": m.group(4), "deadline": m.group(5)})
    return tasks


def choose_task(tasks, priority=DEFAULT_PRIORITY):
    order = {d: i for i, d in enumerate(priority)}
    avail = [t for t in tasks if t["status"] == "新建" and t["difficulty"] in order]
    avail.sort(key=lambda t: order[t["difficulty"]])
    return avail[0] if avail else None


_DIGITS = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def cn_to_int(s):
    if not s:
        return None
    if s in _DIGITS:
        return _DIGITS[s]
    if s == "十":
        return 10
    if "十" in s:
        a, _, b = s.partition("十")
        return (_DIGITS.get(a, 1) if a else 1) * 10 + (_DIGITS.get(b, 0) if b else 0)
    return None


def parse_reward(text):
    m = re.search(r"奖励爵位贡献([一二三四五六七八九十]+)点", strip_ansi(text or ""))
    return cn_to_int(m.group(1)) if m else None


# --------------------------------------------------------------------------
# 房间解析
# --------------------------------------------------------------------------

EXIT_WORD = {
    "north": "n", "south": "s", "east": "e", "west": "w",
    "northeast": "ne", "northwest": "nw", "southeast": "se", "southwest": "sw",
    "northup": "nu", "southup": "su", "eastup": "eu", "westup": "wu",
    "northdown": "nd", "southdown": "sd", "eastdown": "ed", "westdown": "wd",
    "up": "u", "down": "d", "enter": "enter", "out": "out",
}
OPPOSITE = {"n": "s", "s": "n", "e": "w", "w": "e", "ne": "sw", "sw": "ne", "nw": "se", "se": "nw",
            "nu": "sd", "sd": "nu", "su": "nd", "nd": "su", "eu": "wd", "wd": "eu", "wu": "ed", "ed": "wu",
            "u": "d", "d": "u", "enter": "out", "out": "enter"}
MOVE_DIRS = set(OPPOSITE)

ROOM_LINE_RE = re.compile(r"^(\S.*?)\s+-\s*\S?\s*$")
PERSON_RE = re.compile(r"^\s*(.*?)\(([A-Za-z][A-Za-z '\-]*)\)\s*$")
NON_PEDESTRIAN = ("庙祝", "功德箱", "衙役", "少尹", "京兆尹", "店小二", "和尚", "金吾卫", "郎将", "酒袋",
                  "守卫", "官兵", "官兵", "野果", "葫芦", "牌子", "流氓", "行者", "平民", "大榕树",
                  "菜贩子", "小贩", "牙人", "赌鬼", "轩辕三光", "管家", "掌柜", "老板")


def parse_room(text):
    """从移动 / look 输出解析最后一个房间：name, exits, people[(显示名, id)]。"""
    lines = strip_ansi(text or "").splitlines()
    idx = None
    for i, l in enumerate(lines):
        if ROOM_LINE_RE.match(l) and i + 1 < len(lines) and lines[i + 1].startswith("    "):
            idx = i
    if idx is None:
        return None
    name = ROOM_LINE_RE.match(lines[idx]).group(1).strip()
    exits, people = [], []
    seen_exits = False
    for l in lines[idx + 1:]:
        s = l.strip()
        if not seen_exits and re.match(r"这里(?:明显的|唯一的|没有任何明显的)?(?:出口|方向)", s):
            seen_exits = True
            for w in re.findall(r"[a-z]+", s):
                if w in EXIT_WORD and EXIT_WORD[w] not in exits:
                    exits.append(EXIT_WORD[w])
            continue
        if seen_exits:
            if s.startswith(">"):
                break
            m = PERSON_RE.match(l)
            if m and not s.startswith("□") and l.startswith("    "):
                people.append((m.group(1).strip(), m.group(2).strip().lower()))
    return {"name": name, "exits": exits, "people": people}


def is_pedestrian_candidate(display, pid):
    return not any(k in display for k in NON_PEDESTRIAN)


# --------------------------------------------------------------------------
# 运行流程
# --------------------------------------------------------------------------

class ForbiddenCommand(Exception):
    pass


def is_forbidden(cmd):
    c = " ".join((cmd or "").strip().lower().split())
    if c.startswith("ask ") and "盗贼" in c:
        return True
    return c.split(" ")[0] in ("kill", "fight", "hit", "killall")



# 从京兆府侧厅出发的常见案发点路线。来自顾清和实盘走动记录。
SCENE_ROUTES = {
    "大雁塔": ["e", "n", "e", "s", "s", "s", "e", "e"],
    "大慈恩寺": ["e", "n", "e", "s", "s", "s", "e"],
    "东市": ["e", "n", "e", "e", "e", "s"],
    "西市": ["e", "n", "w", "s"],
    "国子监": ["e", "n", "e", "e", "n"],
    "春明门大街": ["e", "n", "e", "e"],
    "通化门大街": ["e", "n", "n", "n"],
    "顺街": ["e", "n", "e", "s", "s", "e"],
    "朱雀大街": ["e", "n", "e"],
    "函谷琴苑": ["e", "n", "e", "e", "s"],
    "荐福寺": ["e", "n", "e", "s", "e"],
    "小雁塔": ["e", "n", "e", "s", "e"],
    "曲江池边": ["e", "n", "e", "s", "s", "s", "e", "se"],
}

# 顺街有东西两处。东侧在朱雀大街往东，西侧在朱雀大街往西。
SCENE_ALTERNATES = {
    "顺街": [
        ["e", "n", "e", "s", "s", "e"],
        ["e", "n", "e", "s", "s", "w"],
    ],
}

LOCATION_URL_RE = re.compile(r"https?://fullme\.pkuxkx\.net/robot\.php\?filename=\d+")


def extract_location_url(text):
    m = LOCATION_URL_RE.search(text or "")
    return m.group(0) if m else None


def match_scene_name(text):
    """从识别文本里找出路线表中的地点名，长名优先。"""
    t = re.sub(r"\s+", "", text or "")
    names = sorted(SCENE_ROUTES, key=len, reverse=True)
    for name in names:
        if name in t:
            return name
    return None


def _rotate_pngs(data):
    try:
        from PIL import Image
    except ImportError:
        return [data]
    import io
    im = Image.open(io.BytesIO(data)).convert("RGB")
    out = []
    for ang in (0, 90, -90, 180):
        rot = im.rotate(ang, expand=True)
        rot = rot.resize((max(1, rot.width * 3), max(1, rot.height * 3)), Image.NEAREST)
        buf = io.BytesIO()
        rot.save(buf, format="PNG")
        out.append(buf.getvalue())
    return out


def recognize_location_images(images, data_dir=None):
    """用 fullme 的抓图结果和 Gemini 密钥识别地点名。失败返回 None。"""
    import base64
    import urllib.request
    from common import fullme
    key = fullme.get_api_key(data_dir)
    if not key or not images:
        return None
    views = []
    for img in images[:2]:
        views.extend(_rotate_pngs(img))
    prompt = ("这些图是同一张长安男爵任务地点图的不同旋转。图中有一个长安地名，可能被旋转。"
              "只输出地名本身，例如：大雁塔、小雁塔、国子监、顺街、东市、西市、通化门大街、"
              "长乐坊、大慈恩寺、春明门大街。不要解释。")
    parts = [{"text": prompt}]
    for img in views:
        parts.append({"inline_data": {"mime_type": "image/png",
                                      "data": base64.b64encode(img).decode("ascii")}})
    body = {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": 0, "maxOutputTokens": 256}}
    model = fullme.get_model(data_dir)
    url = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent" % model
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={
        "Content-Type": "application/json", "x-goog-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=40) as resp:
            data = json.loads(resp.read().decode())
        text = fullme.parse_gemini_response(data)
    except Exception:
        return None
    return match_scene_name(text) or (text or None)


def read_scene_from_accept(accept_text, data_dir=None, fetcher=None, recognizer=None):
    url = extract_location_url(accept_text)
    if not url:
        return None
    try:
        if fetcher is None:
            from common import fullme
            images = fullme.fetch_captcha_frames(url, frames=1)
        else:
            images = fetcher(url)
    except Exception:
        return None
    if recognizer is None:
        name = recognize_location_images(images, data_dir=data_dir)
    else:
        name = recognizer(images)
    return match_scene_name(name or "")


class CharacterDown(Exception):
    pass


IMPERIAL_GATE_EXITS = {
    "朱雀门": {"s"},
    "安福门": {"w"},
}
IMPERIAL_ROOMS = (
    "内城墙", "安福门城楼", "朱雀门城楼", "承天门", "承天门大街", "承天门横街",
    "尚书省", "左金吾卫府", "右金吾卫府",
)


def is_imperial_move(room, d):
    """男爵搜索禁止进入皇城；已知皇城门口只允许返回城内街道。"""
    if not room or d not in MOVE_DIRS:
        return False
    name = room.get("name")
    if name in IMPERIAL_GATE_EXITS:
        return d not in IMPERIAL_GATE_EXITS[name]
    if name in IMPERIAL_ROOMS or (name or "").startswith("内城墙"):
        return True
    return False


class BaronBot:
    """长安男爵免战破案流程。bot 只需实现 send(cmd, wait=...)，可选 note(msg)。"""

    def __init__(self, bot, data_dir=None, radius=3, min_asked=5, dry_run=False,
                 fullme_solver=None, log=None, sleep=time.sleep):
        self.bot = bot
        self.data_dir = data_dir or os.environ.get("OPENXKX_DIR") or REPO_ROOT
        self.radius = radius
        self.min_asked = min_asked
        self.dry_run = dry_run
        self.fullme_solver = fullme_solver
        self._log = log
        self.sleep = sleep
        self.sent = []
        self.contribution = self._load_state().get("contribution", 0)
        self.trail = []
        self.last_accept = ""
        self.location_fetcher = None
        self.location_recognizer = None

    # ----- logging / state -----
    def log(self, msg):
        if self._log:
            self._log(msg)
        try:
            with open(os.path.join(self.data_dir, "baron.log"), "a", encoding="utf-8") as f:
                f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
        except OSError:
            pass

    def _state_path(self):
        return os.path.join(self.data_dir, "baron_state.json")

    def _load_state(self):
        try:
            with open(self._state_path(), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _save_state(self):
        try:
            os.makedirs(self.data_dir, exist_ok=True)
            with open(self._state_path(), "w", encoding="utf-8") as f:
                json.dump({"contribution": self.contribution,
                           "updated": time.strftime("%Y-%m-%d %H:%M:%S")}, f, ensure_ascii=False)
        except OSError:
            pass

    # ----- sending with safety guard -----
    def send(self, cmd, wait=4.0):
        if is_forbidden(cmd):
            raise ForbiddenCommand("禁止的指令（男爵只走免战指认）：%s" % cmd)
        if is_imperial_move(getattr(self, "_guard_room", None), cmd):
            self.log("avoid imperial area: %s -> %s" % (self._guard_room.get("name"), cmd))
            return "这个方向没有出路。（男爵脚本避开皇城）"
        self.sent.append(cmd)
        self.log(">>> " + cmd)
        out = self.bot.send(cmd, wait=wait) or ""
        if cmd in MOVE_DIRS or cmd in ("look", "l"):
            room = parse_room(out)
            if room:
                self._guard_room = room
        if any(k in strip_ansi(out) for k in (
                "金吾卫卫士大喝道", "右金吾卫将军大喝道", "左金吾卫将军大喝道",
                "你的死亡经过已经被记录")):
            self._guard_room = None
            self.log("character attacked by imperial guards or down; stopping immediately")
            raise CharacterDown("角色遭到皇城守卫攻击或已经倒下，停止男爵任务")
        return out

    def _fullme_pending(self, out):
        return ("fullme.pkuxkx.net" in out or "robot.php" in out or "怎么又是你" in out
                or "我看你是机器人吧" in out)

    def solve_fullme(self):
        solver = self.fullme_solver
        if solver is None:
            from common import fullme
            solver = fullme.solve_fullme
        self.log("fullme required")
        return bool(solver(self.bot))

    # ----- tasks -----
    def list_tasks(self, retries=3, retry_wait=75.0):
        """查询任务列表。少尹询问冷却大约一分钟，而且冷却期间再问会重新计时。
        回复「你刚刚才问过」时列表为空，不能当成没有任务；必须安静等到冷却结束再问。"""
        out = self.send("ask shaoyin about 任务信息", wait=5.0)
        tries = 0
        while "刚刚才问过" in out and tries < retries:
            tries += 1
            self.sleep(retry_wait)
            out = self.send("ask shaoyin about 任务信息", wait=5.0)
        return parse_task_list(out), out

    def accept(self, task_id):
        out = self.send("record %s" % task_id, wait=6.0)
        if self._fullme_pending(out) and "案情" not in out:
            if not self.solve_fullme():
                self.last_accept = out
                return False, out
            out = self.send("record %s" % task_id, wait=6.0)
        self.last_accept = out
        return ("案情" in out), out

    def cancel(self):
        return self.send("record cancel", wait=4.0)

    # ----- look with colour -----
    def _raw_tail(self, nbytes=40000):
        path = os.path.join(self.data_dir, "session.raw.log")
        try:
            with open(path, "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - nbytes))
                data = f.read()
        except OSError:
            return ""
        return decode_raw_log(data)

    def look_npc(self, pid):
        out = self.send("look %s" % pid, wait=4.0)
        ansi = out if "\x1b[" in out else (self._raw_tail() or None)
        return parse_npc_profile(out, ansi_text=ansi, npc_id=pid), out

    def ask_npc(self, pid):
        out = self.send("ask %s about 消息" % pid, wait=4.0)
        return parse_clue(out), out

    def look_room(self):
        return parse_room(self.send("look", wait=4.0))

    # ----- exploration -----
    def collect(self, radius=None):
        """围绕当前房间深度优先遍历 radius 格（回溯式 BFS 顺序），收集路人外观与线索。

        每个房间到达后重新 look 再扫描，因为路人会在案发点附近走动；
        每走一步都按反方向退回，结束时人仍在出发点。
        """
        radius = self.radius if radius is None else radius
        profiles, clues, asked = {}, [], set()
        checked = set()
        visited = set()
        self.rooms_visited = 0

        def scan():
            room = self.look_room()
            if not room:
                return None
            for display, pid in room["people"]:
                if pid in checked or not is_pedestrian_candidate(display, pid):
                    continue
                checked.add(pid)
                prof, raw = self.look_npc(pid)
                if "这里没有这个人" in raw or not prof.get("is_pedestrian"):
                    continue
                prof["id"] = pid
                prof["room"] = room["name"]
                profiles[pid] = prof
                clue, araw = self.ask_npc(pid)
                if clue["status"] == "absent":
                    checked.discard(pid)
                    profiles.pop(pid, None)
                    continue
                asked.add(pid)
                if clue["status"] == "clue":
                    clues.append((pid, clue["feature"], clue["value"]))
                elif clue["status"] == "unknown":
                    self.log("unparsed clue from %s: %s" % (pid, clue.get("text")))
                self.log("pedestrian %s(%s) @%s: %s | clue=%s" % (
                    prof.get("name"), pid, room["name"], prof.get("desc"), clue.get("text")))
            return room

        # 同名同出口的街道可能是不同房间，按相对坐标区分。
        delta = {
            "n": (0, 1, 0), "s": (0, -1, 0), "e": (1, 0, 0), "w": (-1, 0, 0),
            "ne": (1, 1, 0), "nw": (-1, 1, 0), "se": (1, -1, 0), "sw": (-1, -1, 0),
            "nu": (0, 1, 1), "su": (0, -1, 1), "eu": (1, 0, 1), "wu": (-1, 0, 1),
            "nd": (0, 1, -1), "sd": (0, -1, -1), "ed": (1, 0, -1), "wd": (-1, 0, -1),
            "u": (0, 0, 1), "d": (0, 0, -1),
        }

        def room_key(room, pos):
            return (pos, room["name"])

        def destination(pos, d):
            v = delta.get(d, (0, 0, 0))
            return tuple(pos[k] + v[k] for k in range(3))

        def walk(depth, room, came_from=None, pos=(0, 0, 0)):
            if room is None:
                return
            key = room_key(room, pos)
            if key in visited:
                scan()
                return
            visited.add(key)
            self.rooms_visited += 1
            scan()
            if depth >= radius or self.rooms_visited >= 30:
                return
            back = OPPOSITE.get(came_from) if came_from else None
            for d in list(room["exits"]):
                if d not in MOVE_DIRS or d in ("enter", "out") or d == back:
                    continue
                if self.rooms_visited >= 30:
                    break
                next_pos = destination(pos, d)
                out = self.send(d, wait=4.0)
                if self._blocked(out):
                    continue
                nxt = parse_room(out) or self.look_room()
                # 没被挡住就视为已经移动。相邻同名街道的房间名和出口可能相同。
                moved = not self._blocked(out)
                try:
                    if moved and nxt is not None:
                        if room_key(nxt, next_pos) in visited:
                            # 已知坐标的房间可能走进了新的路人，只扫描出现的新人。
                            if any(pid not in checked and is_pedestrian_candidate(display, pid)
                                   for display, pid in nxt.get("people", [])):
                                scan()
                        else:
                            walk(depth + 1, nxt, d, next_pos)
                finally:
                    if moved:
                        self._go_back(d)

        start = self.look_room()
        walk(0, start)
        return {"profiles": profiles, "clues": clues, "asked": asked}

    def _go_back(self, d):
        back = OPPOSITE.get(d)
        if back:
            self.send(back, wait=4.0)

    def solve_collected(self, collected):
        profs = collected["profiles"]
        unasked = [p for p in profs if p not in collected["asked"]]
        return solve_thief(profs, collected["clues"], asked=len(collected["asked"]),
                           min_asked=self.min_asked, unasked=unasked)

    def _room_has_id(self, pid):
        room = self.look_room()
        if not room:
            return False, room
        want = (pid or "").strip().lower()
        for display, got in room.get("people") or []:
            if got.lower() == want:
                return True, room
        return False, room

    def find_target_nearby(self, pid, radius=2):
        """若指认目标不在当前房间，在附近 radius 格内寻找并走过去。"""
        here, room = self._room_has_id(pid)
        if here:
            return True
        if not room:
            return False
        start_trail = len(self.trail)

        def dfs(depth, room):
            if depth >= radius or not room:
                return False
            for d in list(room.get("exits") or []):
                if d not in MOVE_DIRS or d in ("enter", "out", "u", "d"):
                    continue
                if not self.step(d):
                    continue
                found, nxt = self._room_has_id(pid)
                if found:
                    return True
                if dfs(depth + 1, nxt):
                    return True
                back = OPPOSITE.get(d)
                if back:
                    self.send(back, wait=4.0)
                    if self.trail and self.trail[-1] == d:
                        self.trail.pop()
            return False

        return dfs(0, room)

    def testify(self, pid):
        if not self.find_target_nearby(pid):
            self.log("testify skipped: %s not found nearby" % pid)
            return "absent", ""
        out = self.send("testify %s" % pid, wait=5.0)
        if "命令格式是testify" in out or "这里没有这个人" in out:
            return "absent", out
        if "正准备潜逃的罪犯" in out:
            return "success", out
        if "没有采集到足够的证据" in out:
            return "insufficient", out
        if "错误地指证" in out:
            return "wrong", out
        return "unknown", out

    def claim(self):
        out = self.send("ask shaoyin about 领赏", wait=5.0)
        pts = parse_reward(out)
        if pts:
            self.contribution += pts
            self._save_state()
        self.log("claim: +%s, total %s" % (pts, self.contribution))
        return pts, out

    def _room_has_pedestrian(self, room):
        if not room:
            return False
        for display, pid in room["people"]:
            if not is_pedestrian_candidate(display, pid):
                continue
            prof, raw = self.look_npc(pid)
            if "这里没有这个人" not in raw and prof.get("is_pedestrian"):
                return True
        return False


    def _blocked(self, out):
        t = out or ""
        return ("没有出路" in t or "无法进入" in t or "撞在墙上" in t or "不能" in t and "走" in t)

    def _room_name(self, out=None):
        room = parse_room(out) if out else None
        if room:
            return room.get("name")
        room = self.look_room()
        return room.get("name") if room else None

    def step(self, d):
        """走一步并记录成功的移动，供之后原路返回。"""
        before = self._room_name()
        out = self.send(d, wait=4.0)
        if self._blocked(out):
            return False
        after_room = parse_room(out)
        after = after_room.get("name") if after_room else self._room_name()
        if after and before and after == before and d not in ("enter", "out"):
            # 同名街道相邻时房间名可能相同，仍视为移动成功，除非输出明确受阻。
            pass
        self.trail.append(d)
        return True

    def return_to_hall(self):
        """沿已记录路径反向回到京兆府侧厅。"""
        for d in reversed(self.trail):
            back = OPPOSITE.get(d)
            if back:
                self.send(back, wait=4.0)
        self.trail = []
        name = self._room_name()
        if name != "京兆府侧厅":
            self.log("return_to_hall ended at %s" % name)
            return False
        return True

    def follow_route(self, route):
        done = []
        for d in route:
            if not self.step(d):
                self.log("route blocked at %s after %s" % (d, done))
                return False
            done.append(d)
        return True

    def locate_by_image(self):
        name = read_scene_from_accept(
            self.last_accept, data_dir=self.data_dir,
            fetcher=self.location_fetcher, recognizer=self.location_recognizer)
        self.log("location image => %s" % name)
        if not name or name not in SCENE_ROUTES:
            return None, name
        route = list(SCENE_ROUTES[name])
        if not self.follow_route(route):
            return None, name
        return route, name

    def locate_scene(self, search_radius=8, max_rooms=80):
        """从当前房间向外寻找男爵路人刷新点。

        任务列表的「任务地点」固定显示「某地」，接任务后的文字也不给出地点，
        因此按房间里是否出现「行人」外观来定位。找到后停在该房间，并返回从
        出发点走过来的方向序列，便于之后原路返回京兆府侧厅。找不到则回到出发点。
        """
        path = []
        visited = set()
        seen = [0]

        def key_of(room):
            return (room["name"], tuple(sorted(room["exits"])))

        def dfs(depth, room, came_from):
            if room is None:
                return False
            key = key_of(room)
            if key in visited:
                return False
            visited.add(key)
            seen[0] += 1
            if self._room_has_pedestrian(room):
                return True
            if depth >= search_radius or seen[0] >= max_rooms:
                return False
            back = OPPOSITE.get(came_from) if came_from else None
            for d in list(room["exits"]):
                if d not in MOVE_DIRS or d in ("enter", "out") or d == back:
                    continue
                out = self.send(d, wait=4.0)
                if self._blocked(out):
                    continue
                nxt = parse_room(out) or self.look_room()
                # 同名街道相邻时，房间名和出口可能完全一样，不能据此判断没有移动。
                if nxt is None:
                    self._go_back(d)
                    continue
                if key_of(nxt) in visited and key_of(nxt) != key:
                    self._go_back(d)
                    continue
                path.append(d)
                self.trail.append(d)
                if dfs(depth + 1, nxt, d):
                    return True
                path.pop()
                self._go_back(d)
                if self.trail and self.trail[-1] == d:
                    self.trail.pop()
            return False

        start = self.look_room()
        found = dfs(0, start, None)
        self.log("locate_scene found=%s path=%s rooms=%d" % (found, path, seen[0]))
        if not found:
            # 搜索失败时沿当前 path 退回出发点，避免停在外面。
            for d in reversed(path):
                self._go_back(d)
            path.clear()
            self.trail = []
            return None
        return list(path)

    def walk_path(self, path):
        for d in path:
            self.send(d, wait=4.0)

    def walk_back(self, path):
        for d in reversed(path):
            self._go_back(d)

    def run(self, rounds=1, priority=None, search_radius=8, cancel_unsolved=True,
            wait_minutes=0, poll_interval=18.0):
        try:
            return self._run(rounds=rounds, priority=priority, search_radius=search_radius,
                             cancel_unsolved=cancel_unsolved, wait_minutes=wait_minutes,
                             poll_interval=poll_interval)
        except CharacterDown as exc:
            self.trail = []
            return [{"result": "character_down", "error": str(exc)}]

    def _run(self, rounds=1, priority=None, search_radius=8, cancel_unsolved=True,
            wait_minutes=0, poll_interval=18.0):
        """完整一轮：看任务、按难度优先级接单、定位案发点、收集线索、
        仅在唯一锁定且证据充足时 testify、回京兆府侧厅领赏并汇报累计贡献。
        """
        priority = tuple(priority or DEFAULT_PRIORITY)
        reports = []
        for i in range(max(1, rounds)):
            report = {"round": i + 1, "task": None, "result": None}
            waited = 0.0
            limit = max(0.0, float(wait_minutes)) * 60.0
            interval = max(15.0, float(poll_interval))
            unavailable = []
            while True:
                if limit > 0:
                    tasks, list_out = self.list_tasks(retries=1, retry_wait=interval)
                else:
                    tasks, list_out = self.list_tasks()
                remaining = [t for t in tasks if t["id"] not in unavailable]
                task = choose_task(remaining, priority)
                ok = False
                stopped = False
                while task:
                    ok, reason = self.accept(task["id"])
                    if ok:
                        break
                    # 验证或其他玩家抢单会造成延迟。只在服务器明确拒绝该任务时改接下一单，
                    # 使用同一份列表，避免立刻重问郭隆触发冷却。
                    if "这个任务不是你能领取的" in (reason or ""):
                        unavailable.append(task["id"])
                        self.log("task %s unavailable; trying another task" % task["id"])
                        remaining = [t for t in remaining if t["id"] != task["id"]]
                        task = choose_task(remaining, priority)
                        continue
                    stopped = True
                    break
                if ok or stopped:
                    break
                if limit <= 0 or waited >= limit:
                    break
                pause = min(interval, limit - waited)
                self.log("waiting %.0fs for available baron task (%.0f/%.0fs)" % (pause, waited, limit))
                self.sleep(pause)
                waited += pause
            if not ok:
                if stopped:
                    report["result"] = "accept_failed"
                elif unavailable:
                    report["result"] = "accept_failed"
                else:
                    report["result"] = "list_cooldown" if "刚刚才问过" in (list_out or "") else "no_task"
                if unavailable:
                    report["unavailable_tasks"] = unavailable
                reports.append(report)
                if report["result"] in ("no_task", "list_cooldown"):
                    self.log("run: no available task for priority %s" % (priority,))
                break
            report["task"] = task
            if unavailable:
                report["unavailable_tasks"] = unavailable
            self.trail = []
            path, scene = self.locate_by_image()
            report["scene"] = scene
            if path is None:
                # 识别失败或路线未走通时，先回到侧厅再盲搜。
                self.return_to_hall()
                self.trail = []
                path = self.locate_scene(search_radius=search_radius)
            if path is None:
                report["result"] = "scene_not_found"
                self.return_to_hall()
                if cancel_unsolved and not self.dry_run:
                    self.cancel()
                reports.append(report)
                continue
            if not self.trail:
                self.trail = list(path)
            res = self.solve_here()
            if (scene == "顺街" and res.get("testified") != "success"
                    and (res.get("asked_count") or 0) == 0):
                alts = SCENE_ALTERNATES.get("顺街") or []
                if len(alts) > 1:
                    self.log("顺街 first spot had no pedestrians; trying the other 顺街")
                    self.return_to_hall()
                    self.trail = []
                    if self.follow_route(list(alts[1])):
                        res = self.solve_here()
                        report["scene"] = "顺街"
            report["solve"] = {
                "thief": res.get("thief"),
                "candidates": res.get("candidate_names"),
                "safe": res.get("safe_to_testify"),
                "missed": res.get("missed_rooms_suspected"),
                "diagnosis": res.get("diagnosis"),
                "testified": res.get("testified"),
            }
            self.return_to_hall()
            if res.get("testified") == "success":
                pts, _ = self.claim()
                report["result"] = "success"
                report["reward"] = pts
            else:
                report["result"] = res.get("testified") or "not_safe"
                if cancel_unsolved and not self.dry_run and res.get("testified") != "success":
                    self.cancel()
            report["contribution"] = self.contribution
            self.log("run round %d result=%s contribution=%s" % (i + 1, report["result"], self.contribution))
            reports.append(report)
        return reports

    def solve_here(self):
        """在案发点附近收集并求解；唯一锁定且证据充足且非 dry-run 时指认。"""
        collected = self.collect()
        res = self.solve_collected(collected)
        res["testified"] = None
        self.log("solve: candidates=%s asked=%s missed=%s diag=%s" % (
            res["candidate_names"], res["asked_count"], res["missed_rooms_suspected"], res["diagnosis"]))
        if res["safe_to_testify"] and not self.dry_run:
            status, _ = self.testify(res["thief"])
            res["testified"] = status
        return res


# --------------------------------------------------------------------------
# 离线复盘
# --------------------------------------------------------------------------

def decode_raw_log(data):
    """mud.py 把原始字节按 latin-1 解码后以 UTF-8 写入 session.raw.log，这里还原。"""
    text = data.decode("utf-8", "replace") if isinstance(data, (bytes, bytearray)) else data
    if "\x1b" in text and "身穿" not in text and "看起来" not in text:
        try:
            text = text.encode("latin-1", "ignore").decode("utf-8", "replace")
        except UnicodeError:
            pass
    return text


def _align_raw(session_text, raw_text):
    """返回 {命令块序号: 该命令回复的带 ANSI 文本}。"""
    plain_chars, pmap = [], []
    i, R = 0, raw_text
    while i < len(R):
        m = ANSI_RE.match(R, i)
        if m:
            i = m.end()
            continue
        ch = R[i]
        if ch == "\r":
            i += 1
            continue
        plain_chars.append(ch)
        pmap.append(i)
        i += 1
    plain = "".join(plain_chars)
    buf = {}
    pi, bi = 0, -1
    for ln in session_text.splitlines():
        if ln.startswith(">>> ["):
            bi += 1
            continue
        if bi < 0 or not ln.strip():
            continue
        k = plain.find(ln, pi)
        if k < 0 or k - pi > 20000:
            continue
        start = pmap[k]
        end = pmap[k + len(ln) - 1] + 1
        ls = R.rfind("\n", 0, start) + 1
        le = R.find("\n", end)
        if le < 0:
            le = len(R)
        buf.setdefault(bi, []).append(R[ls:le])
        pi = k + len(ln)
    return {k: "\n".join(v) for k, v in buf.items()}


def replay_log(session_text, raw_text=None):
    """把 session.log 文本按男爵任务切分，返回每个任务的 profiles/clues/指认结果。"""
    blocks, cur = [], None
    for line in session_text.splitlines():
        if line.startswith(">>> ["):
            cur = {"cmd": line.split("] ", 1)[1].strip(), "time": line[5:24], "lines": []}
            blocks.append(cur)
        elif cur is not None:
            cur["lines"].append(line)
    raw_blocks = _align_raw(session_text, raw_text) if raw_text else {}
    cases, case, room = [], None, None
    for bi, b in enumerate(blocks):
        text = "\n".join(b["lines"])
        r = parse_room(text)
        if r:
            room = r["name"]
        c = b["cmd"]
        m = re.match(r"record (\d+_\d+)$", c)
        if m and "案情" in text:
            case = {"id": m.group(1), "time": b["time"], "profiles": {}, "clues": [], "asked": set(),
                    "testify": [], "reward": None}
            cases.append(case)
            continue
        if case is None:
            continue
        if c.startswith("look ") and c != "look":
            target = c[5:].strip().lower()
            p = parse_npc_profile(text, ansi_text=raw_blocks.get(bi), npc_id=target)
            if p.get("is_pedestrian"):
                pid = p["id"] if target == "luren" and p.get("id") else target
                p["id"] = pid
                p["room"] = room
                case["profiles"][pid] = p
        elif "about 消息" in c:
            parts = c.split()
            target = parts[1].lower() if len(parts) > 1 else ""
            clue = parse_clue(text)
            if clue["status"] == "absent":
                continue
            if target not in case["profiles"]:
                for pid, p in case["profiles"].items():
                    if p.get("name") == clue.get("speaker"):
                        target = pid
                        break
                else:
                    # 问过但没 look：仍记录询问人数
                    pass
            case["asked"].add(target)
            if clue["status"] == "clue":
                case["clues"].append((target, clue["feature"], clue["value"]))
        elif c.startswith("testify"):
            outcome = "unknown"
            if "正准备潜逃的罪犯" in text:
                outcome = "success"
            elif "没有采集到足够的证据" in text:
                outcome = "insufficient"
            elif "错误地指证" in text:
                outcome = "wrong"
            case["testify"].append((c[8:].strip(), outcome))
        elif "领赏" in c and case["reward"] is None:
            case["reward"] = parse_reward(text)
    return cases


def main(argv=None):
    ap = argparse.ArgumentParser(description="长安男爵免战破案")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("list")
    sp = sub.add_parser("solve")
    sp.add_argument("--dry-run", action="store_true")
    sp.add_argument("--radius", type=int, default=3)
    rp = sub.add_parser("run")
    rp.add_argument("--rounds", type=int, default=1)
    rp.add_argument("--priority", default=",".join(DEFAULT_PRIORITY))
    rp.add_argument("--dry-run", action="store_true")
    rp.add_argument("--radius", type=int, default=3)
    rp.add_argument("--wait-minutes", type=float, default=0,
                    help="没有可接任务时，前台等待并定期查榜的最长分钟数")
    op = sub.add_parser("offline")
    op.add_argument("log")
    op.add_argument("--ansi", default=None)
    args = ap.parse_args(argv)
    if args.cmd == "offline":
        s = open(args.log, encoding="utf-8", errors="replace").read()
        raw = decode_raw_log(open(args.ansi, "rb").read()) if args.ansi else None
        for case in replay_log(s, raw):
            res = solve_thief(case["profiles"], case["clues"], asked=len(case["asked"]))
            print(json.dumps({"id": case["id"], "npcs": len(case["profiles"]), "asked": len(case["asked"]),
                              "testify": case["testify"], "reward": case["reward"],
                              "thief": res["thief"], "candidates": res["candidates"],
                              "missed": res["missed_rooms_suspected"], "safe": res["safe_to_testify"],
                              "diagnosis": res["diagnosis"]}, ensure_ascii=False))
        return 0
    if args.cmd in ("list", "solve", "run"):
        from base.bot import Bot
        bb = BaronBot(Bot(), dry_run=getattr(args, "dry_run", False), radius=getattr(args, "radius", 3))
        if args.cmd == "list":
            tasks, _ = bb.list_tasks()
            print(json.dumps(tasks, ensure_ascii=False, indent=1))
            return 0
        if args.cmd == "solve":
            res = bb.solve_here()
            print(json.dumps({k: res.get(k) for k in (
                "thief", "thief_name", "candidates", "candidate_names", "safe_to_testify",
                "missed_rooms_suspected", "diagnosis", "testified", "asked_count")}, ensure_ascii=False, indent=1))
            if res.get("testified") == "success":
                pts, _ = bb.claim()
                print(json.dumps({"reward": pts, "contribution": bb.contribution}, ensure_ascii=False))
            return 0
        priority = tuple(x.strip() for x in args.priority.split(",") if x.strip())
        reports = bb.run(rounds=args.rounds, priority=priority, wait_minutes=args.wait_minutes)
        print(json.dumps(reports, ensure_ascii=False, indent=1))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
