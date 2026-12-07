"""Inputs for the model passes of the mood experiment. Prints counts only, never a text.

    python -B mood_prep.py <split folder> <mood folder> <out folder>

Writes, per world of the split (file names as the world files):
    <out>/cue-in/<world>.json   {"memories": [{"id": "x01", "text"}, ...]}      the four mood memories
    <out>/tag-in/<world>.json   {"memories": [{"id": "m01", "text"}, ...]}      all 64 memories, shuffled, ids hidden
    <out>/tag-map/<world>.json  {"m01": real id, ...}
    <out>/llm-in/<world>.json   {"items": [{"id": "q01", "text"}, ...]}         every message, shuffled, ids hidden
    <out>/llm-map/<world>.json  {"q01": [group, real id], ...}
"""
import json
import os
import random
import sys


def dump(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=1)


def main(split, mood_folder, out):
    counts = [0, 0, 0]
    for name in sorted(n for n in os.listdir(split) if n.endswith(".json")):
        with open(os.path.join(split, name), encoding="utf-8") as handle:
            world = json.load(handle)
        with open(os.path.join(mood_folder, name), encoding="utf-8") as handle:
            mood = json.load(handle)
        rng = random.Random("mood-prep:" + name)
        dump(os.path.join(out, "cue-in", name),
             {"memories": [{"id": mid, "text": m["text"]} for mid, m in mood["memories"].items()]})
        memories = [(mid, m["text"]) for mid, m in world["memories"].items()]
        memories += [(mid, m["text"]) for mid, m in mood["memories"].items()]
        rng.shuffle(memories)
        dump(os.path.join(out, "tag-in", name),
             {"memories": [{"id": "m%02d" % (i + 1), "text": text} for i, (_, text) in enumerate(memories)]})
        dump(os.path.join(out, "tag-map", name), {"m%02d" % (i + 1): mid for i, (mid, _) in enumerate(memories)})
        messages = [("existing", c["id"], c["message"]) for c in world["cases"]]
        messages += [("mood", c["id"], c["message"]) for c in mood["cases"]]
        messages += [("neutral", c["id"], c["message"]) for c in mood["neutral"]]
        rng.shuffle(messages)
        dump(os.path.join(out, "llm-in", name),
             {"items": [{"id": "q%02d" % (i + 1), "text": text} for i, (_, _, text) in enumerate(messages)]})
        dump(os.path.join(out, "llm-map", name),
             {"q%02d" % (i + 1): [group, cid] for i, (group, cid, _) in enumerate(messages)})
        counts[0] += 1
        counts[1] += len(memories)
        counts[2] += len(messages)
    print("worlds %d, memories %d, messages %d" % tuple(counts))


if __name__ == "__main__":
    main(*sys.argv[1:4])
