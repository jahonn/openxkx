#!/usr/bin/env python3
"""Automatic PKUXKX fullme captcha solver using Google AI Studio (Gemini Vision).

PKUXKX shows a fullme captcha as a link such as
http://fullme.pkuxkx.net/robot.php?filename=... . The page embeds a JPEG under
b2evo_captcha_tmp/. Reloading the same page redraws the random noise while the
Chinese characters stay the same, so several frames of one captcha can be
compared.

Only the Python standard library is used.

Configuration (environment first, then <OPENXKX_DIR or repo root>/.env):
  GEMINI_API_KEY          Google AI Studio API key (required for recognition)
  OPENXKX_GEMINI_MODEL    model name for the first attempt (default: gemini-3-flash-preview)
  GEMINI_RETRY_MODEL      optional model tried first on a retry after a rejected
                          answer (default: gemini-3.1-flash-lite with high thinking)

CLI:
  python3 common/fullme.py --test-images a.jpg [b.jpg ...]   recognize local images
  python3 common/fullme.py --solve                          run one fullme on the live daemon
  python3 common/fullme.py --fetch URL [--out DIR]          download captcha frames (debug)
"""
import base64
import inspect
import io
import shutil
import html as html_lib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

DEFAULT_MODEL = "gemini-3-flash-preview"
DEFAULT_GEMINI_MODEL = DEFAULT_MODEL
# First attempt: tried in order when the chosen model errors (404/429/5xx, timeout, ...)
# or returns an empty answer. The primary model itself is never repeated.
FALLBACK_MODELS = ("gemini-3.1-flash-lite", "gemini-3.5-flash-lite")
# Retry chain, used after the game rejected an answer ("previous_wrong" non-empty or retry=True).
# It cross-checks with a different model/mode first instead of repeating the primary model:
#   1. GEMINI_RETRY_MODEL, only if explicitly set
#   2. gemini-3.1-flash-lite with high thinking (4096 tokens, 30 s timeout)
#   3. gemini-3.5-flash-lite with the standard settings
#   4. gemini-3-flash-preview as last resort (it normally gave the rejected first answer)
# Duplicates are skipped. A candidate that errors, returns nothing, or repeats a
# rejected answer is skipped.
THINKING_MODEL = "gemini-3.1-flash-lite"
RETRY_LAST_MODEL = "gemini-3.5-flash-lite"
STRONG_MODEL = "gemini-3-flash-preview"
RETRY_MAX_OUTPUT_TOKENS = 4096
RETRY_TIMEOUT = 30
DEFAULT_MAX_OUTPUT_TOKENS = 2048
# gemini-3-flash-preview spends output tokens on thinking by default, so give it room.
THINKING_MODELS = ("gemini-3-flash-preview",)
HIGH_THINKING = {"thinkingLevel": "high"}
API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
UA = "Mozilla/5.0 (openxkx fullme solver)"

FULLME_URL_RE = re.compile(r"https?://fullme\.pkuxkx\.net/robot\.php\?[^\s<>\"'\u3000]+", re.I)
IMG_SRC_RE = re.compile(r"""<img[^>]*\bsrc\s*=\s*["']?([^"'\s>]+)""", re.I)
CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]+")

SUCCESS_TEXT = "精神一振"
WRONG_TEXTS = ("再来一次试试", "好像什么都没有发生")
COOLDOWN_RE = re.compile(r"刚刚用过这个命令不久|还要.*?才能再用")
PENDING_TEXT = "还没有完成"

PROMPT = (
    "You are solving a Chinese captcha (fullme) from the text game PKUXKX.\n"
    "The attached images are frames of ONE captcha: reloading the page redraws the random "
    "noise, lines, rotation and occlusion, but the characters stay the same. Compare frames.\n"
    "IMPORTANT: this captcha is not always plain OCR. The game, the captcha web page, or text "
    "drawn inside the image itself may give a rule or hint about WHICH characters to pick, "
    "find or in which ORDER to enter them (for example: only characters inside brackets, "
    "characters of a certain colour or direction, a specific position, reversed order).\n"
    "Steps:\n"
    "1. Read any rule/hint in the MUD output text, in the web page text, and any prompt text "
    "inside the image itself.\n"
    "2. If there is such a rule/hint, apply it to select/find/order the exact target Chinese "
    "characters. If there is no special hint, read the main Chinese captcha characters "
    "(usually 2, sometimes 2-4) across the frames.\n"
    "3. Output ONLY the final target Chinese characters to submit, with no punctuation, "
    "no brackets, no spaces, no pinyin and no explanation.\n"
    "注意：验证码可能附带规则或提示（游戏输出、网页文字或图片内文字），说明要选哪些字、找哪些字或按什么顺序输入。"
    "请先阅读并应用这些提示；没有特殊提示时，识别各帧中相同的主要汉字。只输出最终要提交的汉字。\n"
    "已知规则（验证码网页固定提示：'如果是方向性文字，每对中括号内文字为一组'）：\n"
    "- 方向性文字：汉字可能被旋转、倒置或竖排，并被画出来的方括号/中括号（如 [ ] 【 】）分组。"
    "此时只取每一对中括号里面的汉字，括号外的汉字是干扰字，不要提交；多组括号按正常阅读顺序（通常从左到右）依次拼接。\n"
    "- 括号可能因干扰线、旋转而不完整，要结合多帧对比判断哪些字在括号内。\n"
    "- 图中若出现圆圈、箭头、符号等标记，结合提示判断它们标记的是目标字还是干扰字。\n"
    "- 若图中没有括号、也没有其他选字规则，就按正常方向读出图中的主要汉字（通常 2 个）。"
)


