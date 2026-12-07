"""The mood feature measured through the gateway's own stage (not the lab's arithmetic). Prints numbers only.

    python -B mood_product.py --repo R --split S --mood M --caches C ... --backend hybrid [--cues F ...]
                              --tags F --tag-map F --predictions P.json --classifiers NAME ... [--out rec.json]

Every world is written with its four mood memories, each memory carrying the field `mood` a model gave it
(--tags, through --tag-map), into a gateway whose recall stages name `mood` after `linked`. Every case is asked
once without a mood and once per classifier with the mood that classifier tells (--predictions, from
`mood_lab.py report --predictions`), sent as context["mood"].
"""
import argparse
import copy
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mood_lab  # noqa: E402

LIMIT = 8


def main():
    parser = argparse.ArgumentParser()
    for name in ("--repo", "--split", "--mood", "--backend", "--tags", "--predictions"):
        parser.add_argument(name, required=True)
    parser.add_argument("--tag-map", help="when the tags are under hidden ids: the folder that says which is which")
    parser.add_argument("--caches", nargs="+", required=True)
    parser.add_argument("--classifiers", nargs="+", required=True)
    parser.add_argument("--cues", nargs="*")
    parser.add_argument("--when-full", default="replace")
    parser.add_argument("--pick", help="the stage option `pick` (left out of the stage's options when not given)")
    parser.add_argument("--out")
    parser.add_argument("--misses", action="store_true", help="print world and case id of every missed mood case")
    args = parser.parse_args()
    run, methods = mood_lab.chat_modules(args.repo)
    from feiyu_memgate.client import LocalClient
    from feiyu_memgate.core import stages as stages_module

    class Session(run.Session):
        moods = {}
        mood_now = None

        def message(self, mid, memory):
            message = super().message(mid, memory)
            if self.moods.get(mid):
                message["mood"] = self.moods[mid]
            return message

        def client(self, profile, limit, linked="on", min_score=None, ratio=None):
            key = (profile, limit, linked, min_score, ratio)
            if key not in self._clients:
                specs = []
                for name in stages_module.DEFAULT_STAGES:
                    specs.append(name)
                    if name == "linked":
                        spec = {"type": "mood", "when_full": args.when_full}
                        if args.pick:
                            spec["pick"] = args.pick
                        specs.append(spec)
                config = {"stores": {"private": self.spec},
                          "clients": {"owner": {"recall": ["private"], "write": "private", "rate_limit": 1000000}},
                          "recall": {"profile": profile, "stages": specs}}
                client = LocalClient.from_config(config, client="owner", env={}, log=lambda line: None,
                                                 logger=self.warnings, recall_limit=limit)
                self._clients[key] = client
                if not self._written:
                    self._write(client)
            return self._clients[key]

        def lookup(self, client, queries, limit, case_id):
            answers = []
            for query in queries:
                context = {"mood": self.mood_now} if self.mood_now else None
                detail = client.recall_detail(query, context=context)
                if detail is None:
                    raise run.RunError("%s/%s: the lookup failed (%s)" % (
                        self.world["world"], case_id, "; ".join(self.warnings.lines[-3:]) or "no reason logged"))
                answers.append([(self.refs.get(item.get("id")) or self.by_text.get(item.get("text"), "unknown"),
                                 float(item["score"])) for item in detail["results"]])
            return answers[0] if len(answers) == 1 else methods.merge_scored(answers, limit)

    with open(args.predictions, encoding="utf-8") as handle:
        told = json.load(handle)
    server, stats = mood_lab.serve(mood_lab.load_vectors(args.caches))
    url = "http://127.0.0.1:%d/v1" % server.server_address[1]
    settings = run.merged_settings({"limit": LIMIT})
    names = ["none"] + list(args.classifiers)
    rows = {name: {"mood": [], "neutral": [], "existing": []} for name in names}
    tagged = 0
    for name, world, mood in mood_lab.worlds_of(args.split, args.mood):
        augmented = copy.deepcopy(world)
        for mid, memory in mood["memories"].items():
            augmented["memories"][mid] = {"text": memory["text"], "date": memory["date"]}
        with open(os.path.join(args.tags, name), encoding="utf-8") as handle:
            answers = json.load(handle)
        if args.tag_map:
            with open(os.path.join(args.tag_map, name), encoding="utf-8") as handle:
                keys = json.load(handle)
            answers = {keys[k]: (answers[k][0] if answers.get(k) else None) for k in keys}
        moods = {mid: mood for mid, mood in answers.items() if mood in mood_lab.EMOTIONS}
        tagged += len(moods)
        gold = set(mood["memories"])
        with tempfile.TemporaryDirectory(prefix="mood-product-", ignore_cleanup_errors=True) as directory:
            session = Session(augmented, args.backend, url, "bge-m3", directory, args.cues or None)
            session.moods = moods
            try:
                for case in list(world["cases"]) + mood_lab.mood_cases(mood):
                    group = case.get("group", "existing")
                    session.mood_now = None
                    plain = run.run_case(session, case, settings)
                    for who in names:
                        said = None if who == "none" else told[who][name].get(case["id"])
                        record = plain
                        if said:
                            session.mood_now = said
                            record = run.run_case(session, case, settings)
                        added = [mid for mid in record["final"] if mid not in plain["final"]]
                        if group == "mood":
                            if args.misses and who != "none" and case["direct"][0] not in record["final"]:
                                print("miss", who, name, case["id"], "told", said, "final", record["final"],
                                      "plain", plain["final"])
                            rows[who]["mood"].append({"hit": case["direct"][0] in record["final"],
                                                      "explicit": case["explicit"], "items": len(record["final"]),
                                                      "crowd": case["id"].startswith("mood-c")})
                        elif group == "neutral":
                            rows[who]["neutral"].append({"added": bool(added),
                                                         "any": bool(added) or bool(gold & set(record["final"]))})
                        else:
                            rows[who]["existing"].append(record)
            finally:
                session.close()
    server.shutdown()
    if stats["misses"]:
        raise SystemExit("texts were missing from the cache: the numbers are not usable")

    def share(items, key, keep=lambda row: True):
        items = [row for row in items if keep(row)]
        return round(100.0 * sum(1 for row in items if row[key]) / len(items), 1)
    print("%s, cues %s, when_full %s, pick %s; memories with a mood: %d" % (
        args.backend, "on" if args.cues else "off", args.when_full, args.pick or "(default)", tagged))
    crowd = any(row["crowd"] for row in rows["none"]["mood"])
    if crowd:
        print("| mood told by | new cases (c) | old mood cases (e) | old, explicit | old, implicit |")
        print("|---|---|---|---|---|")
        for who in names:
            items = rows[who]["mood"]
            print("| %s | %s | %s | %s | %s |" % (
                who, share(items, "hit", lambda r: r["crowd"]), share(items, "hit", lambda r: not r["crowd"]),
                share(items, "hit", lambda r: not r["crowd"] and r["explicit"]),
                share(items, "hit", lambda r: not r["crowd"] and not r["explicit"])))
    print("| mood told by | mood hit | explicit | implicit | items | neutral added | quiet | precision | assoc hit | named | follow-up | most items |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    out = {}
    for who in names:
        overall = run.summarize(rows[who]["existing"])["overall"]
        numbers = [share(rows[who]["mood"], "hit"), share(rows[who]["mood"], "hit", lambda r: r["explicit"]),
                   share(rows[who]["mood"], "hit", lambda r: not r["explicit"]),
                   round(sum(r["items"] for r in rows[who]["mood"]) / len(rows[who]["mood"]), 2),
                   share(rows[who]["neutral"], "added"), round(100 * overall["quiet"]["quiet_rate"], 1),
                   round(100 * overall["remark-assoc"]["precision"], 1),
                   round(100 * overall["remark-assoc"]["direct_hit"], 1),
                   round(100 * overall["remark-named"]["direct_recall"], 1),
                   round(100 * overall["follow-up"]["hit"], 1),
                   max(len(r["final"]) for r in rows[who]["existing"])]
        out[who] = numbers
        print("| %s | " % who + " | ".join(str(n) for n in numbers) + " |")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(out, handle, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
