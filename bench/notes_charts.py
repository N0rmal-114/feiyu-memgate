"""Charts of the design notes (linked recall, recall limit, unrelated memories, reply quality, budget). Standard
library only; writes static SVG.

    python bench/notes_charts.py [--out DIR]

Reads bench/results/notes.json and nothing else for numbers, and writes
docs/assets/charts/note-<name>.<lang>.<theme>.svg for every chart (linked, limit, noise, replies, budget),
language (zh, en) and theme (light, dark). The PNGs the documents embed are rendered from these files by
bench/render_charts.sh.

The building blocks and the visual conventions are those of bench/charts.py (it is loaded as a module, as
bench/external/charts.py does): the same palette, fonts, margins, legend and footer lines; this project's
configurations in the palette's accent blue, and where two of them must be told apart (hybrid and embedding) the
palette's `arm` slots 0 and 1 in a fixed order; text never wears a series colour. No figure is typed here: every
number drawn comes from notes.json (layout constants and the axis ranges are the only numbers in this file).

Dumbbell charts (linked, noise): a hollow dot is the state before, a filled dot the state after, joined by a 2 px
line; when the dots are too close for both to show, the hollow one becomes a ring around the filled one.
"""
import argparse
import importlib.util
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))


def _load(name, *parts):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, *parts))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


charts = _load("bench_charts", "bench", "charts.py")

NOTES_PATH = os.path.join(ROOT, "bench", "results", "notes.json")
OUT_DIR = os.path.join(ROOT, "docs", "assets", "charts")

LANGS = charts.LANGS
THEMES = charts.THEMES
CHARTS = ("linked", "limit", "noise", "replies", "budget")

W, MARGIN, TITLE_Y = charts.W, charts.MARGIN, charts.TITLE_Y
SIZE_LABEL, SIZE_SMALL = charts.SIZE_LABEL, charts.SIZE_SMALL
LABEL_X, TINT = charts.LABEL_X, charts.TINT
PALETTE = charts.PALETTE
HYBRID, EMBEDDING = 0, 1        # palette["arm"] slots of this project's two stores: hybrid is the accent blue