class FullmeError(Exception):
    pass


# ---------------------------------------------------------------- config
def parse_env_text(text):
    """Parse KEY=VALUE lines (.env syntax: comments, optional 'export', quotes)."""
    out = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        elif " #" in v:
            v = v.split(" #", 1)[0].rstrip()
        if k:
            out[k] = v
    return out


def load_env(data_dir=None):
    """Return config dict: <data_dir>/.env values, overridden by os.environ."""
    data_dir = data_dir or os.environ.get("OPENXKX_DIR") or REPO_ROOT
    cfg = {}
    path = os.path.join(data_dir, ".env")
    try:
        with open(path, "r", encoding="utf-8") as f:
            cfg.update(parse_env_text(f.read()))
    except OSError:
        pass
    for k in ("GEMINI_API_KEY", "OPENXKX_GEMINI_MODEL", "GEMINI_RETRY_MODEL"):
        if os.environ.get(k):
            cfg[k] = os.environ[k]
    return cfg


def get_api_key(data_dir=None):
    return (load_env(data_dir).get("GEMINI_API_KEY") or "").strip() or None


def get_model(data_dir=None):
    return (load_env(data_dir).get("OPENXKX_GEMINI_MODEL") or "").strip() or DEFAULT_MODEL


def get_retry_model(data_dir=None):
    """Explicitly configured retry model, or '' when GEMINI_RETRY_MODEL is unset."""
    return (load_env(data_dir).get("GEMINI_RETRY_MODEL") or "").strip()


def tokens_for(model):
    return RETRY_MAX_OUTPUT_TOKENS if model in THINKING_MODELS else DEFAULT_MAX_OUTPUT_TOKENS


# ---------------------------------------------------------------- images
def extract_fullme_url(text):
    m = FULLME_URL_RE.search(text or "")
    return m.group(0).rstrip(".,;)") if m else None


def extract_image_url(html, page_url):
    """Find the captcha image in the robot.php HTML and resolve it against page_url."""
    srcs = IMG_SRC_RE.findall(html or "")
    pick = None
    for s in srcs:
        if "b2evo_captcha_tmp" in s:
            pick = s
            break
    if pick is None:
        for s in srcs:
            if re.search(r"\.(jpe?g|png|gif)(\?|$)", s, re.I):
                pick = s
                break
    if pick is None:
        m = re.search(r"""["'(]?((?:\./|/|https?://)[^"'()\s]*b2evo_captcha_tmp/[^"'()\s]+)""", html or "")
        pick = m.group(1) if m else None
    if not pick:
        return None
    pick = pick.replace("&amp;", "&")
    return urllib.parse.urljoin(page_url, pick)


