"""Step 6 of the fact check of the reply-quality evaluation: score the verdicts.

    python -B bench/chat/replies/fact_score.py --work <work folder> [--out report.md]

Needs work/plan.json, work/replies.json and work/verdicts.json (fact_plan.py, fact_merge.py) and prints a Markdown report
(and writes it to --out): the share of A, B and C per configuration on the standing cases; each of aa, rule and pinned
against base (cases where it is A and base is not: gained; where base is A and it is not: lost; net; the exact two-sided
sign test on gained against lost; the same for B), also split by where the case's direct memory was (delivered by the
recall; not delivered but in the configuration's core block; neither); the quiet cases (share of d for base and rule, with
the same comparison); how often a repeated judge item got the same verdict; and the four criteria of
work/standing-2026-11-28/RULE-REPLIES.md, each computed from the numbers. It refuses (exit 1, with the list) while a reply
or a verdict of the plan is missing. Nothing is estimated and no model is called.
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

BASE = "base"
OTHERS = ("aa", "rule", "pinned")
PLACES = ("delivered", "core", "neither")
PLACE_NAMES = {"delivered": "direct memory delivered by the recall",
               "core": "not delivered, but in the core block", "neither": "neither"}
# the four criteria of RULE-REPLIES.md
MIN_NET_A = 6  # rule over base, A: net at least this many cases ...
MAX_P = 0.05  # ... and the sign test below this
MARGIN_OVER_AA = 4  # the net must beat |aa - base| by at least this many cases
MAX_D_RISE_POINTS = 5  # quiet cases: d may rise by at most this many percentage points


def missing(plan, replies, verdicts):
    """The keys the plan has but the files lack: a reply or a verdict of an item, a verdict of a repeat (or the reply it
    repeats). Sorted, each once."""
    lacking = {key for key in plan["items"] if key not in replies or key not in verdicts}
    for second, first in plan["repeats"].items():
        if second not in verdicts or first not in replies:
            lacking.add(second)
    return sorted(lacking)


def _compare(wins, base_wins, cases):
    """{gained, lost, net, p} over `cases`: a case is gained when the configuration has the verdict and base has not, lost
    in the opposite situation."""
    gained = sum(1 for case in cases if case in wins and case not in base_wins)
    lost = sum(1 for case in cases if case in base_wins and case not in wins)
    return {"gained": gained, "lost": lost, "net": gained - lost, "p": shared.sign_test(gained, lost)}


def compute(plan, verdicts):
    """All the numbers of the report from the plan and the verdicts (every item of the plan must have one)."""
    rows = {}  # (type, config) -> {case: (row, verdict)}
    for key, row in plan["items"].items():
        rows.setdefault((row["type"], row["config"]), {})[(row["world"], row["case"])] = (row, verdicts[key])

    def wins(kind, config, letter):
        return {case for case, (_, verdict) in rows.get((kind, config), {}).items() if verdict == letter}

    standing_cases = sorted(rows.get(("standing", BASE), {}))
    out = {"standing": {}, "versus": {}, "split": {}, "quiet": {}}
    for config in (BASE,) + OTHERS:
        counts = {letter: len(wins("standing", config, letter)) for letter in "ABC"}
        out["standing"][config] = {"n": len(rows.get(("standing", config), {})), **counts}
    for config in OTHERS:
        out["versus"][config] = {letter: _compare(wins("standing", config, letter), wins("standing", BASE, letter),
                                                   standing_cases) for letter in "AB"}
        where = {place: [] for place in PLACES}
        for case, (row, _) in rows.get(("standing", config), {}).items():
            if set(row["direct"]) & set(row["delivered"]):
                where["delivered"].append(case)
            elif set(row["direct"]) & set(row["core"]):
                where["core"].append(case)
            else:
                where["neither"].append(case)
        out["split"][config] = {place: {"n": len(cases), **{letter: _compare(wins("standing", config, letter),
                                                                             wins("standing", BASE, letter), cases)
                                                            for letter in "AB"}} for place, cases in where.items()}
    for config in (BASE, "rule"):
        out["quiet"][config] = {"n": len(rows.get(("quiet", config), {})), "d": len(wins("quiet", config, "d"))}
    quiet_cases = sorted(rows.get(("quiet", BASE), {}))
    out["quiet_versus"] = _compare(wins("quiet", "rule", "d"), wins("quiet", BASE, "d"), quiet_cases)
    same = sum(1 for second, first in plan["repeats"].items() if verdicts[second] == verdicts[first])
    out["repeat"] = {"pairs": len(plan["repeats"]), "same": same}
    out["criteria"] = _criteria(out)
    out["all_hold"] = all(c["holds"] for c in out["criteria"])
    return out


def _criteria(numbers):
    rule_a = numbers["versus"]["rule"]["A"]
    aa_a = numbers["versus"]["aa"]["A"]
    rule_n = numbers["standing"]["rule"]
    base_n = numbers["standing"][BASE]
    quiet_base, quiet_rule = numbers["quiet"][BASE], numbers["quiet"]["rule"]
    first = rule_a["net"] >= MIN_NET_A and rule_a["p"] < MAX_P
    third = rule_a["net"] - abs(aa_a["net"]) >= MARGIN_OVER_AA
    second = rule_n["B"] <= base_n["B"]
    # in whole cases: (rule d - base d) / n <= 5 points, without a rounding error at the edge
    rise = quiet_rule["d"] - quiet_base["d"]
    fourth = quiet_base["n"] > 0 and quiet_rule["n"] == quiet_base["n"] and rise * 100 <= MAX_D_RISE_POINTS * quiet_base["n"]
    points = 100.0 * rise / quiet_base["n"] if quiet_base["n"] else 0.0
    return [
        {"holds": first, "text": "A: rule over base nets %+d cases (need at least %d), sign test p = %.4f (need below %.2f)" % (
            rule_a["net"], MIN_NET_A, rule_a["p"], MAX_P)},
        {"holds": second, "text": "B: rule has %d (%.1f%%), base has %d (%.1f%%) (rule must not be higher)" % (
            rule_n["B"], _share(rule_n["B"], rule_n["n"]), base_n["B"], _share(base_n["B"], base_n["n"]))},
        {"holds": third, "text": "net %+d against the ruler's own spread |aa - base| = %d: difference %d (need at least %d)" % (
            rule_a["net"], abs(aa_a["net"]), rule_a["net"] - abs(aa_a["net"]), MARGIN_OVER_AA)},
        {"holds": fourth, "text": "quiet cases: d rises %+.1f points, from %d to %d of %d (at most %d points)" % (
            points, quiet_base["d"], quiet_rule["d"], quiet_base["n"], MAX_D_RISE_POINTS)},
    ]


def _share(count, total):
    return 100.0 * count / total if total else 0.0


def _cell(entry):
    return "%d | %d | %+d | %.4f" % (entry["gained"], entry["lost"], entry["net"], entry["p"])


def report_lines(numbers):
    """The Markdown report as a list of lines."""
    lines = ["# Fact check of the replies", ""]
    lines += ["## Standing cases: share of each verdict", "",
              "| configuration | n | A | B | C |", "|---|---|---|---|---|"]
    for config, row in numbers["standing"].items():
        cells = ["%d (%.1f%%)" % (row[letter], _share(row[letter], row["n"])) for letter in "ABC"]
        lines.append("| %s | %d | %s |" % (config, row["n"], " | ".join(cells)))
    lines += ["", "## Against base (standing cases)", "",
              "| configuration | A gained | A lost | A net | A p | B gained | B lost | B net | B p |",
              "|---|---|---|---|---|---|---|---|---|"]
    for config in OTHERS:
        lines.append("| %s | %s | %s |" % (config, _cell(numbers["versus"][config]["A"]), _cell(numbers["versus"][config]["B"])))
    lines += ["", "## Against base, by where the direct memory was", "",
              "| configuration | where | n | A gained | A lost | A net | A p | B gained | B lost | B net | B p |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
    for config in OTHERS:
        for place in PLACES:
            entry = numbers["split"][config][place]
            lines.append("| %s | %s | %d | %s | %s |" % (config, PLACE_NAMES[place], entry["n"], _cell(entry["A"]),
                                                         _cell(entry["B"])))
    lines += ["", "## Quiet cases: replies that state a detail from a memory (d)", "",
              "| configuration | n | d |", "|---|---|---|"]
    for config, row in numbers["quiet"].items():
        lines.append("| %s | %d | %d (%.1f%%) |" % (config, row["n"], row["d"], _share(row["d"], row["n"])))
    q = numbers["quiet_versus"]
    lines += ["", "rule against base: gained %d, lost %d, net %+d, sign test p = %.4f" % (q["gained"], q["lost"], q["net"],
                                                                                          q["p"])]
    repeat = numbers["repeat"]
    lines += ["", "## Repeat check", "",
              "Judge items shown twice: %d; same verdict both times: %d (%.1f%%)." % (
                  repeat["pairs"], repeat["same"], _share(repeat["same"], repeat["pairs"])),
              "", "## Criteria (RULE-REPLIES.md)", ""]
    for number, criterion in enumerate(numbers["criteria"], 1):
        lines.append("%d. %s -- %s" % (number, criterion["text"], "holds" if criterion["holds"] else "does not hold"))
    lines += ["", "All four criteria %s." % ("hold" if numbers["all_hold"] else "do not all hold")]
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--work", required=True, help="the work folder")
    parser.add_argument("--out", metavar="MD", help="also write the report here")
    args = parser.parse_args(argv)
    work = args.work
    plan = shared.read_json(os.path.join(work, "plan.json"))
    replies = shared.read_json(os.path.join(work, "replies.json")) if os.path.isfile(os.path.join(work, "replies.json")) else {}
    path = os.path.join(work, "verdicts.json")
    verdicts = shared.read_json(path) if os.path.isfile(path) else {}
    lacking = missing(plan, replies, verdicts)
    if lacking:
        shared.emit("not scored: %d keys lack a reply or a verdict" % len(lacking))
        for key in lacking:
            shared.emit("  " + key)
        return 1
    text = "\n".join(report_lines(compute(plan, verdicts)))
    shared.emit(text)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
