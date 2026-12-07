"""The lab of the mood experiment (RULE-MOOD.md). Prints numbers only, never a text.

    python -B mood_lab.py texts  --repo R --split S --mood M [--cues F ...] [--train T] --out list.json
    python -B mood_lab.py run    --repo R --split S --mood M --caches C ... --backend hybrid [--cues F ...] --out rec.json
    python -B mood_lab.py report --repo R --records rec.json ... --caches C ... --train T
                                 [--tags F --tag-map F] [--llm F --llm-map F] [--theta 0.5 ...] [--out table.json]

`texts` lists every text a run and a report will need a vector for. `run` writes the worlds, each with its four
mood memories added, into the real gateway (vectors from the caches, served in this process) and records, per case,
what the gateway delivered, plus what a lookup with each mood's probe sentence gives. `report` adds what each
combination of (way to tell the mood, way to pick the extra memories) would add and prints the numbers.
"""
import argparse
import copy
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mood_defs  # noqa: E402

EMOTIONS = mood_defs.EMOTIONS
LIMIT = 8
MAX_ADDED = 2
WARMUP = "这是一个用来热身的问题"


# ------------------------------------------------------------------ shared

def chat_modules(repo):
    sys.path.insert(0, os.path.join(repo, "bench", "chat"))
    import methods
    import run
    return run, methods


def worlds_of(split, mood_folder):
    for name in sorted(n for n in os.listdir(split) if n.endswith(".json")):
        with open(os.path.join(split, name), encoding="utf-8") as handle:
            world = json.load(handle)
        with open(os.path.join(mood_folder, name), encoding="utf-8") as handle:
            mood = json.load(handle)
        yield name, world, mood


def mood_cases(mood):
    """The mood extension's messages as cases of the chat runner."""
    out = []
    for case in mood["cases"]:
        out.append({"id": "mood-" + case["id"], "type": "remark-assoc", "message": case["message"],
                    "direct": list(case["direct"]), "group": "mood", "emotion": case["emotion"],
                    "explicit": case["explicit"]})
    for case in mood["neutral"]:
        out.append({"id": "neutral-" + case["id"], "type": "quiet", "message": case["message"],
                    "group": "neutral", "kind": case["kind"]})
    return out


def load_vectors(paths):
    vectors = {}
    for path in paths:
        with open(path, encoding="utf-8") as handle:
            vectors.update(json.load(handle)["vectors"])
    return vectors


# ------------------------------------------------------------------ texts

def cmd_texts(args):
    run, methods = chat_modules(args.repo)
    texts = [WARMUP] + list(mood_defs.PROBES.values()) + [t for group in mood_defs.ANCHORS.values() for t in group]
    for name, world, mood in worlds_of(args.split, args.mood):
        texts += [m["text"] for m in world["memories"].values()] + [m["text"] for m in mood["memories"].values()]
        for case in list(world["cases"]) + mood_cases(mood):
            texts.append(case["message"])
            texts += methods.queries_for("v0", case.get("history") or [], case["message"], methods.SHORT,
                                         methods.CONTEXT_CHARS)
        for folder in args.cues or []:
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                for cues in json.load(handle).values():
                    texts += list(cues)
    if args.train:
        for name in sorted(os.listdir(args.train)):
            if name.endswith(".json"):
                with open(os.path.join(args.train, name), encoding="utf-8") as handle:
                    texts += [item["text"] for item in json.load(handle)["items"]]
    texts = list(dict.fromkeys(texts))
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(texts, handle, ensure_ascii=False)
    print("texts %d" % len(texts))


# ------------------------------------------------------------------ run

