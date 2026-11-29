"""Authoring tool for the worlds of the long-memory test set (bench/long/README.md).

A world holds about 30,000 characters, so it is written in parts:

    python -B bench/long/long_tool.py init <world.json> --world <name> --language en|zh|mixed --persona "<line>"
    python -B bench/long/long_tool.py add-memories <world.json> <part.json>
    python -B bench/long/long_tool.py drop-memories <world.json> <id> [<id> ...]
    python -B bench/long/long_tool.py renumber <world.json>
    python -B bench/long/long_tool.py set-cases <world.json> <cases.json>
    python -B bench/long/long_tool.py show <world.json> [--cases] [--full <id>]
    python -B bench/long/long_tool.py check <world.json>

`part.json` is a JSON list of {"text", "date"}. A part is added whole or not at all. `drop-memories` removes memories
no case uses and renumbers nothing; `renumber` closes the gaps and rewrites the case references, and is the last
step before `check`. The file is written in the style of bench/chat/sessions_tool.py (indent 1, characters as they
are, LF, one final newline), so writing an unchanged world back gives the same bytes. Exit status: 0 done, 1 the
request was refused or the world has problems, 2 a file of the wrong shape.
"""
import argparse
import importlib.util
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
CUT = 160


def _sibling(name):
    key = "bench_long_" + name
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, os.path.join(_HERE, name + ".py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


V = _sibling("validate")


def emit(text):
    sys.stdout.buffer.write((text + "\n").encode("utf-8"))
    sys.stdout.flush()


def load(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def write_world(path, world):
    """The style of the world files: indent 1, characters as they are, LF, one final newline."""
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(world, ensure_ascii=False, indent=1) + "\n")


def counts(world):
    """{"short": n, "long": n, "other": n, "total": n} of the memories of a world."""
    out = {"short": 0, "long": 0, "other": 0}
    for memory in world["memories"].values():
        out[V.classify(memory["text"]) or "other"] += 1
    out["total"] = len(world["memories"])
    return out


def init(path, name, language, persona):
    if os.path.exists(path):
        try:
            old = load(path)
        except (OSError, ValueError):
            old = None
        if isinstance(old, dict) and old.get("memories"):
            emit("%s: refusing to overwrite a world that has %d memories" % (os.path.basename(path), len(old["memories"])))
            return 1
    write_world(path, {"world": name, "language": language, "persona": persona, "memories": {}, "cases": []})
    emit("%s: new world %r (%s)" % (os.path.basename(path), name, language))
    return 0


def next_ids(taken, count):
    """The `count` lowest ids m001, m002, ... that are not in `taken`."""
    out, number = [], 1
    while len(out) < count:
        mid = "m%03d" % number
        if mid not in taken:
            out.append(mid)
        number += 1
    return out


def add_memories(path, part_path):
    world = load(path)
    part = load(part_path)
    base = os.path.basename(path)
    if not isinstance(part, list) or not all(isinstance(e, dict) for e in part):
        emit("%s: the part must be a JSON list of {text, date}" % os.path.basename(part_path))
        return 2
    sizes = V.SIZES
    memories = world["memories"]
    seen = {m["text"] for m in memories.values()}
    refused = []
    for number, entry in enumerate(part, 1):
        text, date = entry.get("text"), entry.get("date")
        label = "entry %d" % number
        if not isinstance(text, str):
            refused.append("%s: text must be a string" % label)
            continue
        if V.classify(text, sizes) is None:
            refused.append("%s: %d characters is neither short (%d to %d) nor long (%d to %d)" % (
                label, len(text), sizes["short"][0], sizes["short"][1], sizes["long_len"][0], sizes["long_len"][1]))
        if text in seen:
            refused.append("%s: the text is already in the world or earlier in the part" % label)
        seen.add(text)
        if not V.is_date(date):
            refused.append("%s: date must be a real date, YYYY-MM-DD" % label)
    if len(memories) + len(part) > sizes["memories"]:
        refused.append("%d memories and %d more would go over %d" % (len(memories), len(part), sizes["memories"]))
    if refused:
        for line in refused:
            emit("%s: refusing the part: %s" % (base, line))
        return 1
    ids = next_ids(set(memories), len(part))
    for mid, entry in zip(ids, part):
        memories[mid] = {"text": entry["text"], "date": entry["date"]}
    write_world(path, world)
    now = counts(world)
    emit("%s: added %s" % (base, " ".join(ids) if ids else "nothing"))
    emit("%s: now short %d, long %d, total %d" % (base, now["short"], now["long"], now["total"]))
    return 0


def uses(world):
    """{memory id: [case ids]} of the memories that evidence or also_ok name."""
    out = {}
    for item in world["cases"]:
        named = [e.get("id") for e in item.get("evidence", []) if isinstance(e, dict)] + list(item.get("also_ok", []))
        for mid in dict.fromkeys(named):
            out.setdefault(mid, []).append(item.get("id"))
    return out


def drop_memories(path, ids):
    world = load(path)
    base = os.path.basename(path)
    used = uses(world)
    refused = []
    for mid in ids:
        if mid not in world["memories"]:
            refused.append("%s is not a memory of the world" % mid)
        elif mid in used:
            refused.append("%s is used by %s" % (mid, ", ".join(used[mid])))
    if refused:
        for line in refused:
            emit("%s: refusing to drop: %s" % (base, line))
        return 1
    for mid in ids:
        del world["memories"][mid]
    write_world(path, world)
    emit("%s: dropped %s, %d memories left" % (base, " ".join(ids), len(world["memories"])))
    return 0


def renumber(path):
    world = load(path)
    order = sorted(world["memories"])
    mapping = {old: "m%03d" % number for number, old in enumerate(order, 1)}
    world["memories"] = {mapping[old]: world["memories"][old] for old in order}
    for item in world["cases"]:
        for entry in item.get("evidence", []):
            if isinstance(entry, dict) and entry.get("id") in mapping:
                entry["id"] = mapping[entry["id"]]
        item["also_ok"] = [mapping.get(mid, mid) for mid in item.get("also_ok", [])]
    write_world(path, world)
    moved = sum(1 for old, new in mapping.items() if old != new)
    emit("%s: %d memories, %d renumbered" % (os.path.basename(path), len(order), moved))
    return 0


def set_cases(path, cases_path):
    world = load(path)
    cases = load(cases_path)
    if not isinstance(cases, list):
        emit("%s: the file must hold a JSON list of cases" % os.path.basename(cases_path))
        return 2
    world["cases"] = cases
    write_world(path, world)
    kinds = {}
    for item in cases:
        kind = item.get("type") if isinstance(item, dict) else None
        kinds[kind] = kinds.get(kind, 0) + 1
    emit("%s: %d cases (%s)" % (os.path.basename(path), len(cases),
                                 ", ".join("%s %d" % (k, kinds[k]) for k in sorted(kinds, key=str))))
    return 0


def cut(text):
    flat = text.replace("\r", "").replace("\n", "↵")
    if len(text) <= CUT:
        return flat
    return text[:CUT].replace("\r", "").replace("\n", "↵") + "…[+%d]" % (len(text) - CUT)


def show(path, with_cases, full):
    world = load(path)
    memories = world["memories"]
    if full is not None:
        if full not in memories:
            emit("%s: no memory %s" % (os.path.basename(path), full))
            return 1
        emit(memories[full]["text"])
        return 0
    emit("world: %s (%s)" % (world.get("world"), world.get("language")))
    emit("persona: %s" % world.get("persona"))
    now = counts(world)
    emit("memories: short %d, long %d, other %d, total %d" % (now["short"], now["long"], now["other"], now["total"]))
    for mid in sorted(memories):
        memory = memories[mid]
        emit("%s  %d  %s  %s" % (mid, len(memory["text"]), memory.get("date"), cut(memory["text"])))
    if with_cases:
        emit("")
        emit("cases: %d" % len(world["cases"]))
        for item in world["cases"]:
            emit("%s  %s  %s" % (item.get("id"), item.get("type"), item.get("query")))
            for entry in item.get("evidence", []):
                emit("    evidence %s: %s" % (entry.get("id"), entry.get("quote")))
            if item.get("also_ok"):
                emit("    also_ok: %s" % ", ".join(item["also_ok"]))
            if item.get("why"):
                emit("    why: %s" % item["why"])
    return 0


def check(path):
    problems = V.problems_of(path)
    for line in problems:
        emit(line)
    emit("%s: %d problem(s)" % (os.path.basename(path), len(problems)))
    return 1 if problems else 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="long_tool.py", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("init")
    one.add_argument("world_file")
    one.add_argument("--world", required=True)
    one.add_argument("--language", required=True, choices=V.LANGUAGES)
    one.add_argument("--persona", required=True)
    one = sub.add_parser("add-memories")
    one.add_argument("world_file")
    one.add_argument("part")
    one = sub.add_parser("drop-memories")
    one.add_argument("world_file")
    one.add_argument("ids", nargs="+")
    one = sub.add_parser("renumber")
    one.add_argument("world_file")
    one = sub.add_parser("set-cases")
    one.add_argument("world_file")
    one.add_argument("cases")
    one = sub.add_parser("show")
    one.add_argument("world_file")
    one.add_argument("--cases", action="store_true")
    one.add_argument("--full", metavar="ID")
    one = sub.add_parser("check")
    one.add_argument("world_file")
    args = parser.parse_args(argv)
    path = args.world_file
    if args.command == "init":
        return init(path, args.world, args.language, args.persona)
    if not os.path.isfile(path):
        emit("%s: no such file" % path)
        return 2
    if args.command == "add-memories":
        return add_memories(path, args.part)
    if args.command == "drop-memories":
        return drop_memories(path, args.ids)
    if args.command == "renumber":
        return renumber(path)
    if args.command == "set-cases":
        return set_cases(path, args.cases)
    if args.command == "show":
        return show(path, args.cases, args.full)
    return check(path)


if __name__ == "__main__":
    sys.exit(main())
