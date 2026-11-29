"""Run the long-memory test set (bench/long/README.md) against a real gateway and score what it hands over.

    python -B bench/long/run.py --split bench/long/dev --backend sqlite
    python -B bench/long/run.py --split bench/long/dev --backend hybrid --model bge-m3 --profile precise --limit 8 \\
        --out out.json

For every world file in the split folder (each is validated first; one that fails stops the run with the problems):
a fresh temporary store, the memories written through the real gateway in process, oldest first, each with its
date as the message time, in `remember` calls that respect the gateway's limits (20 messages, 16,000 characters per
call; a memory has at most 4,000). Then every case is looked up the way a host does: the query alone, with the
profile and limit given and the gateway's default stages. The store handling is bench/chat/run.py's, loaded by path.

Per case: the delivered items as {id, score, characters} (a delivered text is mapped back to its memory through the
ref the store gave it; failing that, by being a whole memory or a piece of exactly one memory; else "unknown"),
`delivered_hit` (an evidence memory was delivered), `quote_delivered` (a quote of the evidence is inside a delivered
text), `items`, `characters`, `excerpts` (how many delivered items were excerpts of a longer memory: the gateway
marks them with an `excerpt` key, and such a text is mapped to the one memory that contains it), `noise` (delivered
memories that are neither evidence nor also_ok), and from the store's own unthresholded ranking of the query the rank
and score of each evidence memory plus hit1, hit5, hit10.
The memories of a quiet case have no evidence: only items, characters and noise count there.

Summary: over the non-quiet cases n, hit1, hit5, hit10, delivered_hit, quote_delivered (percent, one decimal) and the
mean items, characters, excerpts and noise; over the quiet cases n and quiet_rate (percent where nothing was
delivered). The same numbers by world language, by case type and by whether the first evidence memory is long or
short.

Deterministic, and no memory or query text reaches the output.
"""
import argparse
import importlib.util
import json
import os
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))


def _load(key, path):
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


chat = _load("bench_chat_run", os.path.join(_HERE, "..", "chat", "run.py"))  # the name the other chat scripts give it
V = _load("bench_long_validate", os.path.join(_HERE, "validate.py"))
LocalClient = chat.LocalClient
RunError = chat.RunError

BACKENDS = chat.BACKENDS
MAX_MESSAGES = 20      # the gateway's limits for one remember call
MAX_TOTAL_CHARS = 16000
MAX_MESSAGE_CHARS = 4000
DEFAULT_LIMIT = 8
DEFAULT_PROFILE = "broad"
HITS = ("hit1", "hit5", "hit10")


# ------------------------------------------------------------------ writing

def batches(rows):
    """`rows` ([(id, memory)], in the order they are written) cut into the remember calls the gateway accepts:
    at most MAX_MESSAGES messages and MAX_TOTAL_CHARS characters each."""
    out, current, total = [], [], 0
    for row in rows:
        size = len(row[1]["text"])
        if current and (len(current) >= MAX_MESSAGES or total + size > MAX_TOTAL_CHARS):
            out.append(current)
            current, total = [], 0
        current.append(row)
        total += size
    if current:
        out.append(current)
    return out


class WorldSession(chat.Session):
    """The chat runner's session, writing the memories in batches that respect the character limits too."""

    def _write(self, client):
        store = client.gateway.stores["private"]
        if self.backend != "sqlite":
            store.find(chat.WARMUP_QUERY, 1, timeout=chat.EMBED_TIMEOUT)  # loads the model before anything counts
        rows = sorted(self.memories.items(), key=lambda item: (item[1]["date"], item[0]))
        with chat.counted_ids():
            for batch in batches(rows):
                status = client.remember_messages(
                    [{"role": "user", "content": m["text"], "time": m["date"]} for _, m in batch])
                if status != "saved":
                    raise RunError("%s: writing memories %s..%s gave %r (%s)" % (
                        self.world["world"], batch[0][0], batch[-1][0], status, "; ".join(self.warnings.lines[-3:])))
        for ref, text, _ in store.items():
            mid = self.by_text.get(text)
            if mid is None:
                raise RunError("%s: a stored memory differs from every memory of the world (a write guard changed it?)"
                               % self.world["world"])
            self.refs[ref] = mid
        if len(self.refs) != len(self.memories):
            raise RunError("%s: %d memories stored, %d expected" % (
                self.world["world"], len(self.refs), len(self.memories)))
        self._written = True