def serve(vectors):
    stats = {"texts": 0, "misses": 0}
    lock = threading.Lock()
    size = len(next(iter(vectors.values())))
    warm = [1.0] + [0.0] * (size - 1)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, *a):
            pass

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode("utf-8"))
            texts = request["input"]
            if isinstance(texts, str):
                texts = [texts]
            data, missing = [], 0
            for index, text in enumerate(texts):
                vector = vectors.get(text)
                if vector is None and text == WARMUP:
                    vector = warm
                if vector is None:
                    missing += 1
                    continue
                data.append({"object": "embedding", "index": index, "embedding": vector})
            with lock:
                stats["texts"] += len(texts)
                stats["misses"] += missing
            status = 500 if missing else 200
            body = json.dumps({"error": "not in the cache"} if missing else
                              {"object": "list", "model": request["model"], "data": data}).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, stats


def cmd_run(args):
    run, methods = chat_modules(args.repo)
    server, stats = serve(load_vectors(args.caches))
    url = "http://127.0.0.1:%d/v1" % server.server_address[1]
    settings = run.merged_settings({"limit": LIMIT})
    out = {"backend": args.backend, "cues": bool(args.cues), "worlds": {}}
    for name, world, mood in worlds_of(args.split, args.mood):
        augmented = copy.deepcopy(world)
        for mid, memory in mood["memories"].items():
            if mid in augmented["memories"]:
                raise SystemExit("%s: the world already has a memory %s" % (name, mid))
            augmented["memories"][mid] = {"text": memory["text"], "date": memory["date"]}
        if augmented["world"] + ".json" != name:
            raise SystemExit("%s: the world's name is not its file name" % name)
        with tempfile.TemporaryDirectory(prefix="mood-lab-", ignore_cleanup_errors=True) as directory:
            session = run.Session(augmented, args.backend, url, "bge-m3", directory, args.cues or None)
            try:
                records = []
                for case in world["cases"]:
                    record = run.run_case(session, case, settings)
                    record.update(group="existing", message=case["message"])
                    records.append(record)
                for case in mood_cases(mood):
                    record = run.run_case(session, case, settings)
                    record.update({k: case[k] for k in ("group", "message", "emotion", "explicit", "kind") if k in case})
                    records.append(record)
                client = session.client("broad", LIMIT)
                lines, rank = {}, {}
                for emotion in EMOTIONS:
                    probe = mood_defs.PROBES[emotion]
                    lines[emotion] = [[mid, round(score, 6)] for mid, score in
                                      session.lookup(client, [probe], LIMIT, "probe-" + emotion)]
                    rank[emotion] = [[mid, round(score, 6)] for mid, score in session.ranking([probe])]
            finally:
                session.close()
        out["worlds"][name] = {"records": records, "probe_lines": lines, "probe_rank": rank,
                               "gold": {mid: m["emotion"] for mid, m in mood["memories"].items()}}
    server.shutdown()
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(out, handle, ensure_ascii=False)
    print("%s cues=%s: worlds %d, cases %d, embedded texts %d, cache misses %d" % (
        args.backend, bool(args.cues), len(out["worlds"]), sum(len(w["records"]) for w in out["worlds"].values()),
        stats["texts"], stats["misses"]))
    if stats["misses"]:
        raise SystemExit("texts were missing from the cache: the numbers are not usable")


# ------------------------------------------------------------------ telling the mood

def lexicon(message):
    counts = [sum(1 for word in mood_defs.LEXICON[e] if word in message) for e in EMOTIONS]
    best = max(counts)
    return EMOTIONS[counts.index(best)] if best else None


class Scorer:
    """A scorer gives, for a unit vector, (best emotion, its score minus the score of 'neutral')."""

    def __init__(self, np, score):
        self.np = np
        self.score = score  # vector -> array of 7 scores, the six emotions then neutral

    def margin(self, vector):
        scores = self.score(vector)
        best = int(self.np.argmax(scores[:6]))
        return EMOTIONS[best], float(scores[best] - scores[6])


def unit(np, vector):
    array = np.asarray(vector, dtype=np.float64)
    return array / np.linalg.norm(array)


def anchor_scorer(np, vectors):
    groups = [np.stack([unit(np, vectors[t]) for t in mood_defs.ANCHORS[name]]) for name in EMOTIONS + ["neutral"]]

    def score(vector):
        return np.array([np.sort(group @ vector)[-3:].mean() for group in groups])
    return Scorer(np, score)