def _http_get(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(), (r.headers.get("Content-Type") or "")


def _is_image(data):
    return data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n" or data[:6] in (b"GIF87a", b"GIF89a")


def fetch_captcha_frames(page_url, frames=3, interval=0.4, getter=None, sleep=time.sleep):
    """Fetch up to frames images of the same captcha by reloading robot.php.

    Returns a list of distinct image byte strings (duplicates removed).
    """
    return fetch_captcha(page_url, frames=frames, interval=interval, getter=getter, sleep=sleep)[0]


def html_to_text(html):
    """Visible text of the robot.php page: drop scripts/styles/tags, unescape entities."""
    if not html:
        return ""
    t = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1\s*>", " ", html)
    t = re.sub(r"(?s)<!--.*?-->", " ", t)
    t = re.sub(r"(?i)<\s*(br|/p|/div|/h[1-6]|/li|/tr|/html)\b[^>]*>", "\n", t)
    t = re.sub(r"<[^>]*>", " ", t)
    t = html_lib.unescape(t)
    lines = [re.sub(r"[ \t\u3000]+", " ", l).strip() for l in t.splitlines()]
    return "\n".join(l for l in lines if l)


def mud_hint_text(mud_output):
    """Relevant MUD text around the fullme link: server lines only, no chat/echo."""
    return _server_lines(mud_output or "").strip()


def fetch_captcha(page_url, frames=3, interval=0.4, getter=None, sleep=time.sleep):
    """Fetch captcha frames plus the visible text of the robot.php page.

    Returns (images, page_text). images is a list of distinct image bytes.
    """
    getter = getter or _http_get
    out, seen, texts = [], set(), []
    last_err = None
    for i in range(max(1, frames)):
        if i:
            sleep(interval)
        try:
            body, ctype = getter(page_url)
            if _is_image(body):
                img = body
            else:
                html = body.decode("utf-8", "replace")
                txt = html_to_text(html)
                if txt and txt not in texts:
                    texts.append(txt)
                img_url = extract_image_url(html, page_url)
                if not img_url:
                    last_err = "captcha image not found in page (expired?)"
                    continue
                sep = "&" if "?" in img_url else "?"
                img, _ = getter(img_url + sep + "_=" + str(int(time.time() * 1000)))
                if not _is_image(img):
                    last_err = "captcha image URL did not return an image"
                    continue
        except (urllib.error.URLError, OSError, ValueError) as e:
            last_err = "fetch failed: " + type(e).__name__
            continue
        if img in seen:
            continue
        seen.add(img)
        out.append(img)
    if not out and last_err:
        raise FullmeError(last_err)
    # Merge page texts from reloads (hints may differ slightly between reloads).
    merged = []
    for t in texts:
        for line in t.splitlines():
            if line not in merged:
                merged.append(line)
    return out, "\n".join(merged)


# ---------------------------------------------------------------- colour rules
# Some fullme prompts add a colour rule, e.g. "本次fullme请输入只含晚霞颜色的字。"
# PKUXKX colour-rule captchas use three main ink colours (red, blue, black) with
# literary / descriptive aliases (e.g. 晚霞/夕阳/激情/暖色/橙 -> red;
# 大海/天空/晴天/湖水/兰/青 -> blue; 深墨/炭黑/夜幕/暗夜/夜晚/最暗/最常见字体颜色/与白色相对 -> black).
COLOR_WORDS = (
    # Red (红色)
    ("晚霞", "red"), ("朝霞", "red"), ("夕阳", "red"),
    ("大红", "red"), ("朱红", "red"), ("鲜红", "red"), ("绯红", "red"), ("赤红", "red"),
    ("鲜血", "red"), ("血色", "red"), ("血", "red"),
    ("激情", "red"), ("暖色", "red"), ("橙色", "red"), ("橙", "red"),
    ("火焰", "red"), ("赤", "red"), ("红", "red"),
    # Blue (蓝色)
    ("清澈湖水", "blue"), ("湖水", "blue"),
    ("大海", "blue"), ("深海", "blue"), ("海水", "blue"), ("海洋", "blue"),
    ("海蓝", "blue"), ("天蓝", "blue"), ("碧蓝", "blue"), ("湛蓝", "blue"), ("蔚蓝", "blue"),
    ("天空", "blue"), ("晴天", "blue"),
    ("冷色", "blue"), ("蓝", "blue"), ("兰色", "blue"), ("兰", "blue"), ("青", "blue"),
    # Black (黑色)
    ("最常见字体颜色", "black"), ("最常见字体", "black"), ("最常见颜色", "black"),
    ("与白色相对", "black"), ("白色相对", "black"),
    ("最暗", "black"), ("阴暗", "black"), ("夜幕", "black"), ("暗夜", "black"), ("黑夜", "black"), ("午夜", "black"), ("夜晚", "black"),
    ("深墨", "black"), ("纯黑", "black"), ("炭黑", "black"), ("乌黑", "black"), ("墨黑", "black"), ("漆黑", "black"),
    ("墨", "black"), ("黑", "black"),
    # Green (绿色)
    ("草绿", "green"), ("绿", "green"),
)
_EN_COLOR_RE = re.compile(r"(?<![a-z])(red|blue|black|green|cyan|orange|crimson)(?![a-z])")
_EN_COLOR_MAP = {
    "red": "red", "blue": "blue", "black": "black", "green": "green",
    "cyan": "blue", "orange": "red", "crimson": "red",
}
COLOR_CN = {"red": "红色", "blue": "蓝色", "black": "黑色/深墨色", "green": "绿色"}
COLOR_EN = {"red": "RED", "blue": "BLUE", "black": "BLACK / dark ink", "green": "GREEN"}
_RULE_RE = re.compile(r"请输入([^。\n]{1,25}?)的字")
_EXCLUDE_WORDS = (
    "不保留", "不包含", "不包括", "不取", "不留", "不算", "不含", "不要", "不是", "不像", "并非", "不为",
    "不选", "不带", "无关", "以外", "之外",
    "忽略", "除去", "去除", "去掉", "除掉", "剔除", "排除", "除了", "避开", "避免", "略过", "跳过",
    "没有", "非",
)
# Negated removal keeps the colour: "没去除蓝色" / "没去掉炭黑色" / "没除掉深墨色" = include.
_NEG_REMOVE_RE = re.compile(
    r"(?:没有|没|未|不曾|不)(?:被)?(?:去除|除去|去掉|除掉|剔除|删除|删去|移除|清除|排除|忽略|略过|跳过|避开|避免)"
)
_INCLUDE_WORDS = (
    "只含", "仅有", "只有", "只包括", "只包含", "只留下", "只留", "只选", "只要",
    "仅含", "仅包括", "仅包含", "仅留下", "仅留",
    "保留", "留下来", "留下", "包含有", "包括有", "包含", "包括", "含有",
    "找出", "挑出", "选出", "选择", "选取", "挑选", "取出",
    "算上", "计入", "加上", "带有", "属于", "采用",
    "是", "为", "取", "留", "要", "含", "选", "有",
)


def parse_color_rule(mud_hint=None, page_hint=None):
    """Return (mode, color) for a colour-selection hint, or None.

    mode is "include" (answer uses only characters of that colour) or
    "exclude" (answer uses every character except those of that colour).
    The MUD output is consulted first; the page text is a fallback.
    """
    for text in (mud_hint or "", page_hint or ""):
        for m in _RULE_RE.finditer(text):
            phrase = m.group(1)
            color = None
            for word, c in COLOR_WORDS:
                if word in phrase:
                    color = c
                    break
            if not color:
                en = _EN_COLOR_RE.search(phrase.lower())
                if en:
                    color = _EN_COLOR_MAP[en.group(1)]
            if not color:
                continue
            if _NEG_REMOVE_RE.search(phrase):
                return "include", color
            if any(w in phrase for w in _EXCLUDE_WORDS):
                return "exclude", color
            if any(w in phrase for w in _INCLUDE_WORDS):
                return "include", color
    return None


def _ink_class(r, g, b):
    # Pale tinted backgrounds (e.g. pink 240,205,201) differ by about 35-40,
    # while coloured ink differs by 150+, so require a clear margin.
    if r - max(g, b) >= 60 and r >= 80:
        return "red"
    if b - max(r, g) >= 60:
        return "blue"
    if g - max(r, b) >= 60:
        return "green"
    if max(r, g, b) - min(r, g, b) < 45 and max(r, g, b) < 140:
        return "black"
    return None


def color_views(images, rule, scale=3, max_frames=3):
    """Build colour-filtered views for a colour rule.

    Returns a list of (label, png_bytes). For each of up to max_frames frames:
      - include rule: one view keeping only the ink of the requested colour;
      - exclude rule: one view with the excluded colour removed (other ink kept).
    Plus one view per frame with the requested colour in its own colour and all
    other ink drawn light grey, so positions stay readable.
    Returns [] if Pillow is unavailable or images cannot be decoded.
    """
    try:
        from PIL import Image
    except Exception:
        return []
    mode, color = rule
    views = []
    for idx, data in enumerate(images[:max_frames], 1):
        try:
            im = Image.open(io.BytesIO(data)).convert("RGB")
        except Exception:
            continue
        W, H = im.size
        px = im.load()
        sel = Image.new("L", (W, H), 255)
        hi = Image.new("RGB", (W, H), "white")
        qs, qh = sel.load(), hi.load()
        for y in range(H):
            for x in range(W):
                k = _ink_class(*px[x, y])
                if k is None:
                    continue
                if k == color:
                    qh[x, y] = px[x, y]
                    if mode == "include":
                        qs[x, y] = 0
                else:
                    qh[x, y] = (205, 205, 205)
                    if mode == "exclude":
                        qs[x, y] = 0
        sel = sel.resize((W * scale, H * scale), Image.LANCZOS)
        hi = hi.resize((W * scale, H * scale), Image.LANCZOS)
        b1, b2 = io.BytesIO(), io.BytesIO()
        sel.save(b1, "PNG")
        hi.save(b2, "PNG")
        if mode == "include":
            views.append(("Frame %d, ONLY the %s ink kept (black on white, enlarged %dx)"
                          % (idx, COLOR_EN[color].split(" /")[0], scale), b1.getvalue()))
        else:
            views.append(("Frame %d, the %s ink REMOVED, all other ink kept (black on white, enlarged %dx)"
                          % (idx, COLOR_EN[color].split(" /")[0], scale), b1.getvalue()))
        views.append(("Frame %d, %s ink in its own colour, all other ink light grey (enlarged %dx)"
                      % (idx, COLOR_EN[color].split(" /")[0], scale), b2.getvalue()))
    return views


def color_rule_text(rule):
    mode, color = rule
    cn = COLOR_CN[color]
    if mode == "include":
        rule_cn = "只输入%s的字：答案只能包含%s墨水写的汉字，其他颜色的汉字都是干扰字。" % (cn, cn)
        rule_en = ("The answer contains ONLY the Chinese characters drawn in %s ink, in left-to-right order. "
                   "Characters in any other ink colour are distractors and must NOT be included." % COLOR_EN[color])
    else:
        rule_cn = "输入不包括%s的字：答案包含除%s以外所有颜色的汉字，%s的汉字不要。" % (cn, cn, cn)
        rule_en = ("The answer contains ALL Chinese characters EXCEPT those drawn in %s ink, in left-to-right order. "
                   "%s characters must NOT be included." % (COLOR_EN[color], COLOR_EN[color]))
    expected_hint = (
        "Typical layout: characters are grouped in 2-character pairs by colour (usually 2 red + 2 blue + 2 black = 6 total), "
        "so an INCLUDE rule usually yields 2 characters (verify from the images)."
        if mode == "include" else
        "Typical layout: characters are grouped in 2-character pairs by colour (usually 2 red + 2 blue + 2 black = 6 total), "
        "so an EXCLUDE rule usually yields 4 characters (verify from the images)."
    )
    return ("\n\n=== COLOUR RULE FOR THIS CAPTCHA / 本次颜色规则 ===\n"
            + rule_cn + "\n" + rule_en + "\n"
            + expected_hint + "\n"
            "After the original frames, extra colour-filtered views of the same frames are attached "
            "(each preceded by a label). Use them to decide which characters have which ink colour, "
            "and use the original frames to read the shapes.\n"
            "Important reading tips:\n"
            "- Repeated characters are common and valid (e.g. 一一, 软软, 炯炯). Do not assume adjacent characters must differ.\n"
            "- Each 2-character colour group is usually a real Chinese word, phrase or proper noun — verify look-alike radicals carefully across all frames.\n"
            "- Thin horizontal/vertical grid lines are always drawn in black: ignore grid lines (do not merge a grid line with '一' to read '二').\n"
            "- Random doodles, symbols (e.g. §, @, ®, envelopes, stars, circles) and stray Latin letters (e.g. R, P, Q, Z, Ö) CHANGE completely "
            "in every frame, whereas the real Chinese characters stay in the SAME horizontal slots across all frames (even when their font changes). "
            "Compare all frames to separate persistent Chinese characters from transient noise, and use the light-grey highlight views to see which slots belong to other colours.\n"
            "- If a small pinyin label (e.g. yī, ruǎn, lóu) appears directly above a character in the same ink colour, do NOT output the pinyin, "
            "but use it as a pronunciation clue to confirm that character.\n"
            "- Include EVERY target character, even one partly rotated, overlapped, or cut off at an edge. Do not drop a target character and do not add distractors.\n"
            "颜色过滤图已附在原图之后。通常每种颜色为一组（多为 2 个字，保留规则多为 2 字、排除规则多为 4 字，以图为准），"
            "允许叠字（如 一一、软软）。黑色网格线和每帧变化的随机字母/符号涂鸦都是干扰；真正的汉字在所有帧中位置和字形含义固定，"
            "请跨帧对比并结合浅灰高亮图区分字位。字正上方的同色拼音不要输出，但可用来辅助确认该汉字。")


# ---------------------------------------------------------------- gemini
# 2026-12-25 10:52: 「不要包括红色的字」认出「第三十六英雄好汉」（8 字），
# 但旧上限 6 把它当成 unusable，两次没有提交，第三次只交了「第」。
# 历史成功答案最长 6 字，但服务端按完整验证码比对，没有 6 字上限。
MAX_ANSWER_LEN = 12


def sanitize_answer(text):
    """Keep only Chinese characters from the model reply."""
    if not text:
        return ""
    groups = CJK_RE.findall(text)
    if not groups:
        return ""
    # Prefer a line that is purely the answer; otherwise join all CJK runs.
    for line in text.splitlines():
        stripped = re.sub(r"[\s\W_]+", "", line)
        if stripped and CJK_RE.fullmatch(stripped) and 1 <= len(stripped) <= MAX_ANSWER_LEN:
            return stripped
    return "".join(groups)


def _mime(img):
    if img[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if img[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return "image/jpeg"


def build_request_body(images, mud_hint=None, page_hint=None, previous_wrong=None,
                       max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS, thinking=None):
    text = PROMPT
    text += "\n\n--- MUD output of the fullme command (may contain a rule/hint) ---\n"
    text += (mud_hint or "").strip() or "(none)"
    text += "\n\n--- Captcha web page (robot.php) visible text (may contain a rule/hint) ---\n"
    text += (page_hint or "").strip() or "(none)"
    wrong = [w for w in (previous_wrong or []) if w]
    if wrong:
        text += ("\n\n--- Previous answers that the game REJECTED as wrong ---\n"
                 + "、".join(wrong)
                 + "\nThese answers were submitted before and rejected. Look at the images and hints again "
                 "very carefully (including brackets, rotation, hint rules and look-alike characters) and "
                 "output a DIFFERENT answer; do NOT repeat any rejected answer.\n"
                 "以上答案之前提交过，被游戏判定为错误。请重新仔细观察图片和提示（包括括号、旋转、提示规则和形近字），"
                 "给出不同的答案，不要重复已拒绝的答案。")
    rule = parse_color_rule(mud_hint, page_hint)
    views = color_views(images, rule) if rule else []
    if rule:
        text += color_rule_text(rule)
        if not views:
            text += "\n(Colour-filtered views are unavailable; judge ink colours from the original frames.)\n"
    parts = [{"text": text}]
    for img in images:
        parts.append({"inline_data": {"mime_type": _mime(img),
                                      "data": base64.b64encode(img).decode("ascii")}})
    for label, png in views:
        parts.append({"text": label})
        parts.append({"inline_data": {"mime_type": "image/png",
                                      "data": base64.b64encode(png).decode("ascii")}})
    body = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"temperature": 0, "maxOutputTokens": max_output_tokens},
    }
    if thinking:
        body["generationConfig"]["thinkingConfig"] = dict(thinking)
    return body


def parse_gemini_response(data):
    """Extract text from a generateContent JSON response (dict or bytes/str)."""
    if isinstance(data, (bytes, bytearray)):
        data = data.decode("utf-8", "replace")
    if isinstance(data, str):
        data = json.loads(data)
    cands = data.get("candidates") or []
    if not cands:
        fb = data.get("promptFeedback") or {}
        raise FullmeError("gemini returned no candidates" + (" (" + fb["blockReason"] + ")" if fb.get("blockReason") else ""))
    parts = ((cands[0].get("content") or {}).get("parts")) or []
    return "".join(p.get("text", "") for p in parts if not p.get("thought"))


def recognize(images, api_key=None, model=None, timeout=40, opener=None, mud_hint=None, page_hint=None,
              fallbacks=None, previous_wrong=None, retry=False, log=None, prefer_strong=False):
    """Ask Gemini to read the captcha. Returns sanitized Chinese characters ('' if none).

    previous_wrong: answers already rejected by the game; the model is told to
    look again and not repeat them. When previous_wrong is non-empty or
    retry=True, the retry chain is used (see recognize_retry).

    The API key is sent only in the x-goog-api-key header and never included in
    errors or logs. First attempt: if the model errors (unavailable, rate
    limited, overloaded, timeout, ...) or returns an empty answer,
    FALLBACK_MODELS are tried in order.
    """
    api_key = api_key or get_api_key()
    if not api_key:
        raise FullmeError("GEMINI_API_KEY not set")
    if not images:
        raise FullmeError("no captcha images")
    if retry or any(previous_wrong or []):
        return recognize_retry(images, api_key=api_key, model=model, opener=opener, mud_hint=mud_hint,
                               page_hint=page_hint, previous_wrong=previous_wrong, log=log,
                               prefer_strong=prefer_strong)
    model = model or get_model()
    chain = [model]
    for m in (FALLBACK_MODELS if fallbacks is None else fallbacks):
        if m not in chain:
            chain.append(m)
    last, got_answer = None, False
    for m in chain:
        try:
            ans = _recognize_once(images, api_key, m, timeout, opener, mud_hint, page_hint, previous_wrong,
                                  tokens_for(m))
        except FullmeError as e:
            last = e
            if log:
                log("primary (%s) failed: %s" % (m, e))
            continue
        if ans:
            if log and m != model:
                log("primary fallback (%s) answer %s" % (m, ans))
            return ans
        got_answer = True
        if log:
            log("primary (%s) returned an empty answer; trying next model" % m)
    if got_answer:
        return ""
    raise last


def _recognize_once(images, api_key, model, timeout, opener, mud_hint, page_hint, previous_wrong=None,
                    max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS, thinking=None):
    url = API_URL.format(model=urllib.parse.quote(model, safe="-._"))
    body = json.dumps(build_request_body(images, mud_hint, page_hint, previous_wrong,
                                         max_output_tokens, thinking)).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json",
        "x-goog-api-key": api_key,
    })
    opener = opener or urllib.request.urlopen
    try:
        with opener(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        msg = ""
        try:
            err = json.loads(e.read().decode("utf-8", "replace"))
            msg = (err.get("error") or {}).get("status") or (err.get("error") or {}).get("message", "")
        except Exception:
            pass
        raise FullmeError(("gemini HTTP %s %s" % (e.code, msg)).strip().replace(api_key, "***"))
    except (urllib.error.URLError, OSError) as e:
        reason = getattr(e, "reason", None)
        name = type(reason).__name__ if isinstance(reason, BaseException) else type(e).__name__
        raise FullmeError("gemini request failed: " + name)
    return sanitize_answer(parse_gemini_response(raw))


def retry_candidates(model=None, retry_model=None, prefer_strong=False):
    """Ordered retry chain as (label, model, max_output_tokens, timeout, thinking) tuples."""
    explicit = retry_model if retry_model is not None else get_retry_model()
    wanted = []
    if explicit:
        wanted.append(("retry-custom", explicit, RETRY_MAX_OUTPUT_TOKENS, RETRY_TIMEOUT,
                       HIGH_THINKING if explicit == THINKING_MODEL else None))
    thinking_c = ("retry-thinking", THINKING_MODEL, RETRY_MAX_OUTPUT_TOKENS, RETRY_TIMEOUT, HIGH_THINKING)
    lite_c = ("retry-lite", RETRY_LAST_MODEL, DEFAULT_MAX_OUTPUT_TOKENS, RETRY_TIMEOUT, None)
    strong_c = ("retry-strong", STRONG_MODEL, RETRY_MAX_OUTPUT_TOKENS, RETRY_TIMEOUT, None)
    if prefer_strong:
        wanted += [strong_c, thinking_c, lite_c]
    else:
        wanted += [thinking_c, lite_c, strong_c]
    out, seen = [], set()
    for c in wanted:
        key = (c[1], bool(c[4]))
        if key in seen:
            continue
        seen.add(key)
        out.append(c)
    return out


def recognize_retry(images, api_key=None, model=None, opener=None, mud_hint=None, page_hint=None,
                    previous_wrong=None, retry_model=None, log=None, prefer_strong=False):
    """Recognition for a retry after the game rejected an answer.

    Tries the retry chain in order and returns the first answer that is
    non-empty and not in previous_wrong. Candidates that error (429 quota,
    503, timeout, ...), return nothing, or repeat a rejected answer are
    skipped. If every candidate fails, the last rejected/empty answer is
    returned (the caller will not submit it); if all candidates errored, the
    last FullmeError is raised.
    """
    api_key = api_key or get_api_key()
    if not api_key:
        raise FullmeError("GEMINI_API_KEY not set")
    if not images:
        raise FullmeError("no captcha images")
    rejected = set(w for w in (previous_wrong or []) if w)
    last_answer, last_err, got_answer = None, None, False
    for label, m, tokens, timeout, thinking in retry_candidates(model, retry_model, prefer_strong=prefer_strong):
        try:
            ans = _recognize_once(images, api_key, m, timeout, opener, mud_hint, page_hint,
                                  previous_wrong, tokens, thinking)
        except FullmeError as e:
            last_err = e
            if log:
                log("%s (%s) failed: %s" % (label, m, e))
            continue
        got_answer = True
        last_answer = ans
        if ans and ans not in rejected:
            if log:
                log("%s (%s) answer %s" % (label, m, ans))
            return ans
        if log:
            log("%s (%s) unusable answer %r; trying next model" % (label, m, ans))
    if got_answer:
        return last_answer or ""
    raise last_err


# ---------------------------------------------------------------- debug snapshots
DEBUG_KEEP = 5


def debug_root(data_dir=None):
    data_dir = data_dir or os.environ.get("OPENXKX_DIR") or REPO_ROOT
    return os.path.join(data_dir, "captcha_debug")


def save_debug_captcha(images, mud_hint=None, page_hint=None, answers=None, reason="failed",
                       root=None, keep=DEBUG_KEEP):
    """Save captcha frames + hints of a failed fullme for later review.

    Stored under <data_dir>/captcha_debug/<timestamp>_<reason>/ (gitignored).
    File names never contain the captcha URL or its token. Only the newest
    `keep` groups are kept. Returns the group directory, or None on error.
    """
    try:
        root = root or debug_root()
        os.makedirs(root, exist_ok=True)
        safe_reason = re.sub(r"[^A-Za-z0-9_-]", "", reason or "failed") or "failed"
        stamp = time.strftime("%Y%m%d-%H%M%S")
        group = os.path.join(root, "%s_%s" % (stamp, safe_reason))
        n = 1
        while os.path.exists(group):
            n += 1
            group = os.path.join(root, "%s_%s_%d" % (stamp, safe_reason, n))
        os.makedirs(group)
        seen = []
        k = 0
        for img in images or []:
            if img in seen:
                continue
            seen.append(img)
            k += 1
            ext = ".png" if _mime(img) == "image/png" else (".gif" if _mime(img) == "image/gif" else ".jpg")
            with open(os.path.join(group, "frame_%d%s" % (k, ext)), "wb") as f:
                f.write(img)
        lines = ["reason: " + safe_reason,
                 "saved_at: " + time.strftime("%Y-%m-%d %H:%M:%S"),
                 "rejected_answers: " + ("、".join(a for a in (answers or []) if a) or "(none)"),
                 "",
                 "--- MUD output ---",
                 (mud_hint or "").strip() or "(none)",
                 "",
                 "--- captcha page text ---",
                 (page_hint or "").strip() or "(none)",
                 ""]
        text = "\n".join(lines)
        # never persist the captcha URL / token
        text = FULLME_URL_RE.sub("[captcha link removed]", text)
        with open(os.path.join(group, "hints.txt"), "w", encoding="utf-8") as f:
            f.write(text)
        groups = sorted(d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d)))
        for old in groups[:-keep] if keep > 0 else groups:
            shutil.rmtree(os.path.join(root, old), ignore_errors=True)
        return group
    except Exception:
        return None


