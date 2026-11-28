"""Steps 3 and 5 of the fact check of the reply-quality evaluation: merge the outputs of the writers and the judges.

    python -B bench/chat/replies/fact_merge.py --work <work folder>

Reads work/write/out-NNN.json ([{"key", "reply"}, ...]) into work/replies.json and work/judge/out-NNN.json ([{"key",
"verdict"}, ...]) into work/verdicts.json, and lists what has to be redone, by key and file, never by text:

  missing    a key of an input file (in-NNN.json) that its output file does not answer (or the output file does not exist yet)
  extra      a key answered twice, answered in a file that did not ask for it, or an output file without an input file
  malformed  an output file that is not a JSON list of objects, an item without a usable key, a key that is not in the
             plan, a reply that is empty or over 200 characters, a verdict outside the letters of its kind (A, B or C for a
             fact item, d or n for a quiet one)

Answers with a problem are left out of the merged files, never fixed or guessed. Re-running after more outputs have arrived
adds them to what is already merged. Exit status 1 when anything is listed.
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

REPLY_MAX = 200
FACT_LETTERS = ("A", "B", "C")
QUIET_LETTERS = ("d", "n")


def reply_problem(value):
    """Why a reply is unusable, or None."""
    if not isinstance(value, str) or not value.strip():
        return "empty or not a string"
    if len(value) > REPLY_MAX:
        return "longer than %d characters" % REPLY_MAX
    return None


def verdict_problem(value, kind):
    """Why a verdict is unusable for an item of `kind` ("standing" or "quiet"), or None."""
    letters = FACT_LETTERS if kind == "standing" else QUIET_LETTERS
    return None if isinstance(value, str) and value in letters else "not one of %s" % "/".join(letters)


def merge_folder(folder, known, field, check):
    """(merged, problems) for the in-NNN.json / out-NNN.json pairs of `folder`.

    `known` is the set of valid keys, `field` the name of the answer in an item ("reply" or "verdict"), `check(key, answer)`
    gives a reason or None. problems is a list of (kind, key or file name, file name, reason) with kind missing, extra or
    malformed, in file order."""
    merged, problems = {}, []
    numbers = {number for number, _ in shared.numbered_files(folder, "in")}
    numbers |= {number for number, _ in shared.numbered_files(folder, "out")}
    for number in sorted(numbers):
        in_path, out_path = (os.path.join(folder, "%s-%03d.json" % (name, number)) for name in ("in", "out"))
        out_name = os.path.basename(out_path)
        asked = [item["key"] for item in shared.read_json(in_path)] if os.path.isfile(in_path) else None
        if not os.path.isfile(out_path):
            problems += [("missing", key, out_name, "no output file") for key in asked]
            continue
        try:
            answers = shared.read_json(out_path)
        except ValueError:
            answers = None
        if not isinstance(answers, list):
            problems.append(("malformed", out_name, out_name, "not a JSON list"))
            problems += [("missing", key, out_name, "unreadable output file") for key in asked or ()]
            continue
        counts = {}
        for item in answers:
            if isinstance(item, dict) and isinstance(item.get("key"), str):
                counts[item["key"]] = counts.get(item["key"], 0) + 1
        handled, twice = set(), set()
        for item in answers:
            if not isinstance(item, dict) or not isinstance(item.get("key"), str):
                problems.append(("malformed", out_name, out_name, "an item without a key"))
                continue
            key = item["key"]
            handled.add(key)
            if key not in known:
                problems.append(("malformed", key, out_name, "not in the plan"))
            elif counts[key] > 1:
                if key not in twice:
                    twice.add(key)
                    problems.append(("extra", key, out_name, "answered %d times" % counts[key]))
            elif asked is None or key not in asked:
                problems.append(("extra", key, out_name, "not asked in this file"))
            else:
                reason = check(key, item.get(field)) if field in item else "no %s" % field
                if reason:
                    problems.append(("malformed", key, out_name, reason))
                else:
                    merged[key] = item[field]
        problems += [("missing", key, out_name, "not answered") for key in asked or () if key not in handled]
    return merged, problems


def kind_of(plan, key):
    """"standing" or "quiet" for a key of the plan or a repeat key."""
    return plan["items"][plan["repeats"].get(key, key)]["type"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--work", required=True, help="the work folder made by fact_plan.py")
    args = parser.parse_args(argv)
    work = args.work
    plan = shared.read_json(os.path.join(work, "plan.json"))
    trouble = 0
    jobs = (("write", "replies.json", set(plan["items"]), "reply", lambda key, value: reply_problem(value)),
            ("judge", "verdicts.json", set(plan["items"]) | set(plan["repeats"]), "verdict",
             lambda key, value: verdict_problem(value, kind_of(plan, key))))
    for folder, name, known, field, check in jobs:
        path = os.path.join(work, name)
        merged, problems = merge_folder(os.path.join(work, folder), known, field, check)
        total = shared.read_json(path) if os.path.isfile(path) else {}
        total.update(merged)
        shared.write_json(path, dict(sorted(total.items())))
        counts = {kind: sum(1 for p in problems if p[0] == kind) for kind in ("missing", "extra", "malformed")}
        shared.emit("%s: %d in %s; missing %d, extra %d, malformed %d" % (folder, len(total), name, counts["missing"],
                                                                         counts["extra"], counts["malformed"]))
        for kind, key, file_name, reason in problems:
            shared.emit("  %s: %s (%s: %s)" % (kind, key, file_name, reason))
        trouble += len(problems)
    return 1 if trouble else 0


if __name__ == "__main__":
    sys.exit(main())