def centroid_scorer(np, rows):
    """rows: [(class index 0..6, unit vector)]."""
    centres = []
    for index in range(7):
        mean = np.mean([v for c, v in rows if c == index], axis=0)
        centres.append(mean / np.linalg.norm(mean))
    centres = np.stack(centres)
    return Scorer(np, lambda vector: centres @ vector)


def linear_scorer(np, rows, decay=0.01, steps=1500, rate=0.5, scale=20.0):
    """Softmax regression over the embedding: 7 x (size + 1) numbers."""
    x = np.stack([v for _, v in rows])
    mean = x.mean(axis=0)
    x = (x - mean) * scale
    y = np.zeros((len(rows), 7))
    y[np.arange(len(rows)), [c for c, _ in rows]] = 1.0
    w = np.zeros((x.shape[1], 7))
    b = np.zeros(7)
    for _ in range(steps):
        logits = x @ w + b
        logits -= logits.max(axis=1, keepdims=True)
        p = np.exp(logits)
        p /= p.sum(axis=1, keepdims=True)
        grad = (p - y) / len(rows)
        w -= rate * (x.T @ grad + decay * w)
        b -= rate * grad.sum(axis=0)
    return Scorer(np, lambda vector: ((vector - mean) * scale) @ w + b)


def train_rows(np, folder, vectors):
    """{author file: [(class index, unit vector)]} of the practice sentences."""
    out = {}
    names = EMOTIONS + ["neutral"]
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".json"):
            continue
        with open(os.path.join(folder, name), encoding="utf-8") as handle:
            items = json.load(handle)["items"]
        out[name] = [(names.index(item["emotion"]), unit(np, vectors[item["text"]])) for item in items]
    return out


def calibrate(pairs, cap=0.10):
    """pairs: [(true class index, predicted emotion, margin)] of sentences the scorer was not built from.
    The smallest margin line (not below 0) that lets at most `cap` of the neutral sentences through, and what the
    scorer does at that line and at 0."""
    neutral = sorted(m for c, _, m in pairs if c == 6)
    line = 0.0
    allowed = int(cap * len(neutral))
    above = [m for m in neutral if m >= 0]
    if len(above) > allowed:
        cut = sorted(above, reverse=True)[allowed]  # the first margin that must stay out
        line = cut + 1e-9

    def at(value):
        emotional = [(c, e, m) for c, e, m in pairs if c != 6]
        right = sum(1 for c, e, m in emotional if m >= value and EMOTIONS[c] == e)
        false = sum(1 for m in neutral if m >= value)
        return {"recall": round(right / len(emotional), 4), "neutral_fired": round(false / len(neutral), 4)}
    return line, {"line": round(line, 4), "at_line": at(line), "at_zero": at(0.0)}


def extra_rows(np, vectors, spec):
    """{world: [(class index, unit vector)]}: the existing cases' messages of another run, labelled by the
    stronger model (no mood = neutral). spec = (records file, label folder, map folder)."""
    if not spec:
        return {}
    records, folder, map_folder = spec
    with open(records, encoding="utf-8") as handle:
        document = json.load(handle)
    out = {}
    for name, data in document["worlds"].items():
        with open(os.path.join(folder, name), encoding="utf-8") as handle:
            answers = json.load(handle)
        if map_folder and map_folder != "-":  # answers under hidden ids
            with open(os.path.join(map_folder, name), encoding="utf-8") as handle:
                keys = json.load(handle)
            label = {keys[k][1]: answers.get(k) for k in keys if keys[k][0] == "existing"}
        else:
            label = answers
        rows = []
        for record in data["records"]:
            if record["group"] != "existing":
                continue
            answer = label.get(record["id"])
            rows.append((EMOTIONS.index(answer) if answer in EMOTIONS else 6, unit(np, vectors[record["message"]])))
        out[name] = rows
    return out


