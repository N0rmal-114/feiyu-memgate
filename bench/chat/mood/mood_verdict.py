"""RULE-MOOD.md applied to a report file of mood_lab.py. Prints numbers only.

    python -B mood_verdict.py <report.json> <first-rule points, 15 on dev and 10 on held-out> [all]
"""
import json
import sys


def main(path, points, show_all=False):
    points = float(points)
    with open(path, encoding="utf-8") as handle:
        table = json.load(handle)["table"]
    for label, rows in table.items():
        sibling = label.replace("-nocues", "-CUES") if label.endswith("-nocues") else label.replace("-cues", "-nocues")
        sibling = sibling.replace("-CUES", "-cues")
        base = next(r for r in rows if r["classifier"] == "none")
        other = next(r for r in table[sibling] if r["classifier"] == "none") if sibling in table else base
        best = max(base["mood_hit"], other["mood_hit"])
        print("\n## %s: without the feature %.1f here, %.1f on the sibling store" % (label, base["mood_hit"], other["mood_hit"]))
        print("| mood told by | extra by | hit | implicit | over the better baseline | neutral added | quiet | precision | named | of the label's gain | passes |")
        print("|---|---|---|---|---|---|---|---|---|---|---|")
        for row in rows:
            if row["classifier"] == "none":
                continue
            oracle = next(r for r in rows if r["classifier"] == "oracle" and r["method"] == row["method"])
            gain = oracle["mood_hit"] - base["mood_hit"]
            kept = (row["mood_hit"] - base["mood_hit"]) / gain if gain > 0 else 0.0
            checks = [row["mood_hit"] - best >= points, row["neutral_added"] <= 15.0,
                      base["quiet"] - row["quiet"] <= 2.0 and base["assoc_prec"] - row["assoc_prec"] <= 2.0
                      and base["named"] - row["named"] <= 1.0, kept >= 0.7]
            if not show_all and not all(checks[:3]) and row["classifier"] != "oracle":
                continue
            print("| %s | %s | %.1f | %.1f | %+.1f | %.1f | %+.1f | %+.1f | %+.1f | %.0f%% | %s |" % (
                row["classifier"], row["method"], row["mood_hit"], row["implicit_hit"], row["mood_hit"] - best,
                row["neutral_added"], row["quiet"] - base["quiet"], row["assoc_prec"] - base["assoc_prec"],
                row["named"] - base["named"], 100 * kept,
                "yes" if all(checks) else "no: " + ",".join(str(i + 1) for i, ok in enumerate(checks) if not ok)))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], len(sys.argv) > 3)