# ---------------------------------------------------------------- game flow
def _note(bot, msg):
    try:
        bot.note("fullme: " + msg)
    except Exception:
        pass


def _send(bot, cmd, wait=5.0):
    fn = getattr(bot, "cmd", None) or bot.send
    try:
        return fn(cmd, wait=wait) or ""
    except TypeError:
        return fn(cmd) or ""


def _server_lines(text):
    # Ignore command echoes and other players' chat lines when classifying replies.
    keep = []
    for l in (text or "").splitlines():
        s = l.strip()
        if s.startswith(">>>") or s.startswith("【") or re.match(r"^[^:：]{1,30}\([^)]+\):", s):
            continue
        keep.append(l)
    return "\n".join(keep)


def classify_reply(text):
    t = _server_lines(text)
    if SUCCESS_TEXT in t:
        return "success"
    if COOLDOWN_RE.search(t):
        return "cooldown"
    if extract_fullme_url(t):
        return "url"
    if PENDING_TEXT in t and "fullme" in t:
        return "pending"
    if any(w in t for w in WRONG_TEXTS):
        return "wrong"
    if "没有请求" in t:
        return "none"
    return "other"


def _call_recognizer(recognizer, images, api_key, mud_hint, page_hint, previous_wrong, log=None,
                     prefer_strong=False):
    """Call recognizer, passing previous_wrong (and log/prefer_strong) only when supported."""
    kw = dict(api_key=api_key, mud_hint=mud_hint, page_hint=page_hint)
    params = None
    try:
        params = inspect.signature(recognizer).parameters
    except (TypeError, ValueError):
        pass
    has_var_kw = bool(params and any(p.kind == p.VAR_KEYWORD for p in params.values()))
    if log and params and ("log" in params or has_var_kw):
        kw["log"] = log
    if prefer_strong and params and ("prefer_strong" in params or has_var_kw):
        kw["prefer_strong"] = True
    if previous_wrong:
        supports = True
        try:
            sig = inspect.signature(recognizer)
            supports = ("previous_wrong" in sig.parameters or
                        any(p.kind == p.VAR_KEYWORD for p in sig.parameters.values()))
        except (TypeError, ValueError):
            supports = True
        if supports:
            kw["previous_wrong"] = list(previous_wrong)
    try:
        return recognizer(images, **kw)
    except TypeError:
        try:
            return recognizer(images, api_key=api_key)
        except TypeError:
            return recognizer(images)