def build_classifiers(np, vectors, train_folder, llm, extra=None):
    """{name: function(record, world name) -> emotion or None} and the calibration notes."""
    notes = {}
    rows = train_rows(np, train_folder, vectors)
    authors = sorted(rows)
    everything = [row for name in authors for row in rows[name]]

    def vector_of(record):
        return unit(np, vectors[record["message"]])

    def thresholded(scorer, line):
        def classify(record, world):
            emotion, margin = scorer.margin(vector_of(record))
            return emotion if margin >= line else None
        return classify

    out = {
        "oracle": lambda record, world: record.get("emotion") if record["group"] == "mood" else None,
        "lexicon": lambda record, world: lexicon(record["message"]),
    }
    anchors = anchor_scorer(np, vectors)
    pairs = [(c,) + anchors.margin(v) for c, v in everything]
    line, notes["anchors"] = calibrate(pairs)
    out["anchors"] = thresholded(anchors, 0.0)
    out["anchors+line"] = thresholded(anchors, line)
    for label, build in (("centroid", centroid_scorer), ("linear", linear_scorer)):
        pairs = []
        for held in authors:  # built from the other author's sentences, scored on this author's
            scorer = build(np, [row for name in authors if name != held for row in rows[name]])
            pairs += [(c,) + scorer.margin(v) for c, v in rows[held]]
        line, notes[label] = calibrate(pairs)
        scorer = build(np, everything)
        out[label] = thresholded(scorer, 0.0)
        out[label + "+line"] = thresholded(scorer, line)
        if label == "linear":
            for cap in (0.05, 0.025):
                tight, notes["linear %g" % cap] = calibrate(pairs, cap)
                out["linear+line%g" % (100 * cap)] = thresholded(scorer, tight)
    more = extra_rows(np, vectors, extra)
    if more:  # the head again, with the other run's everyday messages among its examples
        groups = dict(rows)
        groups.update(more)
        held_out, pairs = {}, []
        for held in groups:
            held_out[held] = linear_scorer(np, [row for name in groups if name != held for row in groups[name]])
            pairs += [(c,) + held_out[held].margin(v) for c, v in groups[held]]
        full = linear_scorer(np, [row for name in groups for row in groups[name]])
        for cap in (0.10, 0.05, 0.025):
            line, notes["distilled %g" % cap] = calibrate(pairs, cap)

            def classify(record, world, line=line):
                emotion, margin = held_out.get(world, full).margin(vector_of(record))
                return emotion if margin >= line else None
            out["distilled+line%g" % (100 * cap)] = classify
    if llm is not None:
        out["llm"] = lambda record, world: llm[world].get((record["group"], record["id"].split("-", 1)[-1]
                                                             if record["group"] != "existing" else record["id"]))
    return out, notes


# ------------------------------------------------------------------ picking the extra memories

def candidates(method, emotion, data, tags, theta):
    method = method.replace("+swap", "")
    rank = data["probe_rank"][emotion]
    if method == "probe-lines":
        return [mid for mid, _ in data["probe_lines"][emotion]]
    if method == "probe-theta":
        return [mid for mid, score in rank if score >= theta]
    if method == "tags-gold":
        wanted = {mid for mid, e in data["gold"].items() if e == emotion}
    elif method == "tags-model":
        wanted = {mid for mid, moods in tags.items() if emotion in moods}
    else:
        raise ValueError(method)
    return [mid for mid, _ in rank if mid in wanted]


