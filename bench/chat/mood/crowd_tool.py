"""Plan, check and merge the "crowd" part of the mood extension: several memories for the same mood.

    python -B crowd_tool.py plan  <split folder>                       # world -> the two moods to crowd
    python -B crowd_tool.py check <split folder> <mood folder> <crowd folder> [world ...]
    python -B crowd_tool.py merge <split folder> <mood folder> <crowd folder> <out folder>

Never prints a memory text or a message. A crowd file is <crowd folder>/<same file name as the world>.json:

    {"world": "<the world's name>",
     "memories": {"y01": {"text": "...", "date": "YYYY-MM-DD", "emotion": "<mood of x01>"}, ... y04,
                  "y05": {..., "emotion": "<mood of x02>"}, ... y08},
     "cases":    [{"id": "c01", "emotion": "...", "explicit": false, "message": "...", "direct": ["y01"],
                   "why": "..."}, ... c08]}       # case cNN is for memory yNN

`merge` writes one mood file per world holding x01-x04 and y01-y08, the cases e01-e08 and c01-c08 and the four
neutral messages; the dates of y01-y08 are drawn again there (seeded by the world's name) from the days of the
world's own memories, so that "the newest" says nothing about which memory a message is for.
"""
import json
import os
import random
import re
import sys

import mood_tool

DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
IDS = ["y%02d" % i for i in range(1, 9)]
CASES = ["c%02d" % i for i in range(1, 9)]


def load(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def check_one(split, mood_folder, folder, name, wanted):
    path = os.path.join(folder, name)
    if not os.path.exists(path):
        return ["the file is missing"]
    try:
        doc = load(path)
    except ValueError as error:
        return ["not valid JSON: %s" % str(error)[:80]]
    world = load(os.path.join(split, name))
    mood = load(os.path.join(mood_folder, name))
    problems = []
    if doc.get("world") != world["world"]:
        problems.append('"world" must be the world file\'s own "world" value')
    dates = sorted(m["date"] for m in world["memories"].values())
    taken = {m["text"] for m in world["memories"].values()} | {m["text"] for m in mood["memories"].values()}
    said = {c.get("message") for c in world.get("cases", [])} | {c["message"] for c in mood["cases"]}
    said |= {n["message"] for n in mood["neutral"]}
    memories = doc.get("memories")
    if not isinstance(memories, dict) or sorted(memories) != IDS:
        return problems + ['"memories" must have exactly the keys y01 to y08']
    for index, mid in enumerate(IDS):
        m = memories[mid]
        text = m.get("text") if isinstance(m, dict) else None
        if not isinstance(text, str) or not text.startswith("主人"):
            problems.append("%s: the text must start with 主人" % mid)
            continue
        if not 18 <= len(text) <= 60:
            problems.append("%s: the text has %d characters, 18 to 60 wanted" % (mid, len(text)))
        if text in taken:
            problems.append("%s: the text repeats another memory" % mid)
        taken.add(text)
        if m.get("emotion") != wanted[index // 4]:
            problems.append("%s: emotion must be %s" % (mid, wanted[index // 4]))
        if not isinstance(m.get("date"), str) or not DATE.match(m["date"]) or not dates[0] <= m["date"] <= dates[-1]:
            problems.append("%s: the date must be YYYY-MM-DD between %s and %s" % (mid, dates[0], dates[-1]))
        if "\n" in text or "\\" in text:
            problems.append("%s: no line break or backslash in a text" % mid)
    cases = doc.get("cases")
    if not isinstance(cases, list) or [c.get("id") for c in cases if isinstance(c, dict)] != CASES:
        return problems + ['"cases" must be eight objects with ids c01 to c08, in order']
    for index, case in enumerate(cases):
        cid, mid = case["id"], IDS[index]
        message = case.get("message")
        if not isinstance(message, str) or not 6 <= len(message) <= 30:
            problems.append("%s: the message must have 6 to 30 characters" % cid)
            continue
        if message in said:
            problems.append("%s: the message repeats another one" % cid)
        said.add(message)
        if case.get("direct") != [mid]:
            problems.append("%s: direct must be [\"%s\"]" % (cid, mid))
            continue
        if case.get("explicit") is not False:
            problems.append("%s: explicit must be false" % cid)
        target = memories[mid]
        if case.get("emotion") != target.get("emotion"):
            problems.append("%s: its emotion must be the emotion of its memory" % cid)
        if isinstance(target.get("text"), str):
            shared = (mood_tool.bigrams(message) & mood_tool.bigrams(target["text"])) - {"主人"}
            if shared:
                problems.append("%s: the message shares %d two-character piece(s) with its memory; reword it"
                                % (cid, len(shared)))
        if not isinstance(case.get("why"), str) or not case["why"]:
            problems.append("%s: why is missing" % cid)
    return problems


def crowded(split):
    return {name: emotions[:2] for name, emotions in mood_tool.plan(split).items()}


def merge(split, mood_folder, folder, out):
    os.makedirs(out, exist_ok=True)
    count = 0
    for name in sorted(crowded(split)):
        world = load(os.path.join(split, name))
        mood = load(os.path.join(mood_folder, name))
        crowd = load(os.path.join(folder, name))
        days = sorted(m["date"] for m in world["memories"].values())
        rng = random.Random("crowd-dates:" + name)
        for mid in IDS:
            entry = dict(crowd["memories"][mid])
            entry["date"] = rng.choice(days)
            mood["memories"][mid] = entry
        mood["cases"] = list(mood["cases"]) + list(crowd["cases"])
        with open(os.path.join(out, name), "w", encoding="utf-8") as handle:
            json.dump(mood, handle, ensure_ascii=False, indent=1)
        count += 1
    print("merged %d worlds" % count)


def main(argv):
    if len(argv) >= 3 and argv[1] == "plan":
        for name, emotions in crowded(argv[2]).items():
            print("%s: y01-y04=%s y05-y08=%s" % (name, *emotions))
        return 0
    if len(argv) >= 5 and argv[1] == "check":
        split, mood_folder, folder = argv[2:5]
        wanted = crowded(split)
        bad = 0
        for name in argv[5:] or sorted(wanted):
            if name not in wanted:
                print("%s: no such world in the split" % name)
                bad += 1
                continue
            problems = check_one(split, mood_folder, folder, name, wanted[name])
            bad += bool(problems)
            print("%s: %s" % (name, "ok" if not problems else "%d problem(s)" % len(problems)))
            for line in problems:
                print("    " + line)
        return 1 if bad else 0
    if len(argv) >= 6 and argv[1] == "merge":
        merge(*argv[2:6])
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