TXT = {
    "zh": {
        "dev": "开发集", "heldout": "留出集",
        "data_note": "题目由语言模型编写，另做过一遍复核",
        "setup_linked": "聊天测试题，真实网关，bge-m3，broad 档，limit %d",
        "setup_limit": "聊天测试题，真实网关，bge-m3，broad 档，linked 开",
        "setup_noise": "聊天测试题，bge-m3，broad 档",
        "setup_replies": "聊天测试题的会话，写回复和评判的都是语言模型，只用开发集",
        "setup_budget": "BEAM 和 LongMemEval-S 抽样，embedding 存储，broad 档，limit %d",
        "src": "%s · %s · %s",
        "stores": {"hybrid": "hybrid 存储", "embedding": "embedding 存储"},
        # ---- linked
        "t_linked": "linked 步骤关与开：交出的记忆、安静率、每句条数，开发集和留出集",
        "linked_off": "空心：linked 关", "linked_on": "实心：linked 开",
        "linked_rows": ("直接相关的记忆交出", "连带记忆交出", "交出的里相关的占比", "追问：直接相关交出",
                        "该安静的闲聊保持安静"),
        "linked_items": "每句交出 %s → %s 条", "linked_items_same": "每句交出 %s 条",
        "linked_note": "每个点是一个百分比，数字写作 关 → 开；两点相同时只画一个实心点，靠得太近时空心圈套在实心点外面。"
                       "第一行、第二行和每句条数按联想闲聊算，第四行按追问算，最后一行按该安静的闲聊算。"
                       "一道题占几个百分点，差几个点是几道题的事。",
        # ---- limit
        "t_limit": "默认条数上限：联想闲聊的直接命中（左）和每句交出的无关记忆（右）",
        "limit_hit": "联想闲聊的直接命中（%）", "limit_unrel": "每句联想闲聊交出的无关记忆（条）",
        "limit_x": "条数上限 limit", "limit_default": "默认",
        "limit_dev": "开发集：实线、实心点", "limit_held": "留出集：虚线、空心点",
        "limit_note": "留出集只量了两个上限，所以虚线只连两个点。竖线是选定的默认上限。左图纵轴从 %d%% 起，不是从 0 起；"
                      "右图从 0 起。数字前的圆点标明它属于哪条线：实心是开发集，空心是留出集，颜色同线；两条线几乎重合时靠它分辨。",
        # ---- noise
        "t_noise": "减少无关记忆被用上的两个办法：改前和改后，开发集和留出集",
        "before": "空心：改前", "after": "实心：改后",
        "g_strict": "把说明写严", "g_strict_sub": "只改说明，交过去的记忆不变",
        "g_picks": "让模型先挑", "g_picks_sub": "回复之前，小模型从候选里挑",
        "noise_rows": {"assoc_unrelated": ("联想闲聊", "用了无关记忆"),
                       "quiet_unrelated": ("该安静的闲聊", "用了无关记忆"),
                       "assoc_related": ("联想闲聊", "用了相关记忆")},
        "noise_share": ("每句闲聊交出的记忆", "其中相关的占比"),
        "noise_items": "每句闲聊交出 %s → %s 条",
        "noise_note": "各行的好坏方向不同：用了无关记忆越低越好，用了相关记忆和相关的占比越高越好。“用了”按回复和记忆有一段相同的字句判断，"
                      "换了说法的引用算不上；让模型先挑量的是交出去的记忆，不是回复。两个办法在开发集上选出，在留出集上各验证一次。",
        # ---- replies
        "t_replies": "四个设置和现在的产品盲评配对：按轮（左）和按会话（右）",
        "rep_win": "偏好该设置", "rep_tie": "持平", "rep_loss": "偏好基线",
        "rep_none": "未评判：回复相同，或整段会话没有评过的轮",
        "rep_turns": "按轮，每条柱 %d 轮", "rep_sessions": "按会话，每条柱 %d 段",
        "rep_p_turn": "p（轮）= %s", "rep_p_session": "p（会话）= %s",
        "rep_settings": {"after": ("after", "回复之后再查一次，最多留 2 条"),
                         "recent": ("recent", "新对话第一轮带上上一段对话里最强的 3 条"),
                         "cap3": ("cap3", "第二轮起每轮最多新交 3 条"),
                         "strict": ("strict", "记忆块第一句用严格的说法")},
        "rep_note": "一条柱是一个设置和基线（现在的产品）比较的结果。评判模型不知道哪条回复来自哪个设置，顺序随机；回复相同的轮不评。"
                    "p 值是符号检验；p（会话）按整段会话算，因为同一段会话里的轮不独立。没有一个设置的差别达到 p<0.05。"
                    "窄的色块里不写数字，数字见原文的表。只用了开发集。",
        # ---- budget
        "t_budget": "字数预算加大：有证据的题变多，证据占交出内容的比例变低",
        "bud_beam": "BEAM，10 万词元档", "bud_lme": "LongMemEval-S 抽样",
        "bud_q": "交出的内容里有证据的题", "bud_s": "交出的条目里证据占的比例",
        "bud_q_end": "有证据的题", "bud_s_end": "证据占的比例",
        "bud_x": "字数预算 budget（字符）", "bud_chars": "%d 字/题",
        "bud_note": "存储是 embedding，档位 broad，limit %d；这两套英文题库把助手的长篇回话也算作记忆。横轴是预算的倍增刻度，"
                    "四个点等距，刻度下面是实际每题交出的字符数。数字抄自文档里的表，结果文件还没有放进仓库。",
    },
    "en": {
        "dev": "development set", "heldout": "held-out set",
        "data_note": "the questions were written by language models and reviewed in a separate pass",
        "setup_linked": "chat test set, real gateway, bge-m3, broad profile, limit %d",
        "setup_limit": "chat test set, real gateway, bge-m3, broad profile, linked on",
        "setup_noise": "chat test set, bge-m3, broad profile",
        "setup_replies": "sessions of the chat test set, replies written and judged by language models, development set only",
        "setup_budget": "BEAM and a LongMemEval-S sample, embedding store, broad profile, limit %d",
        "src": "%s · %s · %s",
        "stores": {"hybrid": "hybrid store", "embedding": "embedding store"},
        "t_linked": "The linked step off and on: delivered memories, quiet rate, items per remark",
        "linked_off": "hollow: linked off", "linked_on": "filled: linked on",
        "linked_rows": ("direct memory delivered", "linked memories delivered", "related share of delivered",
                        "follow-up: direct delivered", "quiet when it should be"),
        "linked_items": "items per remark %s → %s", "linked_items_same": "items per remark %s",
        "linked_note": "Each dot is a percentage and the numbers read off → on; equal values get one filled dot, and dots too close "
                       "to separate become a ring around the filled one. The first two rows and the items per remark count "
                       "association remarks, the fourth row follow-ups, the last row the remarks that call for no memory. "
                       "One question is a few percentage points, so a gap of a few points is a few questions.",
        "t_limit": "Default limit: direct hit of association remarks (left), unrelated memories per remark (right)",
        "limit_hit": "association remarks: direct hit (%)", "limit_unrel": "association remarks: unrelated memories per remark",
        "limit_x": "limit (items per recall)", "limit_default": "default",
        "limit_dev": "development set: solid, filled", "limit_held": "held-out set: dashed, hollow",
        "limit_note": "The held-out set was run at two limits only, so its dashed line joins two points. The vertical line is the "
                      "default that was chosen. The left axis starts at %d%%, not at 0; the right one starts at 0. The dot in front of "
                      "a number says which line it belongs to: filled is the development set, hollow the held-out set, in the colour of the line.",
        "t_noise": "Two remedies for the use of unrelated memories: before and after",
        "before": "hollow: before", "after": "filled: after",
        "g_strict": "strict wording of the instruction", "g_strict_sub": "only the instruction changes",
        "g_picks": "a small model picks first", "g_picks_sub": "it picks from the candidates",
        "noise_rows": {"assoc_unrelated": ("association remarks", "used unrelated memories"),
                       "quiet_unrelated": ("remarks that call for no memory", "used unrelated memories"),
                       "assoc_related": ("association remarks", "used related memories")},
        "noise_share": ("memories delivered per remark", "share that is related"),
        "noise_items": "items per remark %s → %s",
        "noise_note": "The rows differ in which direction is good: lower is better for the use of unrelated memories, higher is better "
                      "for the use of related ones and for the related share. A memory counts as used when the reply shares a run of "
                      "words with it; a paraphrase is missed. The picking step is measured on the memories delivered, not on the "
                      "replies. Both remedies were chosen on the development set and checked once on the held-out set.",
        "t_replies": "Four settings against the current product, blind paired judging: by turn and by conversation",
        "rep_win": "setting preferred", "rep_tie": "tie", "rep_loss": "baseline preferred",
        "rep_none": "not judged: identical reply, or no judged turn in the conversation",
        "rep_turns": "by turn, %d turns per bar", "rep_sessions": "by conversation, %d per bar",
        "rep_p_turn": "p (turns) = %s", "rep_p_session": "p (conversations) = %s",
        "rep_settings": {"after": ("after", "a second lookup after the reply, keep at most 2"),
                         "recent": ("recent", "first turn of a new conversation carries the strongest 3 of the previous one"),
                         "cap3": ("cap3", "from the second turn on, at most 3 new per turn"),
                         "strict": ("strict", "the first sentence of the memory block is worded strictly")},
        "rep_note": "A bar is one setting compared with the baseline (the current product). The judge did not know which reply came from "
                    "which setting and the order was random; turns with identical replies are not judged. The p values come from a "
                    "sign test; p (conversations) counts whole conversations, because turns of one conversation are not independent. No setting "
                    "reaches p<0.05. Narrow segments carry no number; see the table of the source. Development set only.",
        "t_budget": "A larger budget: evidence for more questions, a smaller evidence share",
        "bud_beam": "BEAM, 100K-token tier", "bud_lme": "LongMemEval-S sample",
        "bud_q": "questions whose delivered text holds evidence", "bud_s": "share of delivered items that are evidence",
        "bud_q_end": "questions with evidence", "bud_s_end": "evidence share of items",
        "bud_x": "budget (characters); below it, characters delivered per question", "bud_chars": "%d chars",
        "bud_note": "Embedding store, broad profile, limit %d; both English question sets count the assistant's long replies as memories. "
                    "The x axis doubles the budget at every step, so the four points are equally spaced; under each tick, the "
                    "characters actually delivered per question. The figures are copied from the table of the document; the result "
                    "file is not in the repository yet.",
    },
}


