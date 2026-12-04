"""Authoring helper for the `updates`, the `dated` sentences and the `partials` of a chat world (bench/chat/README.md).

    python -B bench/chat/time_tool.py show <world.json>
    python -B bench/chat/time_tool.py set-updates <world.json> <updates.json>
    python -B bench/chat/time_tool.py set-dated <world.json> <dated.json>
    python -B bench/chat/time_tool.py set-partials <world.json> <partials.json>
    python -B bench/chat/time_tool.py ranges <world.json> <START> <END>

`show` prints what an author needs: the persona, every cluster with its key, entity and terms and its memories
(id, role, day, weekday, text), the memories that belong to no cluster, then one timeline (day, weekday, memory,
cluster or `-`, oldest first). When the world has `updates`, a last-but-one line names only the ids of the memories
they use as `old` (`memories already used by updates: m07, m12`), so that an author of `partials` knows which
memories are taken; the last line gives the earliest and the latest day. A memory's day is its `event_date` when it
has one, else its `date`. It leaves out the cases, sessions, standing cases, the labels (`kind`) and any `updates`,
`dated` or `partials` the world already has, so that nobody copies them.

`set-updates`, `set-dated` and `set-partials` put a JSON list into the world under that key (replacing a list that is there, the
key placed last, every other byte of the file unchanged), then run the checks of the whole file: the problems are
printed and the exit status is 1 when there are any (the file is written either way), else one line is printed.

`ranges` prints the id, day and text of every memory whose day lies between START and END (both included, dates
as YYYY-MM-DD), or one line saying that there is none.

Exit status 2: the command line, a date or an input file is wrong (nothing is written then).
"""
import datetime
import importlib.util
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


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


def _validator():
    """validate.py next to this file, loaded by path (bench/external has a module of that name too)."""
    spec = importlib.util.spec_from_file_location("bench_chat_validate_for_time", os.path.join(_HERE, "validate.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def weekday(day):
    """周一 to 周日 for a date or a YYYY-MM-DD string."""
    if isinstance(day, str):
        day = datetime.date.fromisoformat(day)
    return WEEKDAYS[day.weekday()]


def days_of(world):
    """{memory id: its day as a datetime.date} for the memories that have a real day."""
    validate = _validator()
    found = {mid: validate.memory_day(memory) for mid, memory in world.get("memories", {}).items()}
    return {mid: day for mid, day in found.items() if day}


def show(path):
    world = load(path)
    memories = world.get("memories", {})
    days = days_of(world)

    def line(mid):
        day = days.get(mid)
        return "%s  %-7s %s %s  %s" % (mid, memories[mid].get("role"), day.isoformat() if day else "?",
                                       weekday(day) if day else "?", memories[mid].get("text"))

    emit("world: %s" % world.get("world"))
    emit("persona: %s" % world.get("persona"))
    for cid, cluster in world.get("clusters", {}).items():
        emit("")
        emit("%s  entity: %s  terms: %s" % (cid, cluster.get("entity"), ", ".join(cluster.get("terms", []))))
        for mid in sorted(memories):
            if memories[mid].get("cluster") == cid:
                emit("  " + line(mid))
    emit("")
    emit("no cluster")
    for mid in sorted(memories):
        if memories[mid].get("cluster") not in world.get("clusters", {}):
            emit("  " + line(mid))
    emit("")
    emit("timeline")
    ordered = sorted(days, key=lambda mid: (days[mid], mid))
    for mid in ordered:
        emit("%s %s %s %s" % (days[mid].isoformat(), weekday(days[mid]), mid, memories[mid].get("cluster") or "-"))
    updates = world.get("updates")
    if isinstance(updates, list):
        taken = sorted({e["old"] for e in updates if isinstance(e, dict) and isinstance(e.get("old"), str)})
        emit("memories already used by updates: %s" % ", ".join(taken))
    if ordered:
        emit("earliest %s  latest %s" % (days[ordered[0]].isoformat(), days[ordered[-1]].isoformat()))
    else:
        emit("earliest -  latest -")
    return 0


def _set(path, list_path, key):
    world = load(path)
    given = load(list_path)
    if not isinstance(given, list):
        emit("%s: the file must hold a JSON list of %s" % (os.path.basename(list_path), key))
        return 2
    world.pop(key, None)
    world[key] = given  # last, after everything the file already has
    write_world(path, world)
    problems = _validator().problems_of(path)
    for text in problems:
        emit(text)
    emit("%s: %d %s, %d problem(s)" % (world.get("world", os.path.basename(path)), len(given), key, len(problems)))
    return 1 if problems else 0


def set_updates(path, list_path):
    return _set(path, list_path, "updates")


def set_dated(path, list_path):
    return _set(path, list_path, "dated")


def set_partials(path, list_path):
    return _set(path, list_path, "partials")


def ranges(path, start, end):
    validate = _validator()
    if not validate._is_date(start) or not validate._is_date(end):
        emit("START and END must be real dates, YYYY-MM-DD")
        return 2
    first, last = datetime.date.fromisoformat(start), datetime.date.fromisoformat(end)
    if first > last:
        emit("START is after END")
        return 2
    world = load(path)
    days = days_of(world)
    found = [mid for mid in sorted(days, key=lambda m: (days[m], m)) if first <= days[mid] <= last]
    if not found:
        emit("no memory in %s to %s" % (start, end))
        return 0
    for mid in found:
        emit("%s  %s  %s" % (mid, days[mid].isoformat(), world["memories"][mid].get("text")))
    return 0


USAGE = ("usage: time_tool.py show <world.json> | set-updates <world.json> <updates.json> | "
         "set-dated <world.json> <dated.json> | set-partials <world.json> <partials.json> | "
         "ranges <world.json> <START> <END>")


def main(arguments):
    if len(arguments) == 2 and arguments[0] == "show":
        return show(arguments[1])
    if len(arguments) == 3 and arguments[0] in ("set-updates", "set-dated", "set-partials"):
        setter = {"set-updates": set_updates, "set-dated": set_dated, "set-partials": set_partials}[arguments[0]]
        return setter(arguments[1], arguments[2])
    if len(arguments) == 4 and arguments[0] == "ranges":
        return ranges(arguments[1], arguments[2], arguments[3])
    emit(USAGE)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
