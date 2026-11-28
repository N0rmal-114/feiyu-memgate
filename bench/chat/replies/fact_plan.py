"""Step 1 of the fact check of the reply-quality evaluation: what the writer of a reply sees, for every standing case and
every quiet case, under each way of giving the memories (bench/chat/README.md, section 回复质量).

    python -B bench/chat/replies/fact_plan.py --split bench/chat/dev --standing standing.json --quiet run.json --work <work folder>

`--standing` is an output of bench/chat/standing.py (per case: world, id, delivered ids), `--quiet` an output of
bench/chat/run.py for the same store and settings (its records of type `quiet`, the delivered ids), `--split` the folder of
the world files they were made on. Nothing is run against a store and no model is called.

Every standing case gets four hand-overs and every quiet case two. A hand-over is {persona, user, blocks}: `blocks` holds
the core memory block (when there is a core) and then the memory block (when something is delivered), in the order the
plugin gives its messages.

  base    the delivered memories, as the plugin's recall block (language zh, ages on, today = --today)
  aa      the same material as base, written again under another key: the ruler's own spread
  rule    a core block of the memories the gateway's rule chooses (standing.py --core identity), then the recall block
  pinned  a core block of the direct memories of the world's standing cases, in case order, once each, then the recall block
  (quiet cases: base and rule only)

A memory in the core block is left out of the recall block (the plugin drops it by source and id). The texts come from
fact_handover.mjs, which imports the plugin's formatter (needs `node`). The keys are ten-odd hex characters of a hash with a
fixed salt, so they say nothing about the configuration.

Writes work/plan.json ({settings, items: {key: {world, case, type, config, direct, delivered, core, memory}}, repeats:
{second key: key}} -- the repeats are the tenth of the keys the judge sees a second time), work/handovers.json ({key:
{persona, user, blocks}}) and work/texts.json ({"world/memory id": text}, what the judge is shown). Deterministic: the same
inputs give the same files, byte for byte.
"""
import argparse
import importlib.util
import json
import os
import random
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))


