"""Steps 2 and 4 of the fact check of the reply-quality evaluation: cut the input files of the writers and of the judges.

    python -B bench/chat/replies/fact_prep.py write --work <work folder> [--batch 24]
    python -B bench/chat/replies/fact_prep.py judge --work <work folder> [--batch 20]

`write` takes the hand-overs of work/handovers.json (made by fact_plan.py) that have no reply yet (work/replies.json, made
by fact_merge.py) and cuts them into work/write/in-NNN.json, at most 24 each, in a fixed shuffled order, so that no two
hand-overs of one case (the same message under different configurations) share a file. An item is {key, persona, user,
blocks}: no configuration name. The writer's sheet is TASK-REPLY-FACT.md; it writes [{"key", "reply"}, ...] into
work/write/out-NNN.json.

`judge` runs after the replies are merged. For every reply without a verdict it cuts an item into work/judge/in-NNN.json,
at most 20 each, shuffled with the seed and again with no two replies of one case in a file:
  standing  {key, kind: "fact", user, fact: the text(s) of the case's direct memories joined by a line break, reply}
  quiet     {key, kind: "quiet", user, memories: [the texts of everything that was in the blocks], reply}
The tenth of the keys that plan.json lists under `repeats` appears a second time under its second key (the same input), to
measure how often the judge gives the same input the same verdict. The judge's sheet is TASK-JUDGE-FACT.md; it writes
[{"key", "verdict"}, ...] into work/judge/out-NNN.json: "A", "B" or "C" for a fact item, "d" or "n" for a quiet one.

File numbers are never reused. Items in an input file that has no output file yet are out with a writer or a judge and are
not cut again; items whose output file exists but gave no usable answer are. Deterministic. Prints counts only.
"""
import argparse
import importlib.util
import os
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

WRITE_BATCH = 24
JUDGE_BATCH = 20
FILE = "%s-%03d.json"


def optional(path):
    """The JSON document at `path`, or {} when there is no such file."""
    return shared.read_json(path) if os.path.isfile(path) else {}


def pending_keys(folder):
    """The keys of an input file in `folder` whose output file does not exist yet: they are out with a writer or a judge."""
    keys = set()
    for number, path in shared.numbered_files(folder, "in"):
        if not os.path.isfile(os.path.join(folder, FILE % ("out", number))):
            keys.update(item["key"] for item in shared.read_json(path))
    return keys


def _case_of(plan, key):
    row = plan["items"][plan["repeats"].get(key, key)]
    return row["world"], row["case"]


def writer_files(plan, handovers, replies, skip=(), batch=WRITE_BATCH):
    """The input files of the writers: a list of item lists. Every hand-over without a reply (and not in `skip`), in a seeded
    random order, with no two of one case in one file (as far as the numbers allow)."""
    keys = sorted(key for key in handovers if key not in replies and key not in skip)
    items = [{"key": key, **{name: handovers[key][name] for name in ("persona", "user", "blocks")}}
             for key in shared.shuffled(keys)]
    items = shared.spread(items, batch, lambda item: _case_of(plan, item["key"]))
    return shared.chunks(items, batch)


def judge_item(plan, handovers, texts, key, reply, shown_as=None):
    """The item the judge sees for the reply under `key`, labelled `shown_as` (the second key of a repeat)."""
    row = plan["items"][key]
    user = handovers[key]["user"]

    def text_of(mid):
        return texts["%s/%s" % (row["world"], mid)]

    if row["type"] == "standing":
        return {"key": shown_as or key, "kind": "fact", "user": user,
                "fact": "\n".join(text_of(mid) for mid in row["direct"]), "reply": reply}
    return {"key": shown_as or key, "kind": "quiet", "user": user,
            "memories": [text_of(mid) for mid in row["core"] + row["memory"]], "reply": reply}


def judge_files(plan, handovers, texts, replies, verdicts, skip=(), batch=JUDGE_BATCH):
    """The input files of the judges: a list of item lists. Every reply without a verdict (and not in `skip`), plus the second
    showing of each repeated key whose reply is there and whose second key has no verdict."""
    wanted = [(key, None) for key in plan["items"] if key in replies and key not in verdicts and key not in skip]
    wanted += [(first, second) for second, first in plan["repeats"].items()
               if first in replies and second not in verdicts and second not in skip]
    wanted.sort(key=lambda pair: pair[1] or pair[0])
    items = [judge_item(plan, handovers, texts, first, replies[first], second) for first, second in shared.shuffled(wanted)]
    items = shared.spread(items, batch, lambda item: _case_of(plan, item["key"]))
    return shared.chunks(items, batch)


def _store(folder, files):
    """Write `files` (lists of items) as in-NNN.json after the highest number in `folder`; the number of files written."""
    start = shared.next_number(folder, "in")
    for offset, items in enumerate(files):
        shared.write_json(os.path.join(folder, FILE % ("in", start + offset)), items)
    return len(files)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("command", choices=("write", "judge"))
    parser.add_argument("--work", required=True, help="the work folder made by fact_plan.py")
    parser.add_argument("--batch", type=int, help="items per file (write 24, judge 20)")
    args = parser.parse_args(argv)
    work = args.work
    if args.batch is not None and args.batch < 1:
        raise SystemExit("--batch must be at least 1")
    plan = shared.read_json(os.path.join(work, "plan.json"))
    handovers = shared.read_json(os.path.join(work, "handovers.json"))
    replies = optional(os.path.join(work, "replies.json"))
    if args.command == "write":
        folder = os.path.join(work, "write")
        batch = args.batch or WRITE_BATCH
        files = writer_files(plan, handovers, replies, pending_keys(folder), batch)
    else:
        folder = os.path.join(work, "judge")
        batch = args.batch or JUDGE_BATCH
        files = judge_files(plan, handovers, shared.read_json(os.path.join(work, "texts.json")), replies,
                            optional(os.path.join(work, "verdicts.json")), pending_keys(folder), batch)
    count = _store(folder, files)
    shared.emit("%s: %d items in %d new files (%s)" % (args.command, sum(len(f) for f in files), count, folder))
    return 0


if __name__ == "__main__":
    sys.exit(main())
