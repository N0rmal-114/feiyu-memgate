"""Authoring helper for the labels and the standing cases of a chat world (bench/chat/README.md).

    python -B bench/chat/standing_tool.py show <world.json>
    python -B bench/chat/standing_tool.py set-cases <world.json> <cases.json>
    python -B bench/chat/standing_tool.py set-labels <world.json> <labels.json>
    python -B bench/chat/standing_tool.py agree <world.json> <labels.json>

`show` prints what an author needs: the persona, every cluster with its key, entity and terms and its memories
(id, role, date, text), then the fillers. It leaves out the world's cases, sessions and standing cases and the
labels (`kind`, `event_date`) of the memories, so that nobody copies them.

`set-cases` puts a JSON list of six cases into the world under `standing` (replacing a list that is there).
`set-labels` takes a JSON object with every memory id of the world as a key, each value an object that may hold
`kind` and/or `event_date` ({} writes none): it first removes the labels the memories have, then writes these.
Both write the file back in its own style (the writer of sessions_tool.py), run the validator and print the
problems; the exit status is 1 when there are any and the file is written either way, so the author can fix
and run again. A file that is written again with the content it has is byte-identical.

`agree` compares the labels in the world file with another labels file (same shape as for set-labels) and prints
one line of counts: memories, same `kind` (both absent counts as the same), both with a kind and the same, and
how many memories of the file have each kind. It writes nothing and prints no memory text.

Exit status 2: the command line or an input file is wrong (nothing is written then).
"""
import importlib.util
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
LABEL_KEYS = ("kind", "event_date")


def _sibling(name):
    """A module of this folder under the name bench_chat_<name>, shared with the other scripts."""
    key = "bench_chat_" + name
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, os.path.join(_HERE, name + ".py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


sessions_tool = _sibling("sessions_tool")
emit = sessions_tool.emit
load = sessions_tool.load
write_world = sessions_tool.write_world
show = sessions_tool.show  # prints persona, clusters, memories and fillers only: never a label or a case


def _validator():
    """validate.py next to this file, loaded by path (bench/external has a module of that name too)."""
    spec = importlib.util.spec_from_file_location("bench_chat_validate_for_standing", os.path.join(_HERE, "validate.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _report(path, world, summary):
    """Run the validator on the written file, print its problems and the summary line; the exit status."""
    problems = _validator().problems_of(path)
    for line in problems:
        emit(line)
    emit("%s: %s, %d problem(s)" % (world.get("world", os.path.basename(path)), summary, len(problems)))
    return 1 if problems else 0


def set_cases(path, cases_path):
    world = load(path)
    cases = load(cases_path)
    if not isinstance(cases, list):
        emit("%s: the file must hold a JSON list of standing cases" % os.path.basename(cases_path))
        return 2
    world.pop("standing", None)
    world["standing"] = cases  # last, after cases and sessions
    write_world(path, world)
    return _report(path, world, "%d standing cases" % len(cases))


def read_labels(labels_path, world):
    """(labels, None) for a labels file that fits the world, else (None, the message to print)."""
    name = os.path.basename(labels_path)
    labels = load(labels_path)
    if not isinstance(labels, dict):
        return None, "%s: the file must hold a JSON object of labels" % name
    ids = set(world.get("memories", {}))
    missing, extra = sorted(ids - set(labels)), sorted(set(labels) - ids)
    if missing or extra:
        parts = []
        if missing:
            parts.append("missing %d (%s)" % (len(missing), ", ".join(missing[:5]) + (", ..." if len(missing) > 5 else "")))
        if extra:
            parts.append("unknown %d (%s)" % (len(extra), ", ".join(extra[:5]) + (", ..." if len(extra) > 5 else "")))
        return None, "%s: every memory id of the world and no other must be a key: %s" % (name, "; ".join(parts))
    for mid in sorted(labels):
        value = labels[mid]
        if not isinstance(value, dict) or set(value) - set(LABEL_KEYS):
            return None, "%s: %s must be an object that holds %s" % (name, mid, " and/or ".join(LABEL_KEYS))
    return labels, None


def set_labels(path, labels_path):
    world = load(path)
    labels, message = read_labels(labels_path, world)
    if message:
        emit(message)
        return 2
    for mid, memory in world["memories"].items():
        for key in LABEL_KEYS:
            memory.pop(key, None)
        for key in LABEL_KEYS:  # always kind first, then event_date, after the memory's own keys
            if key in labels[mid]:
                memory[key] = labels[mid][key]
    write_world(path, world)
    memories = world["memories"].values()
    return _report(path, world, "%d memories, %d with kind, %d with event_date" % (
        len(memories), sum("kind" in m for m in memories), sum("event_date" in m for m in memories)))


def agree(path, labels_path):
    world = load(path)
    labels, message = read_labels(labels_path, world)
    if message:
        emit(message)
        return 2
    kinds = _validator().KINDS
    same = both = 0
    counts = dict.fromkeys(kinds, 0)
    counts["none"] = 0
    other = 0
    for mid, memory in world["memories"].items():
        mine, theirs = memory.get("kind"), labels[mid].get("kind")
        same += mine == theirs
        both += mine is not None and mine == theirs
        if mine is None:
            counts["none"] += 1
        elif mine in counts:
            counts[mine] += 1
        else:
            other += 1
    if other:
        counts["other"] = other
    emit("%s: %d memories, same kind %d, both with kind and same %d, file kinds: %s" % (
        world.get("world", os.path.basename(path)), len(world["memories"]), same, both,
        ", ".join("%s %d" % item for item in counts.items())))
    return 0


USAGE = ("usage: standing_tool.py show <world.json> | set-cases <world.json> <cases.json> | "
         "set-labels <world.json> <labels.json> | agree <world.json> <labels.json>")


def main(arguments):
    if len(arguments) == 2 and arguments[0] == "show":
        return show(arguments[1])
    if len(arguments) == 3 and arguments[0] in ("set-cases", "set-labels", "agree"):
        return {"set-cases": set_cases, "set-labels": set_labels, "agree": agree}[arguments[0]](
            arguments[1], arguments[2])
    emit(USAGE)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