# ------------------------------------------------------------------ small helpers

def tw(text, size):
    """text_width of bench/charts.py, plus the width the arrow glyph really takes."""
    return charts.text_width(text, size) + 0.5 * size * str(text).count("→")


_UNIT = re.compile(r"[（“《「]?(?:[!-~]+|[^\x00-\x7f\s])[。，、；：！？）”》」』]*\s*")


def wrap(text, size=SIZE_SMALL, max_width=W - 2 * MARGIN):
    """Break a note into lines no wider than max_width. A line breaks between two CJK characters or after a
    space, never inside a run of Latin letters or digits and never before a closing punctuation mark."""
    lines, line = [], ""
    for unit in _UNIT.findall(text):
        if line and tw((line + unit).rstrip(), size) > max_width:
            lines.append(line.rstrip())
            line = ""
        line += unit
    if line.strip():
        lines.append(line.rstrip())
    return lines


def f1(value):
    """A percentage as the notes print it: one decimal."""
    return "%.1f" % value


def f2(value):
    return "%.2f" % value


def new_doc(theme, lang, height=600):
    return charts.new_doc(None, theme, lang, height)


def ink_text(doc, x, y, content, color, anchor="start", cls="s", halo=False):
    style = "fill:%s" % color
    if halo:
        style += ";paint-order:stroke;stroke:%s;stroke-width:3px;stroke-linejoin:round" % doc.pal["surface"]
    doc.add('<text x="%.1f" y="%.1f" class="%s" text-anchor="%s" style="%s">%s</text>' % (
        x, y, cls, anchor, style, charts.esc(content)))


def value_text(doc, x, y, content, anchor="start", halo=False):
    """A value label: the secondary ink, 11 px (the way the forgetting chart prints its values)."""
    ink_text(doc, x, y, content, doc.pal["ink2"], anchor, "s", halo)


def hollow(doc, x, y, color, r=5.0):
    doc.add('<circle cx="%.1f" cy="%.1f" r="%s" fill="%s" stroke="%s" stroke-width="2.5"/>' % (
        x, y, r, doc.pal["surface"], color))


def polyline(doc, pts, color, dash=""):
    doc.add('<polyline points="%s" fill="none" stroke="%s" stroke-width="2" stroke-linejoin="round" '
            'stroke-linecap="round"%s/>' % (" ".join("%.1f,%.1f" % p for p in pts), color,
                                            (' stroke-dasharray="%s"' % dash) if dash else ""))


