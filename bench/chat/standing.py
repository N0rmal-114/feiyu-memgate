"""Measure the standing cases of the chat test set (bench/chat/README.md): the long-lived facts a remark should bring
back although it does not look like them.

    python -B bench/chat/standing.py --split bench/chat/dev --backend sqlite
    python -B bench/chat/standing.py --split bench/chat/dev --backend hybrid --model bge-m3 --out standing.json
    python -B bench/chat/standing.py --split bench/chat/dev --backend hybrid --model bge-m3 --core identity

For every world file in the split folder: a fresh temporary store, the 60 memories written once through the real
gateway in process (run.Session), then every case of the world's `standing` list is looked up the way run.py looks
up a remark: query variant v0 (the message alone), the given --profile (default broad), --limit (default 8), the
gateway's own recall stages with `linked`. Nothing of run.py's store, write or lookup code is re-implemented
here. A world without a `standing` list is an error that names the file.

One record per case: the world and case id, the delivered ids with scores, `in_front` (the delivered ids; with
`--core identity` the core memories not already delivered follow them), `direct_hit` (1 when one of the direct memories is in front), `items`
(how many ids are in front), `noise` (those in front that are neither direct nor also_ok nor in the cluster of a
direct memory), and the rank and score of every direct memory in the store's own unthresholded ranking of the
query (null when the store does not return it). The summary, over all cases and per world: the number of cases
`n`, the mean of `direct_hit`, `items` and `noise`. Memory texts are not printed or stored.

`--core identity` adds the core memory (feiyu_memgate.standing.select.choose: kind "identity", about the owner, at
most 120 characters each, 800 in all, no owner marks) of the world's memories to every case: `in_front` becomes the
delivered ids followed by the core ids not already delivered, `direct_hit` is judged on that list, `items` and
`noise` still count the delivered ids only. The record gains `core` (the ids) and `core_characters`, the summary
the mean `core_items` and `core_characters` per world. `--core none` (the default) changes nothing.

Deterministic: no clock and no randomness reach the output (run.py's counted ids), so the same input gives the
same file.
"""
import argparse
import importlib.util
import os
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))