def evaluate(run, worlds, classify, method, tags, theta):
    """The numbers of one combination over the records of one run."""
    mood, neutral, existing = [], [], []
    fired = {"existing": 0, "mood": 0, "neutral": 0}
    right_emotion = 0
    for name, data in worlds.items():
        gold = set(data["gold"])
        for record in data["records"]:
            final = list(record["final"])
            emotion = classify(record, name) if classify else None
            added = []
            if emotion:
                fired[record["group"]] += 1
                pool = candidates(method, emotion, data, (tags or {}).get(name, {}), theta)
                added = [mid for mid in dict.fromkeys(pool) if mid not in final][:MAX_ADDED]
                room = max(0, LIMIT - len(final))
                if method.endswith("+swap"):  # a full answer gives up its last places
                    final = final[:LIMIT - len(added)]
                else:
                    added = added[:room]
            final += added
            if record["group"] == "mood":
                direct = record["labels"]["direct"][0]
                right_emotion += emotion == record["emotion"]
                mood.append({"hit": direct in final, "explicit": record["explicit"], "items": len(final),
                             "wrong_added": sum(1 for mid in added if mid != direct)})
            elif record["group"] == "neutral":
                neutral.append({"triggered": bool(added) or bool(gold & set(final)), "kind": record["kind"],
                                "added": bool(added)})
            else:
                changed = dict(record)
                changed["final"] = final
                existing.append(changed)

    def share(rows, key, keep=lambda row: True):
        rows = [row for row in rows if keep(row)]
        return round(100.0 * sum(1 for row in rows if row[key]) / len(rows), 1) if rows else None
    overall = run.summarize(existing)["overall"]
    count = {kind: sum(1 for r in existing if r["type"] == kind) for kind in overall}
    return {
        "mood_hit": share(mood, "hit"),
        "explicit_hit": share(mood, "hit", lambda row: row["explicit"]),
        "implicit_hit": share(mood, "hit", lambda row: not row["explicit"]),
        "mood_right": round(100.0 * right_emotion / len(mood), 1),
        "wrong_added": round(sum(row["wrong_added"] for row in mood) / len(mood), 2),
        "mood_items": round(sum(row["items"] for row in mood) / len(mood), 2),
        "neutral_added": share(neutral, "added"),
        "neutral_trig": share(neutral, "triggered"),
        "neutral_other": share(neutral, "triggered", lambda row: row["kind"] == "other-person"),
        "fired_existing": round(100.0 * fired["existing"] / len(existing), 1),
        "quiet": round(100.0 * overall["quiet"]["quiet_rate"], 1),
        "assoc_prec": round(100.0 * overall["remark-assoc"]["precision"], 1),
        "assoc_hit": round(100.0 * overall["remark-assoc"]["direct_hit"], 1),
        "named": round(100.0 * overall["remark-named"]["direct_recall"], 1),
        "follow": round(100.0 * overall["follow-up"]["hit"], 1),
        "n": [len(mood), len(neutral), len(existing)], "n_existing": count,
    }


COLUMNS = ("mood_hit", "explicit_hit", "implicit_hit", "mood_right", "wrong_added", "mood_items", "neutral_added", "neutral_trig",
           "neutral_other", "fired_existing", "quiet", "assoc_prec", "assoc_hit", "named", "follow")


