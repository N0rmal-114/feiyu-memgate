"""Plan and check the "mood extension" of a split of the chat test set. Never prints a memory text or a message.

    python -B mood_tool.py plan  <split folder>                      # world -> the four emotions it must use
    python -B mood_tool.py check <split folder> <mood folder> [world ...]

A mood file is <mood folder>/<same file name as the world>.json:

    {"world": "<the world's name>",
     "memories": {"x01": {"text": "...", "date": "YYYY-MM-DD", "emotion": "sad"}, ... x04},
     "cases":    [{"id": "e01", "emotion": "sad", "explicit": true, "message": "...", "direct": ["x01"], "why": "..."}, ... e08],
     "neutral":  [{"id": "n01", "kind": "other-person", "message": "...", "why": "..."}, ... n04]}
"""
import json
import os
import re
import sys

EMOTIONS = ["sad", "angry", "anxious", "tired", "lonely", "happy"]
# four of the six per world, rotating so that every emotion is used by eight worlds of twelve
PLANS = [[0, 1, 2, 3], [1, 2, 3, 4], [2, 3, 4, 5], [3, 4, 5, 0], [4, 5, 0, 1], [5, 0, 1, 2]]
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CJK = re.compile(r"[一-鿿]")


def worlds(split):
    return sorted(name for name in os.listdir(split) if name.endswith(".json"))


def plan(split):
    return {name: [EMOTIONS[i] for i in PLANS[index % len(PLANS)]] for index, name in enumerate(worlds(split))}


def bigrams(text):
    chars = [c for c in text if CJK.match(c)]
    return {a + b for a, b in zip(chars, chars[1:])}


def check_one(split, folder, name, wanted):
    problems = []
    path = os.path.join(folder, name)
    if not os.path.exists(path):
        return ["the file is missing"]
    try:
        with open(path, encoding="utf-8") as handle:
            doc = json.load(handle)
    except ValueError as error:
        return ["not valid JSON: %s" % str(error)[:80]]
    with open(os.path.join(split, name), encoding="utf-8") as handle:
        world = json.load(handle)
    if doc.get("world") != world["world"]:
        problems.append('"world" must be the world file\'s own "world" value')
    dates = sorted(m["date"] for m in world["memories"].values())
    existing_texts = {m["text"] for m in world["memories"].values()}
    existing_messages = {c.get("message") for c in world.get("cases", [])}
    memories = doc.get("memories")
    if not isinstance(memories, dict) or sorted(memories) != ["x01", "x02", "x03", "x04"]:
        return problems + ['"memories" must have exactly the keys x01, x02, x03, x04']
    for index, mid in enumerate(sorted(memories)):
        m = memories[mid]
        text = m.get("text") if isinstance(m, dict) else None
        if not isinstance(text, str) or not text.startswith("主人"):
            problems.append("%s: the text must start with 主人" % mid)
            continue
        if not 18 <= len(text) <= 60:
            problems.append("%s: the text has %d characters, 18 to 60 wanted" % (mid, len(text)))
        if text in existing_texts:
            problems.append("%s: the text repeats a memory of the world" % mid)
        if m.get("emotion") != wanted[index]:
            problems.append("%s: emotion must be %s" % (mid, wanted[index]))
        if not isinstance(m.get("date"), str) or not DATE.match(m["date"]) or not dates[0] <= m["date"] <= dates[-1]:
            problems.append("%s: the date must be YYYY-MM-DD between %s and %s" % (mid, dates[0], dates[-1]))
        if "\n" in text or "\\" in text:
            problems.append("%s: no line break or backslash in a text" % mid)
    cases = doc.get("cases")
    if not isinstance(cases, list) or [c.get("id") for c in cases if isinstance(c, dict)] != ["e%02d" % i for i in range(1, 9)]:
        return problems + ['"cases" must be eight objects with ids e01 to e08, in order']
    seen = set()
    per_memory = {mid: [] for mid in memories}
    for case in cases:
        cid = case["id"]
        message = case.get("message")
        direct = case.get("direct")
        if not isinstance(message, str) or not 6 <= len(message) <= 30:
            problems.append("%s: the message must have 6 to 30 characters" % cid)
            continue
        if message in seen or message in existing_messages:
            problems.append("%s: the message repeats another one" % cid)
        seen.add(message)
        if not isinstance(direct, list) or len(direct) != 1 or direct[0] not in memories:
            problems.append("%s: direct must name exactly one of x01 to x04" % cid)
            continue
        target = memories[direct[0]]
        if case.get("emotion") != target.get("emotion"):
            problems.append("%s: its emotion must be the emotion of its memory" % cid)
        if not isinstance(case.get("explicit"), bool):
            problems.append("%s: explicit must be true or false" % cid)
            continue
        per_memory[direct[0]].append(case["explicit"])
        if not case["explicit"] and isinstance(target.get("text"), str):
            shared = (bigrams(message) & bigrams(target["text"])) - {"主人"}
            if shared:
                problems.append("%s: an implicit message shares %d two-character piece(s) with its memory; reword it"
                                % (cid, len(shared)))
        if not isinstance(case.get("why"), str) or not case["why"]:
            problems.append("%s: why is missing" % cid)
    for mid, flags in per_memory.items():
        if sorted(flags) != [False, True]:
            problems.append("%s: needs exactly two cases, one explicit and one implicit" % mid)
    neutral = doc.get("neutral")
    if not isinstance(neutral, list) or [n.get("id") for n in neutral if isinstance(n, dict)] != ["n01", "n02", "n03", "n04"]:
        return problems + ['"neutral" must be four objects with ids n01 to n04, in order']
    if sorted(n.get("kind") for n in neutral) != ["other-person", "other-person", "plain", "plain"]:
        problems.append('neutral: two of kind "other-person" and two of kind "plain" wanted')
    for n in neutral:
        message = n.get("message")
        if not isinstance(message, str) or not 6 <= len(message) <= 30:
            problems.append("%s: the message must have 6 to 30 characters" % n["id"])
        elif message in seen or message in existing_messages:
            problems.append("%s: the message repeats another one" % n["id"])
        else:
            seen.add(message)
    return problems


def main(argv):
    if len(argv) >= 3 and argv[1] == "plan":
        for name, emotions in plan(argv[2]).items():
            print("%s: x01=%s x02=%s x03=%s x04=%s" % (name, *emotions))
        return 0
    if len(argv) >= 4 and argv[1] == "check":
        split, folder = argv[2], argv[3]
        wanted = plan(split)
        names = argv[4:] or sorted(wanted)
        bad = 0
        for name in names:
            if name not in wanted:
                print("%s: no such world in the split" % name)
                bad += 1
                continue
            problems = check_one(split, folder, name, wanted[name])
            bad += bool(problems)
            print("%s: %s" % (name, "ok" if not problems else "%d problem(s)" % len(problems)))
            for line in problems:
                print("    " + line)
        return 1 if bad else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