def solve_fullme(bot, frames=3, max_submit=3, fetcher=None, recognizer=None, api_key=None, debug_dir=None):
    """Run one fullme and answer it with Gemini.

    Returns True on success ("你突然感到精神一振"). Never raises for expected
    failures (missing key, API error, cooldown); details go to bot.log.
    Result details are stored in solve_fullme.last_status.
    """
    solve_fullme.last_status = "unknown"
    fetcher = fetcher or fetch_captcha
    recognizer = recognizer or recognize
    api_key = api_key or get_api_key()
    if not api_key:
        _note(bot, "GEMINI_API_KEY not set; cannot auto-solve")
        solve_fullme.last_status = "nokey"
        return False

    def finish(status, ok=False):
        solve_fullme.last_status = status
        return ok

    try:
        out = _send(bot, "fullme", wait=5.0)
        state = classify_reply(out)
        if state == "success":
            _note(bot, "already succeeded")
            return finish("success", True)
        if state == "cooldown":
            _note(bot, "cooldown: " + " ".join(_server_lines(out).split())[:80])
            return finish("cooldown")
        if state == "pending":
            _note(bot, "previous fullme unfinished and no link shown; abandoning with fullme 1")
            for _ in range(3):
                a = _send(bot, "fullme 1", wait=4.0)
                if classify_reply(a) == "success":
                    return finish("success", True)
                if "太遗憾" in a or "没有请求" in a:
                    break
            out = _send(bot, "fullme", wait=5.0)
            state = classify_reply(out)
            if state == "cooldown":
                _note(bot, "cooldown after abandoning previous fullme")
                return finish("cooldown")
            if state == "success":
                return finish("success", True)
        mud_hint = mud_hint_text(out)
        url = extract_fullme_url(_server_lines(out))
        if not url:
            _note(bot, "no captcha link in reply (state=%s): " % state + " ".join(_server_lines(out).split())[:100])
            return finish("nourl")

        previous_wrong = []
        all_images = []
        last_page_hint = ""

        def save_debug(reason):
            if all_images or previous_wrong:
                g = save_debug_captcha(all_images, mud_hint, last_page_hint, previous_wrong, reason,
                                       root=debug_dir)
                if g:
                    _note(bot, "saved failed captcha for review: captcha_debug/" + os.path.basename(g))

        all_images = []  # frames downloaded on earlier attempts of this captcha

        def use_cached(why):
            """Re-download failed on a retry: reuse frames from earlier attempts instead of giving up."""
            _note(bot, "%s; reusing %d frame(s) downloaded on earlier attempts" % (why, len(all_images)))
            return list(all_images), last_page_hint

        for attempt in range(1, max_submit + 1):
            try:
                got = fetcher(url, frames=frames)
            except Exception as e:
                if all_images:
                    got = use_cached("captcha re-download failed: %s" % e)
                else:
                    _note(bot, "captcha download failed: %s" % e)
                    save_debug("fetch_error")
                    return finish("fetch_error")
            if isinstance(got, tuple):
                images, page_hint = got[0], (got[1] if len(got) > 1 else "")
            else:
                images, page_hint = got, ""
            if not images and all_images:
                images, page_hint = use_cached("captcha re-download returned no images")
            if not images:
                _note(bot, "captcha download returned no images")
                save_debug("fetch_error")
                return finish("fetch_error")
            for im in images:
                if im not in all_images:
                    all_images.append(im)
            last_page_hint = page_hint or last_page_hint
            try:
                answer = _call_recognizer(recognizer, images, api_key, mud_hint, page_hint, previous_wrong,
                                          log=lambda m: _note(bot, m), prefer_strong=(attempt >= 3))
            except Exception as e:
                _note(bot, "gemini recognition failed: %s" % e)
                save_debug("api_error")
                return finish("api_error")
            answer = sanitize_answer(answer)
            if answer in previous_wrong:
                _note(bot, "attempt %d: model repeated rejected answer %s; not submitting" % (attempt, answer))
                continue
            if not (1 <= len(answer) <= MAX_ANSWER_LEN):
                _note(bot, "attempt %d: unusable recognition %r" % (attempt, answer))
                continue
            rep = _send(bot, "fullme " + answer, wait=5.0)
            st = classify_reply(rep)
            if st == "success":
                _note(bot, "success with answer %s (attempt %d)" % (answer, attempt))
                return finish("success", True)
            if st == "cooldown":
                _note(bot, "cooldown while submitting")
                return finish("cooldown")
            _note(bot, "attempt %d: answer %s not accepted (state=%s)" % (attempt, answer, st))
            previous_wrong.append(answer)
        _note(bot, "giving up after retries; captcha left unanswered")
        save_debug("wrong")
        return finish("failed")
    except Exception as e:  # never crash the calling bot
        _note(bot, "unexpected error: %s: %s" % (type(e).__name__, e))
        return finish("error")