def _sibling(name):
    """A module of this folder under the name bench_chat_<name>. Not a plain import: other benchmark folders
    have a run.py of their own, and a shared module name would make one replace the other in one process."""
    key = "bench_chat_" + name
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, os.path.join(_HERE, name + ".py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


run = _sibling("run")
from feiyu_memgate.standing.select import choose  # noqa: E402 - run.py has put the source folder on sys.path

CORE_MODES = ("none", "identity")
CORE_OWNER = "owner"
CORE_STORE = "private"

DEFAULT_PROFILE = "broad"
DEFAULT_LIMIT = 8


# ------------------------------------------------------------------ scoring

def related_ids(memories, direct):
    """The ids that belong with the direct memories: the direct ones themselves and every memory that shares a
    cluster with one of them (a filler has no cluster, so it brings only itself)."""
    clusters = {memories.get(mid, {}).get("cluster") for mid in direct} - {None}
    return set(direct) | {mid for mid, memory in memories.items() if memory.get("cluster") in clusters}


def score_case(in_front, direct, also_ok, related):
    """The numbers of one case; `related` is related_ids() of its direct memories."""
    front = list(dict.fromkeys(in_front))
    wanted = set(direct)
    fine = wanted | set(also_ok) | set(related)
    return {"in_front": front, "direct_hit": 1 if any(mid in wanted for mid in front) else 0, "items": len(front),
            "noise": sum(1 for mid in front if mid not in fine)}


def _mean(values):
    return round(sum(values) / len(values), 4) if values else None


def _group(records):
    numbers = {"n": len(records), "direct_hit": _mean([r["direct_hit"] for r in records]),
               "items": _mean([r["items"] for r in records]), "noise": _mean([r["noise"] for r in records])}
    if any("core" in r for r in records):
        numbers["core_items"] = _mean([len(r["core"]) for r in records])
        numbers["core_characters"] = _mean([r["core_characters"] for r in records])
    return numbers


def summarize(records):
    """{"all": numbers, "worlds": {world: numbers}} with n, direct_hit, items and noise (and core_items and
    core_characters when the records have a core); a mean over no case is null."""
    worlds = list(dict.fromkeys(r["world"] for r in records))
    return {"all": _group(records), "worlds": {w: _group([r for r in records if r["world"] == w]) for w in worlds}}


# ------------------------------------------------------------------ the core

def world_core(memories, mode):
    """(ids, characters) of the core memory of a world's memories, or None for mode "none".

    "identity" is the gateway's rule on the records a store would give: each memory with its kind (when it has
    one) as its only field, owner "owner", no marks, the default budget and item length."""
    if mode == "none":
        return None
    records = [(CORE_STORE, {"ref": mid, "text": memory["text"], "date": memory.get("date"),
                             "fields": {"kind": memory["kind"]} if memory.get("kind") else {}})
               for mid, memory in memories.items()]
    chosen, _ = choose(records, [], CORE_OWNER, rule="identity")  # the rule is off by default: ask for it
    ids = [ref for _, ref in chosen]
    return ids, sum(len(memories[mid]["text"]) for mid in ids)


# ------------------------------------------------------------------ one world

def standing_record(session, case, settings, core=None):
    """One standing case looked up like a remark of run.py (message alone, the settings' profile and limit).
    `core` is world_core() of the world: its ids join `in_front` after the delivered ones."""
    direct, also_ok = list(case["direct"]), list(case.get("also_ok") or [])
    remark = {"id": case["id"], "type": "remark-assoc", "message": case["message"], "history": [], "direct": direct,
              "chain": [], "also_ok": also_ok}
    found = run.run_case(session, remark, dict(settings, ranks=True))
    related = related_ids(session.memories, direct)
    scored = score_case(found["final"], direct, also_ok, related)
    record = {"world": found["world"], "id": found["id"], "profile": found["profile"], "queries": found["queries"],
              "delivered": found["delivered"], "in_front": scored["in_front"], "direct_hit": scored["direct_hit"],
              "items": scored["items"], "noise": scored["noise"], "labels": {"direct": direct, "also_ok": also_ok},
              "ranks": {mid: found["ranks"][mid] for mid in direct}}
    if core is not None:
        ids, characters = core
        in_front = scored["in_front"] + [mid for mid in ids if mid not in scored["in_front"]]
        # items and noise stay those of the delivered ids; only what is in front, and so the hit, widens
        record["in_front"] = in_front
        record["direct_hit"] = score_case(in_front, direct, also_ok, related)["direct_hit"]
        record["core"] = list(ids)
        record["core_characters"] = characters
    return record


def run_standing(split, backend, url, model, profile=DEFAULT_PROFILE, limit=DEFAULT_LIMIT, core="none"):
    """{"settings", "cases", "summary"} for every world of the split folder; each world is written once.
    `core` is "none" or "identity" (see the top of this file)."""
    if core not in CORE_MODES:
        raise SystemExit("core must be one of %s" % ", ".join(CORE_MODES))
    settings = run.check_settings(run.merged_settings({"profile": profile, "limit": limit}), backend)
    worlds = []
    for path in run.world_files(split):
        world = run.load_world(path)
        if not isinstance(world.get("standing"), list):
            raise SystemExit("%s: the world has no 'standing' list" % os.path.basename(path))
        worlds.append(world)
    cases = []
    for world in worlds:
        with tempfile.TemporaryDirectory(prefix="chat-standing-", ignore_cleanup_errors=True) as directory:
            session = run.Session(world, backend, url, model, directory)
            try:
                in_core = world_core(world["memories"], core)
                for case in world["standing"]:
                    cases.append(standing_record(session, case, settings, in_core))
            finally:
                session.close()
    shown = {name: settings[name] for name in ("profile", "limit", "query", "linked")}
    shown.update(backend=backend, split=os.path.basename(os.path.normpath(split)))
    if backend != "sqlite":
        shown.update(model=model, url=url)
    if core != "none":
        shown.update(core=core)
    return {"settings": shown, "cases": cases, "summary": summarize(cases)}


# ------------------------------------------------------------------ output

def _cell(name, value):
    if value is None:
        return "-"
    if name == "direct_hit":
        return "%.1f" % (value * 100)
    return "%.1f" % value if name == "core_characters" else "%.2f" % value


def format_table(summary):
    """A Markdown table: direct_hit in percent, items and noise per case (and the mean core items and characters
    when the summary has them)."""
    columns = ["direct_hit", "items", "noise"] + (["core_items", "core_characters"] if "core_items" in summary["all"]
                                                  else [])
    heads = ["scope", "n"] + [{"core_characters": "core_chars"}.get(name, name) for name in columns]
    lines = ["| " + " | ".join(heads) + " |", "|" + "---|" * len(heads)]
    rows = [("all", summary["all"])] + list(summary["worlds"].items())
    for scope, numbers in rows:
        lines.append("| " + " | ".join([scope, str(numbers["n"])] + [_cell(name, numbers[name]) for name in columns])
                     + " |")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    run.add_store_arguments(parser)
    parser.add_argument("--profile", choices=("broad", "precise"), default=DEFAULT_PROFILE,
                        help="the gateway's recall profile (default broad)")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="results asked for per lookup (default 8)")
    parser.add_argument("--core", choices=CORE_MODES, default="none",
                        help="put the core memory in front too: none (default) or identity (the rule of the gateway)")
    parser.add_argument("--out", metavar="JSON", help="write settings, per-case records and summary here")
    args = parser.parse_args(argv)
    try:
        result = run_standing(args.split, args.backend, args.url, args.model, args.profile, args.limit, args.core)
    except run.RunError as error:
        raise SystemExit("run stopped: %s" % error)
    if args.out:
        run.write_json(args.out, result)
    run.say(format_table(result["summary"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