def cmd_report(args):
    import numpy as np
    run, _ = chat_modules(args.repo)
    runs = []
    for path in args.records:
        with open(path, encoding="utf-8") as handle:
            runs.append((os.path.splitext(os.path.basename(path))[0], json.load(handle)))
    vectors = load_vectors(args.caches)
    names = list(runs[0][1]["worlds"])

    def mapped(folder, map_folder, convert):
        out = {}
        for name in names:
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                answers = json.load(handle)
            keys = None
            if map_folder:  # the answers are under hidden ids: this file says which is which
                with open(os.path.join(map_folder, name), encoding="utf-8") as handle:
                    keys = json.load(handle)
            out[name] = convert(answers, keys)
        return out

    def case_key(case_id):
        for group in ("mood", "neutral"):
            if case_id.startswith(group + "-"):
                return (group, case_id[len(group) + 1:])
        return ("existing", case_id)

    def as_list(value):
        return [value] if isinstance(value, str) else list(value or [])
    tags = llm = None
    if args.tags:
        tags = mapped(args.tags, args.tag_map, lambda answers, keys: {
            (keys[k] if keys else k): [m for m in as_list(answers.get(k)) if m in EMOTIONS]
            for k in (keys or answers)})
        tagged = [len([1 for moods in world.values() if moods]) for world in tags.values()]
        gold = runs[0][1]["worlds"]
        found = sum(1 for name in names for mid, e in gold[name]["gold"].items() if e in tags[name].get(mid, []))
        print("model tags: %.1f memories tagged per world; %d of %d mood memories carry their mood" % (
            sum(tagged) / len(tagged), found, sum(len(gold[name]["gold"]) for name in names)))
    if args.llm:
        llm = mapped(args.llm, args.llm_map, lambda answers, keys: {
            (tuple(keys[k]) if keys else case_key(k)): (answers.get(k) if answers.get(k) in EMOTIONS else None)
            for k in (keys or answers)})
    classifiers, notes = build_classifiers(np, vectors, args.train, llm, args.extra)
    print("calibration on the practice sentences:", json.dumps(notes, ensure_ascii=False))
    if args.predictions:  # what each way of telling the mood says for every case of the first run
        told = {name: {world: {record["id"]: classify(record, world) for record in data["records"]}
                       for world, data in runs[0][1]["worlds"].items()}
                for name, classify in classifiers.items() if not args.only or name in args.only or name == "oracle"}
        with open(args.predictions, "w", encoding="utf-8") as handle:
            json.dump(told, handle, ensure_ascii=False)
    plan = [("none", None, "-", None)]
    methods_list = [("probe-lines", None)] + [("probe-theta", t) for t in args.theta or []] + [("tags-gold", None)]
    methods_list.append(("tags-gold+swap", None))
    if tags:
        methods_list += [("tags-model", None), ("tags-model+swap", None)]
    for name in classifiers:
        if args.only and name not in args.only and name != "oracle":
            continue
        for method, theta in methods_list:
            plan.append((name, classifiers[name], method, theta))
    table = {}
    for label, document in runs:
        print("\n## %s (%s, cues %s)" % (label, document["backend"], "on" if document["cues"] else "off"))
        print("| mood told by | extra memories by | " + " | ".join(COLUMNS) + " |")
        print("|---|---|" + "---|" * len(COLUMNS))
        table[label] = []
        for name, classify, method, theta in plan:
            numbers = evaluate(run, document["worlds"], classify, method, tags, theta)
            shown = method if theta is None else "%s %.2f" % (method, theta)
            table[label].append({"classifier": name, "method": shown, **numbers})
            print("| %s | %s | " % (name, shown) + " | ".join(str(numbers[c]) for c in COLUMNS) + " |")
        print("cases: mood %d, neutral %d, existing %d %s" % (*numbers["n"], numbers["n_existing"]))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump({"notes": notes, "table": table}, handle, ensure_ascii=False, indent=1)


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("texts", "run", "report"):
        p = sub.add_parser(name)
        p.add_argument("--repo", required=True)
        p.add_argument("--out")
        if name != "report":
            p.add_argument("--split", required=True)
            p.add_argument("--mood", required=True)
            p.add_argument("--cues", nargs="*")
        if name != "texts":
            p.add_argument("--caches", nargs="+", required=True)
        if name != "run":
            p.add_argument("--train")
        if name == "run":
            p.add_argument("--backend", required=True)
        if name == "report":
            p.add_argument("--records", nargs="+", required=True)
            p.add_argument("--tags")
            p.add_argument("--tag-map")
            p.add_argument("--llm")
            p.add_argument("--llm-map")
            p.add_argument("--theta", nargs="*", type=float)
            p.add_argument("--extra", nargs=3, metavar=("RECORDS", "LABELS", "MAP"),
                           help="everyday messages of another run with the stronger model's labels (MAP: - for none)")
            p.add_argument("--only", nargs="*", help="classifier names to report (default: all)")
            p.add_argument("--predictions", help="write {classifier: {world: {case id: mood or null}}} here")
    args = parser.parse_args()
    {"texts": cmd_texts, "run": cmd_run, "report": cmd_report}[args.command](args)


if __name__ == "__main__":
    main()