# ------------------------------------------------------------------ one case

def map_text(text, by_text, memories, excerpt=False):
    """The id of the memory a delivered text is: the whole memory, or a piece of exactly one memory; else "unknown".
    An excerpt (the answer item had an `excerpt` key) is not a whole text: it is only looked for inside the memories."""
    if not excerpt and text in by_text:
        return by_text[text]
    if not text:
        return "unknown"
    found = [mid for mid, memory in memories.items() if text in memory["text"]]
    return found[0] if len(found) == 1 else "unknown"


def deliver(session, client, query, label):
    """[{"id", "score", "characters", "text", "excerpt"}] (excerpt: True for an excerpted item) as the gateway hands them over for the query."""
    detail = client.recall_detail(query)
    if detail is None:
        raise RunError("%s: the lookup failed (%s)" % (label, "; ".join(session.warnings.lines[-3:]) or "no reason logged"))
    out = []
    for item in detail["results"]:
        text = item.get("text") or ""
        excerpt = isinstance(item.get("excerpt"), dict)
        mid = session.refs.get(item.get("id")) or map_text(text, session.by_text, session.memories, excerpt)
        out.append({"id": mid, "score": round(float(item["score"]), 6), "characters": len(text), "text": text,
                    "excerpt": excerpt})
    return out


def run_case(session, world, case, settings, sizes=None):
    kind = case["type"]
    evidence = [entry["id"] for entry in case["evidence"]]
    quotes = [entry["quote"] for entry in case["evidence"]]
    also_ok = list(case.get("also_ok") or [])
    client = session.client(settings["profile"], settings["limit"])
    items = deliver(session, client, case["query"], "%s/%s" % (world["world"], case["id"]))
    ids = list(dict.fromkeys(item["id"] for item in items))
    record = {
        "world": world["world"], "id": case["id"], "type": kind, "language": world["language"],
        "first_long": None,
        "delivered": [{"id": i["id"], "score": i["score"], "characters": i["characters"]} for i in items],
        "delivered_hit": None, "quote_delivered": None,
        "items": len(items), "characters": sum(i["characters"] for i in items),
        "excerpts": sum(1 for i in items if i.get("excerpt")),
        "noise": sum(1 for mid in ids if mid not in evidence and mid not in also_ok),
        "ranks": {}, "hit1": None, "hit5": None, "hit10": None,
    }
    if kind == "quiet":
        return record
    record["first_long"] = V.classify(session.memories[evidence[0]]["text"], sizes) == "long"
    record["delivered_hit"] = any(mid in evidence for mid in ids)
    record["quote_delivered"] = any(quote in item["text"] for quote in quotes for item in items)
    position = {mid: (index + 1, round(score, 6)) for index, (mid, score) in enumerate(session.ranking([case["query"]]))}
    for mid in dict.fromkeys(evidence):
        record["ranks"][mid] = {"rank": position[mid][0] if mid in position else None,
                                "score": position[mid][1] if mid in position else None}
    best = min([r["rank"] for r in record["ranks"].values() if r["rank"] is not None], default=None)
    for name, bound in zip(HITS, (1, 5, 10)):
        record[name] = best is not None and best <= bound
    return record


def check_settings(settings, backend):
    if backend not in BACKENDS:
        raise SystemExit("backend must be one of %s" % ", ".join(BACKENDS))
    if settings["profile"] not in ("broad", "precise"):
        raise SystemExit("profile must be broad or precise")
    limit = settings["limit"]
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise SystemExit("limit must be a whole number, at least 1")
    return settings


def run_split(split, backend, url, model, settings, sizes=None):
    """{"settings", "cases", "summary"}. Every world is validated first (`sizes` as for the validator)."""
    check_settings(settings, backend)
    files = chat.world_files(split)
    problems = []
    for path in files:
        problems.extend(V.problems_of(path, sizes))
    if problems:
        raise RunError("\n".join(problems))
    cases = []
    for path in files:
        with open(path, encoding="utf-8") as handle:
            world = json.load(handle)
        with tempfile.TemporaryDirectory(prefix="long-bench-", ignore_cleanup_errors=True) as directory:
            session = WorldSession(world, backend, url, model, directory)
            try:
                for case in world["cases"]:
                    cases.append(run_case(session, world, case, settings, sizes))
            finally:
                session.close()
    return {"settings": dict(settings), "cases": cases, "summary": summarize(cases)}