def legend(doc, title, entries):
    """The title and rows of legend entries. Kinds: ('ring', text, colour), ('dot', text, colour),
    ('line', text, colour, dash, marker) with marker None, 'dot' or 'ring', ('swatch', text, fill, opacity)."""
    doc.text(MARGIN, TITLE_Y, title, "t")
    x, y = MARGIN, TITLE_Y + 24
    surface = doc.pal["surface"]
    for entry in entries:
        kind, text = entry[0], entry[1]
        width = {"ring": 20, "dot": 20, "line": 36, "swatch": 22}[kind] + tw(text, SIZE_SMALL)
        if x + width > W - MARGIN and x > MARGIN:
            x, y = MARGIN, y + 20
        if kind == "ring":
            doc.add('<circle cx="%.1f" cy="%.1f" r="5" fill="%s" stroke="%s" stroke-width="2.5"/>' % (
                x + 6, y - 4.5, surface, entry[2]))
            x += 20
        elif kind == "dot":
            doc.circle(x + 6, y - 4.5, 5, entry[2])
            x += 20
        elif kind == "line":
            colour, dash, marker = entry[2], entry[3], entry[4]
            doc.add('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" stroke-width="2"%s/>' % (
                x, y - 4.5, x + 26, y - 4.5, colour, (' stroke-dasharray="%s"' % dash) if dash else ""))
            if marker == "dot":
                doc.circle(x + 13, y - 4.5, 5, colour)
            elif marker == "ring":
                doc.add('<circle cx="%.1f" cy="%.1f" r="5" fill="%s" stroke="%s" stroke-width="2.5"/>' % (
                    x + 13, y - 4.5, surface, colour))
            x += 36
        else:
            doc.add('<rect x="%.1f" y="%.1f" width="14" height="8" rx="2" fill="%s"%s/>' % (
                x, y - 9, entry[2], "" if entry[3] is None else ' fill-opacity="%s"' % entry[3]))
            x += 22
        doc.text(x, y, text, "s")
        x += tw(text, SIZE_SMALL) + 22
    return y


def footer(doc, y, note, source_text):
    """The wrapped note and the wrapped source line; sets the document height to fit them."""
    for line in wrap(note):
        doc.text(MARGIN, y, line, "s")
        y += 18
    for line in wrap(source_text):
        doc.text(MARGIN, y, line, "s")
        y += 18
    doc.h = int(y - 2)


def source_text(section, t, setup, chat=False):
    text = t["src"] % (section["source"], setup, section["date"])
    return text + " · " + t["data_note"] if chat else text


def backing(doc, x, y, w, h):
    """A surface-coloured box behind a text that sits over grid lines."""
    doc.add('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s"/>' % (x, y, w, h, doc.pal["surface"]))


def grid_lines(doc, x0, scale, top, bottom, label_y, ticks=(0, 25, 50, 75, 100)):
    """Percent grid of a panel whose 100% is `scale` wide."""
    for tick in ticks:
        x = x0 + tick / 100.0 * scale
        doc.line(x, top, x, bottom, "axis" if tick == 0 else "grid")
        doc.text(x, label_y, "%d%%" % tick, "s", "middle")


# ------------------------------------------------------------------ dumbbells (linked, noise)

def dumbbell(doc, x0, scale, yc, before, after, text):
    """Before (hollow) and after (filled) on a 0-100 scale, joined by a 2 px line; `text` is printed to the right
    of the right-hand dot. Equal values: one filled dot."""
    accent = doc.pal["accent"]
    xb, xa = x0 + before / 100.0 * scale, x0 + after / 100.0 * scale
    if before == after:
        doc.circle(xa, yc, 5, accent)
        end = xa
    elif abs(xb - xa) < 9:
        # too close for two dots: a ring around the filled one
        doc.add('<circle cx="%.1f" cy="%.1f" r="8" fill="none" stroke="%s" stroke-width="2"/>' % (xb, yc, accent))
        doc.circle(xa, yc, 4.5, accent)
        end = max(xb, xa) + 3
    else:
        doc.line(min(xb, xa), yc, max(xb, xa), yc, "lead", width=2, color=accent)
        hollow(doc, xb, yc, accent)
        doc.circle(xa, yc, 5, accent)
        end = max(xb, xa)
    value_text(doc, end + 12, yc + 4, text)


def pair_text(before, after, fmt):
    """`before → after`, or the one value when they are equal (the dumbbell then has one dot)."""
    return fmt(after) if before == after else "%s → %s" % (fmt(before), fmt(after))


# ------------------------------------------------------------------ 1. linked

STORES = ("hybrid", "embedding")
SPLITS = ("dev", "heldout")
LINKED_KEYS = ("direct", "chain", "related", "follow_up", "quiet")


def chart_linked(notes, theme, lang):
    t, data = TXT[lang], notes["linked"]
    doc = new_doc(theme, lang)
    accent = doc.pal["accent"]
    legend(doc, t["t_linked"], [("ring", t["linked_off"], accent), ("dot", t["linked_on"], accent)])
    x0s, scale = (236.0, 574.0), 232.0
    row_h, head_h, items_h, gap = 28, 28, 28, 10
    top = 118
    block_h = head_h + row_h * len(LINKED_KEYS) + items_h + gap
    bottom = top + block_h * len(STORES) - gap
    for split, x0 in zip(SPLITS, x0s):
        doc.text(x0, top - 24, t[split], "lb")
        grid_lines(doc, x0, scale, top - 6, bottom, bottom + 18)
    y = top
    for store in STORES:
        doc.text(LABEL_X, y + 18, t["stores"][store], "lb")
        y += head_h
        for key, label in zip(LINKED_KEYS, t["linked_rows"]):
            yc = y + row_h / 2.0
            doc.text(LABEL_X + 10, yc + 4.5, label, "l")
            for split, x0 in zip(SPLITS, x0s):
                off, on = data["stores"][store][split]["off"][key], data["stores"][store][split]["on"][key]
                dumbbell(doc, x0, scale, yc, off, on, pair_text(off, on, f1))
            y += row_h
        for split, x0 in zip(SPLITS, x0s):
            off, on = data["stores"][store][split]["off"]["items"], data["stores"][store][split]["on"]["items"]
            text = t["linked_items_same"] % f2(on) if off == on else t["linked_items"] % (f2(off), f2(on))
            backing(doc, x0 + 2, y + 4, tw(text, SIZE_LABEL) + 10, 18)
            doc.text(x0 + 6, y + 18, text, "l")
        y += items_h + gap
    setup = t["setup_linked"] % data["limit"]
    footer(doc, bottom + 52, t["linked_note"], source_text(data, t, setup, chat=True))
    return doc.render()