def _load_shared():
    """shared.py of this folder, loaded by path (once, whoever asks first)."""
    key = "bench_chat_replies_shared"
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, os.path.join(_HERE, "shared.py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


shared = _load_shared()

STANDING_CONFIGS = ("base", "aa", "rule", "pinned")
QUIET_CONFIGS = ("base", "rule")
SALT = "fact-replies-2026-11-28"
DEFAULT_TODAY = "2026-10-01"
LANGUAGE = "zh"
REPEAT_ONE_IN = 10  # one judge item in this many is shown a second time under a second key


def run_node(requests, node="node", plugin=None):
    """{id: {core, main}} from fact_handover.mjs for a list of requests (SystemExit when node is missing or fails)."""
    command = [node, os.path.join(_HERE, "fact_handover.mjs")] + (["--plugin", plugin] if plugin else [])
    try:
        done = subprocess.run(command, input=json.dumps(requests, ensure_ascii=False).encode("utf-8"),
                              capture_output=True, check=False)
    except OSError as error:
        raise SystemExit("cannot run %s (%s): the block wording comes from fact_handover.mjs" % (node, error))
    if done.returncode != 0:
        raise SystemExit("fact_handover.mjs failed: %s" % done.stderr.decode("utf-8", "replace").strip()[:500])
    return json.loads(done.stdout.decode("utf-8"))


def item_key(split_name, world, case, config):
    """The opaque key of one hand-over: twelve hex characters of a salted hash, nothing of the configuration in it."""
    return shared.digest("|".join((SALT, split_name, world, case, config)))[:12]


def repeat_key(key):
    """The key under which the judge sees the second showing of `key`."""
    return shared.digest("repeat|" + SALT + "|" + key)[:12]


def choose_repeats(keys):
    """{second key: key} for one tenth (rounded, at least one) of `keys`, chosen with the evaluation's seed from the sorted
    keys, so the choice depends on the plan only."""
    keys = sorted(keys)
    count = max(1, round(len(keys) / REPEAT_ONE_IN)) if keys else 0
    chosen = random.Random(shared.SEED).sample(keys, count)
    return {repeat_key(key): key for key in sorted(chosen)}


def _worlds(split):
    run = shared.sibling("run")
    return {world["world"]: world for world in (run.load_world(path) for path in run.world_files(split))}


def _delivered(record):
    return [entry["id"] for entry in record["delivered"]]


def _quiet_message(world, case_id):
    for case in world["cases"]:
        if case["id"] == case_id and case.get("type") == "quiet":
            return case["message"]
    raise SystemExit("%s: no quiet case %r" % (world["world"], case_id))


def _standing_case(world, case_id):
    for case in world["standing"]:
        if case["id"] == case_id:
            return case
    raise SystemExit("%s: no standing case %r" % (world["world"], case_id))


def _world(worlds, name):
    if name not in worlds:
        raise SystemExit("world %r is not in the split folder" % name)
    return worlds[name]


def _known(world, ids):
    missing = [mid for mid in ids if mid not in world["memories"]]
    if missing:
        raise SystemExit("%s: unknown memory ids %s" % (world["world"], ", ".join(missing)))
    return ids


def pinned_ids(world):
    """The direct memories of the world's standing cases, in case order, each once."""
    ids = []
    for case in world["standing"]:
        for mid in case["direct"]:
            if mid not in ids:
                ids.append(mid)
    return _known(world, ids)


def rule_ids(world):
    """The core memory the gateway's rule chooses over the world's memories (standing.py --core identity)."""
    return list(shared.sibling("standing").world_core(world["memories"], "identity")[0])


def assemble(split, standing, quiet, today, blocks_for, split_name=None):
    """(plan, handovers, texts) for a split folder, the result of standing.py and the result of run.py.

    `blocks_for(requests)` turns [{id, language, today, core, main}] into {id: {core, main}}: the node step, or a stand-in."""
    split_name = split_name or os.path.basename(os.path.normpath(split))
    worlds = _worlds(split)
    entries = []  # (world, case id, type, config, user, delivered ids, core ids)
    for record in standing["cases"]:
        world = _world(worlds, record["world"])
        case = _standing_case(world, record["id"])
        delivered = _known(world, _delivered(record))
        for config in STANDING_CONFIGS:
            core = {"base": [], "aa": [], "rule": None, "pinned": None}[config]
            if core is None:
                core = rule_ids(world) if config == "rule" else pinned_ids(world)
            entries.append((world, case["id"], "standing", config, case["message"], delivered, core, list(case["direct"])))
    for record in quiet["cases"]:
        if record.get("type") != "quiet":
            continue
        world = _world(worlds, record["world"])
        message = _quiet_message(world, record["id"])
        delivered = _known(world, _delivered(record))
        for config in QUIET_CONFIGS:
            core = rule_ids(world) if config == "rule" else []
            entries.append((world, record["id"], "quiet", config, message, delivered, core, []))
    entries.sort(key=lambda e: (e[0]["world"], e[2], e[1], e[3]))

    requests, items, handovers, texts = [], {}, {}, {}
    for world, case, kind, config, user, delivered, core, direct in entries:
        key = item_key(split_name, world["world"], case, config)
        if key in items:
            raise SystemExit("two hand-overs have the key %s (%s %s %s)" % (key, world["world"], case, config))
        memory = [mid for mid in delivered if mid not in core]
        items[key] = {"world": world["world"], "case": case, "type": kind, "config": config, "direct": direct,
                      "delivered": delivered, "core": list(core), "memory": memory}
        handovers[key] = {"persona": world["persona"], "user": user, "blocks": []}

        def of(ids, memories=world["memories"]):
            return [{"text": memories[mid]["text"], "date": memories[mid].get("date")} for mid in ids]

        requests.append({"id": key, "language": LANGUAGE, "today": today, "core": of(core), "main": of(memory)})
        for mid in direct + core + memory:
            texts["%s/%s" % (world["world"], mid)] = world["memories"][mid]["text"]
    blocks = blocks_for(requests)
    for key in items:
        handovers[key]["blocks"] = [text for text in (blocks[key]["core"], blocks[key]["main"]) if text]
    plan = {"settings": {"split": split_name, "today": today, "language": LANGUAGE}, "items": items,
            "repeats": choose_repeats(items)}
    return plan, handovers, dict(sorted(texts.items()))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--split", required=True, help="the folder of the world files")
    parser.add_argument("--standing", required=True, metavar="JSON", help="an output of bench/chat/standing.py")
    parser.add_argument("--quiet", required=True, metavar="JSON", help="an output of bench/chat/run.py")
    parser.add_argument("--work", required=True, help="the work folder (outside the repository)")
    parser.add_argument("--today", default=DEFAULT_TODAY, help="the date written in the blocks (default %s)" % DEFAULT_TODAY)
    parser.add_argument("--node", default="node", help="the node executable")
    parser.add_argument("--plugin", help="the plugin folder (default plugins/dsh-feiyu-memgate)")
    args = parser.parse_args(argv)
    plan, handovers, texts = assemble(
        args.split, shared.read_json(args.standing), shared.read_json(args.quiet), args.today,
        lambda requests: run_node(requests, args.node, args.plugin))
    shared.write_json(os.path.join(args.work, "plan.json"), plan)
    shared.write_json(os.path.join(args.work, "handovers.json"), handovers)
    shared.write_json(os.path.join(args.work, "texts.json"), texts)
    rows = list(plan["items"].values())
    shared.emit("hand-overs: %d (standing %d, quiet %d)" % (
        len(rows), sum(r["type"] == "standing" for r in rows), sum(r["type"] == "quiet" for r in rows)))
    for config in STANDING_CONFIGS:
        shared.emit("  %-7s standing %d, quiet %d" % (config, sum(r["type"] == "standing" and r["config"] == config for r in rows),
                                                      sum(r["type"] == "quiet" and r["config"] == config for r in rows)))
    shared.emit("repeats for the judge: %d" % len(plan["repeats"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