# ------------------------------------------------------------------ numbers

def percent(flags):
    return round(100.0 * sum(1 for f in flags if f) / len(flags), 1) if flags else None


def mean(values):
    return round(sum(values) / len(values), 2) if values else None


def numbers(records):
    return {"n": len(records), "hit1": percent([r["hit1"] for r in records]),
            "hit5": percent([r["hit5"] for r in records]), "hit10": percent([r["hit10"] for r in records]),
            "delivered_hit": percent([r["delivered_hit"] for r in records]),
            "quote_delivered": percent([r["quote_delivered"] for r in records]),
            "items": mean([r["items"] for r in records]), "characters": mean([r["characters"] for r in records]),
            "excerpts": mean([r["excerpts"] for r in records]),
            "noise": mean([r["noise"] for r in records])}


def group(records):
    """{"non_quiet": numbers or None, "quiet": {"n", "quiet_rate"} or None} for a list of case records."""
    loud = [r for r in records if r["type"] != "quiet"]
    quiet = [r for r in records if r["type"] == "quiet"]
    return {"non_quiet": numbers(loud) if loud else None,
            "quiet": {"n": len(quiet), "quiet_rate": percent([r["items"] == 0 for r in quiet])} if quiet else None}


def summarize(records):
    loud = [r for r in records if r["type"] != "quiet"]
    return {
        "overall": group(records),
        "by_language": {name: group([r for r in records if r["language"] == name])
                        for name in sorted({r["language"] for r in records})},
        "by_type": {name: group([r for r in records if r["type"] == name])
                    for name in sorted({r["type"] for r in records})},
        "by_first_evidence": {name: group([r for r in loud if r["first_long"] == flag])
                              for name, flag in (("long", True), ("short", False))
                              if any(r["first_long"] == flag for r in loud)},
    }


# ------------------------------------------------------------------ output

COLUMNS = ("hit1", "hit5", "hit10", "delivered_hit", "quote_delivered", "items", "characters", "excerpts", "noise")


def _cell(value):
    return "-" if value is None else ("%.1f" % value if isinstance(value, float) else str(value))


def format_table(summary):
    """A Markdown table: rates in percent, items, characters, excerpts and noise per case."""
    header = ["scope", "n"] + list(COLUMNS) + ["quiet n", "quiet rate"]
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join(["---"] * len(header)) + "|"]

    def row(scope, entry):
        loud, quiet = entry["non_quiet"], entry["quiet"]
        cells = [scope, str(loud["n"]) if loud else "0"]
        cells += [_cell(loud[name]) if loud else "-" for name in COLUMNS]
        cells += [str(quiet["n"]) if quiet else "0", _cell(quiet["quiet_rate"]) if quiet else "-"]
        lines.append("| " + " | ".join(cells) + " |")

    row("overall", summary["overall"])
    for section, label in (("by_language", "language"), ("by_type", "type"), ("by_first_evidence", "first evidence")):
        for name, entry in summary[section].items():
            row("%s %s" % (label, name), entry)
    return "\n".join(lines)


def result_document(result, split, backend, url, model):
    settings = dict(result["settings"], backend=backend, split=os.path.basename(os.path.normpath(split)))
    if backend != "sqlite":
        settings.update(model=model, url=url)
    return {"settings": settings, "cases": result["cases"], "summary": result["summary"]}


write_json = chat.write_json
say = chat.say


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--split", required=True, help="folder with the world files (*.json)")
    parser.add_argument("--backend", choices=BACKENDS, required=True)
    parser.add_argument("--url", default=chat.DEFAULT_URL, help="OpenAI-compatible embeddings base URL (embedding, hybrid)")
    parser.add_argument("--model", default=chat.DEFAULT_MODEL, help="embedding model name (embedding, hybrid)")
    parser.add_argument("--profile", choices=("broad", "precise"), default=DEFAULT_PROFILE)
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="results asked for per lookup (default 8)")
    parser.add_argument("--out", metavar="JSON", help="write settings, per-case records and summary here")
    args = parser.parse_args(argv)
    settings = {"profile": args.profile, "limit": args.limit}
    try:
        result = run_split(args.split, args.backend, args.url, args.model, settings)
    except RunError as error:
        for line in str(error).split("\n"):
            say(line)
        say("run stopped")
        return 1
    if args.out:
        write_json(args.out, result_document(result, args.split, args.backend, args.url, args.model))
    say(format_table(result["summary"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