# ------------------------------------------------------------------ value labels without collisions (limit)

CHIP = 12.0         # width taken by the identity mark in front of a value label (a dot: filled = development set)


def _overlap(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


def _candidates(x, y, w, h):
    """(distance index, side, box) of the places for a label of width w around the point (x, y), nearest first."""
    out = []
    for k, d in enumerate((9, 14, 21, 30, 42)):
        out += [
            (k, "u", (x - w / 2, y - d - h, x + w / 2, y - d)),
            (k, "d", (x - w / 2, y + d, x + w / 2, y + d + h)),
            (k, "r", (x + d + 2, y - h / 2, x + d + 2 + w, y + h / 2)),
            (k, "l", (x - d - 2 - w, y - h / 2, x - d - 2, y + h / 2)),
            (k, "ur", (x + d * 0.5, y - d * 0.9 - h, x + d * 0.5 + w, y - d * 0.9)),
            (k, "ul", (x - d * 0.5 - w, y - d * 0.9 - h, x - d * 0.5, y - d * 0.9)),
            (k, "dr", (x + d * 0.5, y + d * 0.9, x + d * 0.5 + w, y + d * 0.9 + h)),
            (k, "dl", (x - d * 0.5 - w, y + d * 0.9, x - d * 0.5, y + d * 0.9 + h)),
        ]
    return out


def place_values(points, obstacles, bounds, size=SIZE_SMALL):
    """Boxes for value labels so that no label overlaps another label, a marker, a line or the plot edge.
    `points` is a list of (x, y, text, preferred side or None); `obstacles` a list of (box, weight). Returns, in the
    same order, (box, leader end or None); a label that could not stay near its dot gets a leader line."""
    h = size + 3.0
    marks = [(x - 7, y - 7, x + 7, y + 7) for x, y, _, _ in points]
    placed = [None] * len(points)

    def cost_of(i, cand, prefer):
        k, side, box = cand
        cost = k * 2.0 + (0.0 if side == prefer else 1.0) + (6.0 if k >= 3 else 0.0)
        if box[0] < bounds[0] or box[2] > bounds[2] or box[1] < bounds[1] or box[3] > bounds[3]:
            cost += 1e5
        cost += sum(_overlap(box, p) for j, p in enumerate(placed) if p is not None and j != i) * 20
        cost += sum(_overlap(box, m) for m in marks) * 20
        cost += sum(_overlap(box, o) * wgt for o, wgt in obstacles)
        return cost

    order = sorted(range(len(points)), key=lambda i: -sum(
        1 for j, p in enumerate(points) if j != i and abs(p[0] - points[i][0]) < 70 and abs(p[1] - points[i][1]) < 40))
    chosen = [None] * len(points)
    for _ in range(3):
        for i in order:
            x, y, text, prefer = points[i]
            w = CHIP + tw(text, size)
            cands = _candidates(x, y, w, h)
            best = min(range(len(cands)), key=lambda n: (cost_of(i, cands[n], prefer), n))
            chosen[i] = cands[best]
            placed[i] = cands[best][2]
    out = []
    for (x, y, _, _), (k, side, box) in zip(points, chosen):
        leader = None
        if k >= 3:
            leader = (min(max(x, box[0]), box[2]), min(max(y, box[1]), box[3]))
        out.append((box, leader))
    return out


# ------------------------------------------------------------------ 2. limit

LIMIT_PANELS = (("direct", "limit_hit", 40.0, 72.0, (40, 50, 60, 70), "%d%%"),
                ("unrelated", "limit_unrel", 0.0, 5.0, (0, 1, 2, 3, 4, 5), "%d"))
LIMIT_DOMAIN = (3.4, 11.0)      # the x axis shows limits 5 to 10 with room for the labels and the line-end names


def chart_limit(notes, theme, lang):
    t, data = TXT[lang], notes["limit"]
    doc = new_doc(theme, lang)
    pal = doc.pal
    colours = {"hybrid": pal["arm"][HYBRID], "embedding": pal["arm"][EMBEDDING]}
    ink2 = pal["ink2"]
    legend(doc, t["t_limit"], [("line", "hybrid", colours["hybrid"], "", "dot"),
                               ("line", "embedding", colours["embedding"], "", "dot"),
                               ("line", t["limit_dev"], ink2, "", "dot"),
                               ("line", t["limit_held"], ink2, "6 4", "ring")])
    top, plot_h, plot_w = 128, 236, 340.0
    lefts = (64.0, 560.0)
    default = data["default"]
    shown = sorted({v for s in data["series"].values() for sp in s.values() for v in sp["limits"]})
    first = min(shown)
    for (key, title, lo, hi, ticks, fmt), left in zip(LIMIT_PANELS, lefts):
        def px(v, left=left):
            return left + (v - LIMIT_DOMAIN[0]) / (LIMIT_DOMAIN[1] - LIMIT_DOMAIN[0]) * plot_w

        def py(v, lo=lo, hi=hi):
            return top + plot_h - (v - lo) / (hi - lo) * plot_h

        doc.text(left, top - 34, t[title], "lb")
        for tick in ticks:
            doc.line(left, py(tick), left + plot_w, py(tick), "axis" if tick == ticks[0] else "grid")
            doc.text(left - 8, py(tick) + 4, fmt % tick, "s", "end")
        for v in shown:
            doc.line(px(v), top, px(v), top + plot_h, "grid")
            doc.text(px(v), top + plot_h + 18, str(v), "s", "middle")
        doc.text(left + plot_w / 2, top + plot_h + 38, t["limit_x"], "s", "middle")
        doc.add('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" stroke-width="1" stroke-opacity="0.7" stroke-dasharray="4 3"/>' % (
            px(default), top, px(default), top + plot_h, ink2))
        doc.text(px(default), top - 7, t["limit_default"], "s", "middle")
        marks, labels = [], []
        obstacles = [((px(default) - 1, top, px(default) + 1, top + plot_h), 0.3)]
        for store in STORES:
            for split in SPLITS:
                s = data["series"][store][split]
                pts = [(px(lim), py(v)) for lim, v in zip(s["limits"], s[key])]
                for (xa, ya), (xb, yb) in zip(pts, pts[1:]):      # the line is an obstacle, sampled every few px
                    n = max(2, int(math.hypot(xb - xa, yb - ya) / 4))
                    obstacles += [((xa + (xb - xa) * k / n - 2.5, ya + (yb - ya) * k / n - 2.5,
                                    xa + (xb - xa) * k / n + 2.5, ya + (yb - ya) * k / n + 2.5), 1.0) for k in range(n + 1)]
                marks.append((store, split, pts))
                for lim, (x, y), v in zip(s["limits"], pts, s[key]):
                    if lim in data["series"][store]["heldout"]["limits"]:   # labelled where the held-out set was run
                        labels.append((x, y, f2(v) if key == "unrelated" else f1(v), "l" if lim == first else None,
                                       colours[store], split == "heldout"))
        for store in STORES:        # the series name at the end of the development line
            s = data["series"][store]["dev"]
            x, y = px(s["limits"][-1]), py(s[key][-1])
            ink_text(doc, x + 12, y + 4, store, pal["ink"], "start", "lb")
            obstacles.append(((x + 8, y - 10, x + 14 + tw(store, SIZE_LABEL), y + 6), 1.0))
        for store, split, pts in marks:      # lines first, held-out markers, then the filled development markers
            polyline(doc, pts, colours[store], "6 4" if split == "heldout" else "")
        for store, split, pts in marks:
            if split == "heldout":
                for x, y in pts:
                    hollow(doc, x, y, colours[store], 5.5)
        for store, split, pts in marks:
            if split == "dev":
                for x, y in pts:
                    doc.circle(x, y, 5, colours[store])
        placement = place_values([lb[:4] for lb in labels], obstacles,
                                 (left + 2, top + 2, left + plot_w, top + plot_h - 2))
        for lb, (box, leader) in zip(labels, placement):
            if leader:
                doc.line(lb[0], lb[1], leader[0], leader[1], "lead", color=ink2)
            cy = (box[1] + box[3]) / 2.0
            if lb[5]:
                doc.add('<circle cx="%.1f" cy="%.1f" r="3.2" fill="%s" stroke="%s" stroke-width="1.6"/>' % (
                    box[0] + 4, cy, pal["surface"], lb[4]))
            else:
                doc.add('<circle cx="%.1f" cy="%.1f" r="4" fill="%s"/>' % (box[0] + 4, cy, lb[4]))
            value_text(doc, box[0] + CHIP, cy + 4, lb[2], "start", halo=True)
    note = t["limit_note"] % LIMIT_PANELS[0][2]
    footer(doc, top + plot_h + 64, note, source_text(data, t, t["setup_limit"], chat=True))
    return doc.render()


# ------------------------------------------------------------------ 3. noise

def noise_row_label(doc, yc, lines):
    doc.text(LABEL_X + 10, yc - 2, lines[0], "l")
    doc.text(LABEL_X + 10, yc + 12, lines[1], "s")


def chart_noise(notes, theme, lang):
    t, data = TXT[lang], notes["noise"]
    doc = new_doc(theme, lang)
    accent = doc.pal["accent"]
    legend(doc, t["t_noise"], [("ring", t["before"], accent), ("dot", t["after"], accent)])
    x0s, scale = (284.0, 604.0), 205.0
    row_h, head_h, items_h, gap = 38, 42, 30, 8
    top = 118
    strict, picks = data["strict"]["rows"], data["picks"]
    bottom = top + head_h * 2 + row_h * (len(strict) + 1) + items_h + gap
    for split, x0 in zip(SPLITS, x0s):
        doc.text(x0, top - 24, t[split], "lb")
        grid_lines(doc, x0, scale, top - 6, bottom, bottom + 18)

    def heading(y, name, sub):
        doc.text(LABEL_X, y + 17, name, "lb")
        doc.text(LABEL_X, y + 33, sub, "s")

    y = top
    heading(y, t["g_strict"], t["g_strict_sub"])
    y += head_h
    for row in strict:
        yc = y + row_h / 2.0
        noise_row_label(doc, yc, t["noise_rows"][row["id"]])
        for split, x0 in zip(SPLITS, x0s):
            b, a = row[split]["before"], row[split]["after"]
            dumbbell(doc, x0, scale, yc, b, a, pair_text(b, a, lambda v: f1(v) + "%"))
        y += row_h
    y += gap
    heading(y, t["g_picks"], t["g_picks_sub"])
    y += head_h
    yc = y + row_h / 2.0
    noise_row_label(doc, yc, t["noise_share"])
    for split, x0 in zip(SPLITS, x0s):
        b, a = picks["related_share"][split]["before"], picks["related_share"][split]["after"]
        dumbbell(doc, x0, scale, yc, b, a, pair_text(b, a, lambda v: f1(v) + "%"))
    y += row_h
    for split, x0 in zip(SPLITS, x0s):
        b, a = picks["items"][split]["before"], picks["items"][split]["after"]
        text = t["noise_items"] % (f2(b), f2(a))
        backing(doc, x0 + 2, y + 4, tw(text, SIZE_LABEL) + 10, 18)
        doc.text(x0 + 6, y + 18, text, "l")
    footer(doc, bottom + 52, t["noise_note"], source_text(data, t, t["setup_noise"], chat=True))
    return doc.render()


# ------------------------------------------------------------------ 4. replies

def _rgb(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def _lum(rgb):
    def lin(v):
        v /= 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a, b):
    la, lb = _lum(a), _lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def blend(fg, bg, alpha):
    return tuple(round(f * alpha + b * (1 - alpha)) for f, b in zip(_rgb(fg), _rgb(bg)))


def ink_on(doc, fill_rgb):
    """The ink (the theme's ink, its surface colour, or black / white) that contrasts most with a fill."""
    pal = doc.pal
    options = [pal["ink"], pal["surface"], "#000000", "#ffffff"]
    return max(options, key=lambda c: _contrast(_rgb(c), fill_rgb))


REPLY_NONE_ALPHA = 0.3      # the pale tint of the neutral: clearly weaker than the tie grey


def stacked_bar(doc, x0, yc, width, total, parts, bar_h=24):
    """parts: [(count, fill colour, opacity or None)] left to right, drawn as segments with 2 px surface gaps;
    the count goes inside a segment wide enough for it, in the ink that contrasts with its fill."""
    surface = doc.pal["surface"]
    x = x0
    for count, fill, alpha in parts:
        w = count / float(total) * width
        if count <= 0:
            continue
        if alpha is not None:       # an opaque base, so the grid does not show through the pale tint
            doc.add('<rect x="%.1f" y="%.1f" width="%.1f" height="%d" fill="%s"/>' % (x, yc - bar_h / 2, w, bar_h, surface))
        doc.add('<rect x="%.1f" y="%.1f" width="%.1f" height="%d" fill="%s"%s stroke="%s" stroke-width="2"/>' % (
            x, yc - bar_h / 2, w, bar_h, fill, "" if alpha is None else ' fill-opacity="%s"' % alpha, surface))
        label = str(count)
        if w >= tw(label, SIZE_LABEL) + 12:
            rgb = blend(fill, surface, alpha) if alpha is not None else _rgb(fill)
            ink_text(doc, x + w / 2, yc + 4.5, label, ink_on(doc, rgb), "middle", "lb")
        x += w


def chart_replies(notes, theme, lang):
    t, data = TXT[lang], notes["replies"]
    doc = new_doc(theme, lang)
    pal = doc.pal
    fills = {"win": pal["accent"], "tie": pal["neutral"], "loss": pal["arm"][1], "none": pal["neutral"]}
    legend(doc, t["t_replies"], [("swatch", t["rep_win"], fills["win"], None), ("swatch", t["rep_tie"], fills["tie"], None),
                                 ("swatch", t["rep_loss"], fills["loss"], None),
                                 ("swatch", t["rep_none"], fills["none"], REPLY_NONE_ALPHA)])
    x0s, width = (282.0, 612.0), 195.0
    row_h, top = 54, 126
    rows = data["rows"]
    bottom = top + row_h * len(rows)
    doc.text(x0s[0], top - 26, t["rep_turns"] % data["turns"], "lb")
    doc.text(x0s[1], top - 26, t["rep_sessions"] % data["sessions"], "lb")
    for x0 in x0s:
        for tick in (0, 50, 100):
            x = x0 + tick / 100.0 * width
            doc.line(x, top - 8, x, bottom, "axis" if tick == 0 else "grid")
            doc.text(x, bottom + 18, "%d%%" % tick, "s", "middle")
    for i, row in enumerate(rows):
        yc = top + i * row_h + row_h / 2.0
        name, description = t["rep_settings"][row["id"]]
        doc.text(LABEL_X, yc - 8, name, "lb")
        desc_lines = wrap(description, SIZE_SMALL, x0s[0] - LABEL_X - 20)
        for k, line in enumerate(desc_lines[:2]):
            doc.text(LABEL_X, yc + 6 + 13 * k, line, "s")
        turns = [(row["wins"], fills["win"], None), (row["ties"], fills["tie"], None),
                 (row["losses"], fills["loss"], None), (row["identical"], fills["none"], REPLY_NONE_ALPHA)]
        stacked_bar(doc, x0s[0], yc, width, data["turns"], turns)
        value_text(doc, x0s[0] + width + 10, yc + 4, t["rep_p_turn"] % f2(row["p_turn"]))
        sessions = [(row["sessions_for"], fills["win"], None), (row["sessions_tied"], fills["tie"], None),
                    (row["sessions_against"], fills["loss"], None),
                    (data["sessions"] - row["judged_sessions"], fills["none"], REPLY_NONE_ALPHA)]
        stacked_bar(doc, x0s[1], yc, width, data["sessions"], sessions)
        value_text(doc, x0s[1] + width + 10, yc + 4, t["rep_p_session"] % f2(row["p_session"]))
    setup = t["setup_replies"]
    footer(doc, bottom + 50, t["rep_note"], source_text(data, t, setup, chat=True))
    return doc.render()


# ------------------------------------------------------------------ 5. budget

def chart_budget(notes, theme, lang):
    t, data = TXT[lang], notes["budget"]
    doc = new_doc(theme, lang)
    pal = doc.pal
    c_q, c_s = pal["arm"][HYBRID], pal["arm"][EMBEDDING]
    legend(doc, t["t_budget"], [("line", t["bud_q"], c_q, "", "dot"), ("line", t["bud_s"], c_s, "", "dot")])
    top, plot_h, plot_w = 128, 250, 262.0
    lefts = (64.0, 548.0)
    budgets = data["budgets"]
    titles = {"beam": t["bud_beam"], "longmemeval": t["bud_lme"]}
    n = len(budgets)
    for panel, left in zip(data["sets"], lefts):
        def px(i, left=left):
            return left + 26 + i / float(n - 1) * (plot_w - 52)

        def py(v):
            return top + plot_h - v / 100.0 * plot_h

        doc.text(left, top - 30, titles[panel["id"]], "lb")
        for tick in (0, 25, 50, 75, 100):
            doc.line(left, py(tick), left + plot_w, py(tick), "axis" if tick == 0 else "grid")
            doc.text(left - 8, py(tick) + 4, "%d%%" % tick, "s", "end")
        for i, budget in enumerate(budgets):
            doc.line(px(i), top, px(i), top + plot_h, "grid")
            doc.text(px(i), top + plot_h + 18, str(budget), "s", "middle")
            doc.text(px(i), top + plot_h + 32, t["bud_chars"] % panel["chars"][i], "s", "middle")
        doc.text(left + plot_w / 2, top + plot_h + 54, t["bud_x"], "s", "middle")
        for key, colour, end_name, below in (("questions", c_q, t["bud_q_end"], False), ("share", c_s, t["bud_s_end"], True)):
            values = panel[key]
            polyline(doc, [(px(i), py(v)) for i, v in enumerate(values)], colour)
        for key, colour, end_name, below in (("questions", c_q, t["bud_q_end"], False), ("share", c_s, t["bud_s_end"], True)):
            values = panel[key]
            for i, v in enumerate(values):
                doc.circle(px(i), py(v), 5, colour)
                value_text(doc, px(i), py(v) + (22 if below else -12), f1(v) + "%", "middle", halo=True)
            ink_text(doc, px(n - 1) + 14, py(values[-1]) + 4, end_name, pal["ink"], "start", "lb")
    footer(doc, top + plot_h + 82, t["bud_note"] % data["limit"], source_text(data, t, t["setup_budget"] % data["limit"]))
    return doc.render()


# ------------------------------------------------------------------ driver

BUILDERS = {"linked": chart_linked, "limit": chart_limit, "noise": chart_noise, "replies": chart_replies,
            "budget": chart_budget}


def render_chart(name, notes, theme, lang):
    """SVG text of one chart."""
    return BUILDERS[name](notes, theme, lang)


def render_all(notes, out_dir, charts_=CHARTS, langs=LANGS, themes=THEMES):
    """Write every chart as note-<name>.<lang>.<theme>.svg; returns the list of written paths."""
    os.makedirs(out_dir, exist_ok=True)
    written = []
    for name in charts_:
        for lang in langs:
            for theme in themes:
                path = os.path.join(out_dir, "note-%s.%s.%s.svg" % (name, lang, theme))
                with open(path, "w", encoding="utf-8", newline="\n") as f:
                    f.write(render_chart(name, notes, theme, lang))
                written.append(path)
    return written


def main(argv=None):
    parser = argparse.ArgumentParser(description="Write the charts of the design notes as SVG.")
    parser.add_argument("--out", default=OUT_DIR, help="output directory (default docs/assets/charts)")
    args = parser.parse_args(argv)
    try:
        with open(NOTES_PATH, encoding="utf-8") as f:
            notes = json.load(f)
    except (OSError, ValueError) as error:
        print("cannot read %s: %s" % (NOTES_PATH, type(error).__name__), file=sys.stderr)
        return 1
    paths = render_all(notes, args.out)
    print("wrote %d chart file(s) to %s" % (len(paths), args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