solve_fullme.last_status = None


# ---------------------------------------------------------------- CLI
def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--test-images" in argv:
        files = [f for f in argv[argv.index("--test-images") + 1:] if not f.startswith("--")]
        if not files:
            print("usage: fullme.py --test-images img1.jpg [img2.jpg ...]")
            return 2
        if not get_api_key():
            print("GEMINI_API_KEY not set (environment or .env)")
            return 3
        images = [open(f, "rb").read() for f in files]
        model = get_model()
        t0 = time.time()
        try:
            ans = recognize(images, model=model)
        except FullmeError as e:
            print("model=%s error: %s" % (model, e))
            return 1
        print("model=%s images=%d answer=%s (%.1fs)" % (model, len(images), ans, time.time() - t0))
        return 0
    if "--fetch" in argv:
        url = argv[argv.index("--fetch") + 1]
        outdir = argv[argv.index("--out") + 1] if "--out" in argv else "."
        frames = fetch_captcha_frames(url)
        for i, img in enumerate(frames, 1):
            p = os.path.join(outdir, "fullme_frame_%d.jpg" % i)
            with open(p, "wb") as f:
                f.write(img)
            print(p, len(img))
        return 0
    if "--solve" in argv:
        from base.bot import Bot
        bot = Bot()
        ok = solve_fullme(bot)
        print(json.dumps({"ok": ok, "status": solve_fullme.last_status}, ensure_ascii=False))
        return 0 if ok else 1
    print(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
