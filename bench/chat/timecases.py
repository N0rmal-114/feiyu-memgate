"""Measure the `dated` and `updates` cases of the chat test set (bench/chat/README.md) through the real gateway.

    python -B bench/chat/timecases.py dated --split bench/chat/dev --backend sqlite
    python -B bench/chat/timecases.py dated --split bench/chat/dev --backend hybrid --stage on --add-for any
    python -B bench/chat/timecases.py updates --split bench/chat/dev --backend hybrid --marks oracle
    python -B bench/chat/timecases.py updates --split bench/chat/dev --backend hybrid --marks FOLDER
    python -B bench/chat/timecases.py regular --split bench/chat/dev --backend hybrid --stage on

Everything goes through run.Session: a fresh temporary store per world, the memories written once through the
gateway in process, lookups by the gateway's own recall. Nothing of run.py's store or write code is repeated here.

`dated`: every case of a world's `dated` list is looked up with its own "today" (the request's context). Without
`--stage on` the gateway runs its default stages; with it the stage `date_range` stands after `linked`, with the
options given (--mode, --add, --add-when, --add-for). One record per case: the delivered ids, the range the
gateway's parser reads from the sentence and whether it equals the labelled one (`parsed`), `recall` (the share
of the direct memories delivered; null when there are none), `all` (1 when every direct memory is delivered),
`items`, `noise` (delivered and neither direct nor also_ok) and `quiet` (1 when nothing is delivered).

`updates`: after the world's memories, the `new` memory of every item of the `updates` list is written (in the
order of their dates), then both asks of every item are looked up. `--marks none` writes the new memories as
they are. `--marks oracle` also marks the old memory of every `change` item as replaced by its new one, straight
in the store: the upper bound of what marking can do. `--marks FOLDER` reads FOLDER/<world>.json, a mapping from
item id to {"replaces": "<text>"} (what a chat model wrote into the tool's argument; an item without the key
marks nothing), and sends that text as the message key `replaces`, so the gateway decides which memory is
marked. One record per ask: `new` and `old` (1 when delivered), `stale_only` (old without new), `old_first` (both,
the old one ahead), and per item which memory ended up marked (`marked`: "right", "wrong", "none").

`regular`: the ordinary cases of the world (remarks, follow-ups, quiet ones) through run.run_case, with the stage
on or off, and "today" set to the day after the world's last memory (--today-after 0: to the day of the last
memory, so that "今天" meets memories written the same day), so that phrases such as "最近" or "昨天" in them meet
memories as they would in use. The summary is run.py's.

Memory texts and sentences are not printed or stored: ids and numbers only.
"""
import argparse
import contextlib
import datetime
import importlib.util
import itertools
import json
import os
import sys
import tempfile
import uuid
from unittest import mock

_HERE = os.path.dirname(os.path.abspath(__file__))


def _sibling(name):
    key = "bench_chat_" + name
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, os.path.join(_HERE, name + ".py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


run = _sibling("run")
from feiyu_memgate.client.local import LocalClient  # noqa: E402 - run.py has put the source folder on sys.path
from feiyu_memgate.core import stages as stages_module  # noqa: E402

DEFAULT_LIMIT = 8
DATED_TYPES = ("date-only", "date-topic", "empty-range", "aside")


# ---------------------------------------------------------------- gateways

def stage_specs(stage, superseded=None):
    """The gateway's default stages, with `date_range` (a dict of its options) right after `linked` when given.
    `superseded`: None leaves the default stage of that name as it is, "off" takes it out, any other word is
    its `mode`."""
    if superseded is not None and "superseded" not in stages_module.DEFAULT_STAGES:
        raise run.RunError("this gateway has no default stage 'superseded'")
    specs = []
    for name in stages_module.DEFAULT_STAGES:
        if name == "superseded" and superseded is not None:
            if superseded != "off":
                specs.append({"type": "superseded", "mode": superseded})
            continue
        specs.append(name)
        if name == "linked" and stage is not None:
            specs.append(dict(stage, type="date_range"))
    return specs


def make_client(session, limit, stage=None, replace=False, superseded=None):
    """A gateway over the session's store with the given stages; the world is written by the first one made."""
    key = ("timecases", limit, json.dumps(stage, sort_keys=True), replace, superseded)
    if key not in session._clients:
        owner = {"recall": ["private"], "write": "private", "rate_limit": 1000000}
        if replace:
            owner["replace"] = True
        config = {"stores": {"private": session.spec}, "clients": {"owner": owner},
                  "recall": {"profile": "broad", "stages": stage_specs(stage, superseded)}}
        client = LocalClient.from_config(config, client="owner", env={}, log=lambda line: None,
                                         logger=session.warnings, recall_limit=limit)
        session._clients[key] = client
        if not session._written:
            session._write(client)
    return session._clients[key]


def delivered(session, client, message, today=None):
    """The memory ids the gateway delivers for one sentence, in order ("unknown:<ref>" for a memory written later
    that the caller has not named in session.refs)."""
    context = {"today": today} if today else None
    detail = client.recall_detail(message, context=context)
    if detail is None:
        raise run.RunError("%s: the lookup failed (%s)" % (
            session.world["world"], "; ".join(session.warnings.lines[-3:]) or "no reason logged"))
    return [session.refs.get(item.get("id"), "unknown:%s" % item.get("id")) for item in detail["results"]]


def _mean(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 4) if values else None


def worlds_of(split, key):
    worlds = []
    for path in run.world_files(split):
        world = run.load_world(path)
        if key is not None and not isinstance(world.get(key), list):
            raise SystemExit("%s: the world has no '%s' list" % (os.path.basename(path), key))
        worlds.append(world)
    return worlds


# ---------------------------------------------------------------- dated

def parsed_range(message, today):
    """What the gateway's parser reads from the sentence on that day: [start, end] as strings, or None."""
    from feiyu_memgate.core import dates
    found = dates.find_range(message, datetime.date.fromisoformat(today))
    return None if found is None else [found.start.isoformat(), found.end.isoformat()]


def dated_record(session, client, case):
    ids = delivered(session, client, case["message"], case["today"])
    direct, fine = set(case["direct"]), set(case["direct"]) | set(case.get("also_ok") or [])
    got = parsed_range(case["message"], case["today"])
    return {"world": session.world["world"], "id": case["id"], "type": case["type"], "delivered": ids,
            "range": got, "parsed": 1 if got == list(case["range"]) else 0,
            "recall": (len(direct & set(ids)) / len(direct)) if direct else None,
            "all": (1 if direct <= set(ids) else 0) if direct else None,
            "items": len(ids), "noise": sum(1 for mid in ids if mid not in fine), "quiet": 1 if not ids else 0}


def dated_summary(records):
    def group(rows):
        return {"n": len(rows), "parsed": _mean([r["parsed"] for r in rows]), "recall": _mean([r["recall"] for r in rows]),
                "all": _mean([r["all"] for r in rows]), "items": _mean([r["items"] for r in rows]),
                "noise": _mean([r["noise"] for r in rows]), "quiet": _mean([r["quiet"] for r in rows])}
    return {"all": group(records), "types": {t: group([r for r in records if r["type"] == t]) for t in DATED_TYPES}}


def run_dated(split, backend, url, model, limit, stage):
    records = []
    for world in worlds_of(split, "dated"):
        with tempfile.TemporaryDirectory(prefix="chat-dated-", ignore_cleanup_errors=True) as directory:
            session = run.Session(world, backend, url, model, directory)
            try:
                client = make_client(session, limit, stage)
                for case in world["dated"]:
                    records.append(dated_record(session, client, case))
            finally:
                session.close()
    return {"settings": {"backend": backend, "limit": limit, "stage": stage,
                         "split": os.path.basename(os.path.normpath(split))},
            "cases": records, "summary": dated_summary(records)}


def dated_table(summary):
    lines = ["| type | n | parsed | recall | all | items | noise | quiet |", "|---|---|---|---|---|---|---|---|"]
    def cell(value, percent=False):
        return "-" if value is None else ("%.1f" % (100 * value) if percent else "%.2f" % value)
    for name, g in [("all", summary["all"])] + list(summary["types"].items()):
        lines.append("| %s | %d | %s | %s | %s | %s | %s | %s |" % (
            name, g["n"], cell(g["parsed"], True), cell(g["recall"], True), cell(g["all"], True), cell(g["items"]),
            cell(g["noise"]), cell(g["quiet"], True)))
    return "\n".join(lines)


# ---------------------------------------------------------------- updates

_LATER_IDS = itertools.count(1000001)


@contextlib.contextmanager
def later_ids():
    """uuid.uuid4 as a counter for memories written after the world's own (run.counted_ids names those from 1
    on): the stores name a write after it, the names break ties between equal scores, and a name used twice
    would overwrite a memory."""
    with mock.patch.object(uuid, "uuid4", lambda: uuid.UUID(int=next(_LATER_IDS))):
        yield


def write_new(session, client, item, replaces=None):
    """Write the item's new memory; its ref. The new memory is named "<item id>:new" in session.refs."""
    store = session.store()
    before = {ref for ref, _, _ in store.items()}
    message = {"role": "user", "content": item["new"]["text"], "time": item["new"]["date"]}
    if replaces:
        message["replaces"] = [replaces]
    with later_ids():
        status = client.remember_messages([message])
    if status != "saved":
        raise run.RunError("%s/%s: writing the new memory gave %r (%s)" % (
            session.world["world"], item["id"], status, "; ".join(session.warnings.lines[-3:])))
    added = [ref for ref, _, _ in store.items() if ref not in before]
    if len(added) != 1:
        raise run.RunError("%s/%s: %d memories appeared, 1 expected" % (session.world["world"], item["id"], len(added)))
    session.refs[added[0]] = item["id"] + ":new"
    return added[0]


def marked_ids(session):
    """{memory id: the id of the memory that replaced it} for every marked memory of the store."""
    out = {}
    for record in session.store().records():
        by = (record.get("fields") or {}).get("superseded_by")
        if by:
            out[session.refs.get(record["ref"], record["ref"])] = session.refs.get(by, by)
    return out


def quotes_of(folder, world):
    """FOLDER/<world>.json: {item id: {"replaces": text}}; nothing without a folder."""
    if not folder:
        return {}
    with open(os.path.join(folder, world["world"] + ".json"), encoding="utf-8") as handle:
        return json.load(handle)


def write_items(session, client, items, marks, quotes, oracle=lambda item: True):
    """Write the new memory of every item (oldest first) and mark as the run asks; what ended up marked, per
    item id: {"marked": "right" | "wrong" | "none", "also_marked": [ids]}."""
    ref_of = {mid: ref for ref, mid in session.refs.items()}
    for item in sorted(items, key=lambda u: (u["new"]["date"], u["id"])):
        new_ref = write_new(session, client, item, (quotes.get(item["id"]) or {}).get("replaces"))
        if marks == "oracle" and oracle(item):
            session.store().set_fields(ref_of[item["old"]], {"superseded_by": new_ref})
    marked, out = marked_ids(session), {}
    for item in items:
        new_id, old_id = item["id"] + ":new", item["old"]
        wrong = [mid for mid, by in marked.items() if by == new_id and mid != old_id]
        out[item["id"]] = {"marked": "right" if marked.get(old_id) == new_id else "none" if not wrong else "wrong",
                           "also_marked": wrong}
    return out


def run_updates(split, backend, url, model, limit, marks, superseded=None):
    quotes_folder = None if marks in ("none", "oracle") else marks
    asks, items = [], []
    for world in worlds_of(split, "updates"):
        quotes = quotes_of(quotes_folder, world)
        with tempfile.TemporaryDirectory(prefix="chat-updates-", ignore_cleanup_errors=True) as directory:
            session = run.Session(world, backend, url, model, directory)
            try:
                client = make_client(session, limit, None, replace=bool(quotes_folder), superseded=superseded)
                state = write_items(session, client, world["updates"], marks, quotes,
                                    oracle=lambda item: item["type"] == "change")
                for item in world["updates"]:
                    new_id, old_id = item["id"] + ":new", item["old"]
                    items.append(dict(state[item["id"]], world=world["world"], id=item["id"], type=item["type"]))
                    for index, ask in enumerate(item["asks"]):
                        ids = delivered(session, client, ask)
                        new, old = new_id in ids, old_id in ids
                        asks.append({"world": world["world"], "id": "%s.%d" % (item["id"], index + 1),
                                     "type": item["type"], "delivered": ids, "new": int(new), "old": int(old),
                                     "stale_only": int(old and not new),
                                     "old_first": int(new and old and ids.index(old_id) < ids.index(new_id)),
                                     "both": int(new and old), "items": len(ids)})
            finally:
                session.close()

    def group(rows):
        return {"n": len(rows), "new": _mean([r["new"] for r in rows]), "old": _mean([r["old"] for r in rows]),
                "stale_only": _mean([r["stale_only"] for r in rows]), "old_first": _mean([r["old_first"] for r in rows]),
                "both": _mean([r["both"] for r in rows]), "items": _mean([r["items"] for r in rows])}

    def marks_of(kind):
        rows = [i for i in items if i["type"] == kind]
        return {"n": len(rows), "right": sum(1 for i in rows if i["marked"] == "right"),
                "wrong": sum(1 for i in rows if i["marked"] == "wrong" or i["also_marked"]),
                "none": sum(1 for i in rows if i["marked"] == "none" and not i["also_marked"])}

    summary = {"change": group([a for a in asks if a["type"] == "change"]),
               "refine": group([a for a in asks if a["type"] == "refine"]),
               "marks": {"change": marks_of("change"), "refine": marks_of("refine")}}
    return {"settings": {"backend": backend, "limit": limit, "marks": "quotes" if quotes_folder else marks,
                         "superseded": superseded, "split": os.path.basename(os.path.normpath(split))},
            "asks": asks, "items": items, "summary": summary}


def updates_table(summary):
    lines = ["| type | n | new | old | stale only | old first | both | items |", "|---|---|---|---|---|---|---|---|"]
    for name in ("change", "refine"):
        g = summary[name]
        lines.append("| %s | %d | %.1f | %.1f | %.1f | %.1f | %.1f | %.2f |" % (
            name, g["n"], 100 * g["new"], 100 * g["old"], 100 * g["stale_only"], 100 * g["old_first"],
            100 * g["both"], g["items"]))
    for name in ("change", "refine"):
        m = summary["marks"][name]
        lines.append("marks on %s items: %d right, %d wrong, %d none (of %d)" % (
            name, m["right"], m["wrong"], m["none"], m["n"]))
    return "\n".join(lines)


# ---------------------------------------------------------------- partials

def partials_of(world, folder):
    """The world's `partials`; with a folder, FOLDER/<world>.json instead (a list of the same shape)."""
    if folder:
        with open(os.path.join(folder, world["world"] + ".json"), encoding="utf-8") as handle:
            return json.load(handle)
    if not isinstance(world.get("partials"), list):
        raise SystemExit("%s: the world has no 'partials' list" % world["world"])
    return world["partials"]


def run_partials(split, backend, url, model, limit, marks, superseded=None, folder=None):
    """A memory holds two facts and one of them changed: is that memory still delivered when the owner later
    says something that needs the fact that stayed true?"""
    quotes_folder = None if marks in ("none", "oracle") else marks
    records = []
    for world in worlds_of(split, None):
        cases = partials_of(world, folder)
        quotes = quotes_of(quotes_folder, world)
        with tempfile.TemporaryDirectory(prefix="chat-partials-", ignore_cleanup_errors=True) as directory:
            session = run.Session(world, backend, url, model, directory)
            try:
                client = make_client(session, limit, None, replace=bool(quotes_folder), superseded=superseded)
                state = write_items(session, client, cases, marks, quotes)
                for case in cases:
                    ids = delivered(session, client, case["ask"])
                    new_id, old_id = case["id"] + ":new", case["old"]
                    new, old = new_id in ids, old_id in ids
                    records.append({"world": world["world"], "id": case["id"], "delivered": ids,
                                    "marked": state[case["id"]]["marked"], "kept": int(old), "new": int(new),
                                    "new_first": int(new and old and ids.index(new_id) < ids.index(old_id)),
                                    "items": len(ids)})
            finally:
                session.close()
    summary = {"n": len(records), "marked": sum(1 for r in records if r["marked"] == "right"),
               "kept": _mean([r["kept"] for r in records]), "new": _mean([r["new"] for r in records]),
               "new_first": _mean([r["new_first"] for r in records]), "items": _mean([r["items"] for r in records])}
    return {"settings": {"backend": backend, "limit": limit, "marks": "quotes" if quotes_folder else marks,
                         "superseded": superseded, "split": os.path.basename(os.path.normpath(split))},
            "cases": records, "summary": summary}


def partials_table(summary):
    return "\n".join([
        "| n | marked | kept | new | new first | items |", "|---|---|---|---|---|---|",
        "| %d | %d | %.1f | %.1f | %.1f | %.2f |" % (summary["n"], summary["marked"], 100 * summary["kept"],
                                                  100 * summary["new"], 100 * summary["new_first"], summary["items"])])


# ---------------------------------------------------------------- the ordinary cases, with a "today"

class _Dated:
    """A client whose lookups carry a fixed "today" in the request's context."""

    def __init__(self, client, today):
        self._client, self._today = client, today

    def recall_detail(self, query, *args, **kwargs):
        kwargs.setdefault("context", {"today": self._today})
        return self._client.recall_detail(query, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._client, name)


def run_regular(split, backend, url, model, limit, stage, superseded=None, after=1):
    settings = run.check_settings(run.merged_settings({"profile": "broad", "limit": limit}), backend)
    records = []
    for world in worlds_of(split, None):
        last = max(m["date"] for m in world["memories"].values())
        today = (datetime.date.fromisoformat(last) + datetime.timedelta(days=after)).isoformat()
        with tempfile.TemporaryDirectory(prefix="chat-regular-", ignore_cleanup_errors=True) as directory:
            session = run.Session(world, backend, url, model, directory)
            try:
                client = _Dated(make_client(session, limit, stage, superseded=superseded), today)
                session.client = lambda *args, **kwargs: client  # every lookup of run_case goes through it
                for case in world["cases"]:
                    records.append(run.run_case(session, case, settings))
            finally:
                session.close()
    return {"settings": {"backend": backend, "limit": limit, "stage": stage, "superseded": superseded,
                         "today_after": after, "split": os.path.basename(os.path.normpath(split))},
            "cases": records, "summary": run.summarize(records)}


# ---------------------------------------------------------------- command line

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("what", choices=("dated", "updates", "partials", "regular"))
    run.add_store_arguments(parser)
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="results asked for per lookup (default 8)")
    parser.add_argument("--stage", choices=("on", "off"), default="off", help="dated, regular: the date_range stage")
    parser.add_argument("--mode", choices=("prefer", "only"), help="date_range: mode")
    parser.add_argument("--add", type=int, help="date_range: add")
    parser.add_argument("--add-when", choices=("none", "always"), help="date_range: add_when")
    parser.add_argument("--add-for", choices=("past", "any"), help="date_range: add_for")
    parser.add_argument("--marks", default="none",
                        help="updates, partials: none, oracle, or a folder of <world>.json files")
    parser.add_argument("--superseded", choices=("off", "drop", "after"),
                        help="updates, partials, regular: the stage superseded taken out, or its mode "
                             "(default: the gateway's own)")
    parser.add_argument("--partials", metavar="FOLDER",
                        help="partials: read the cases from FOLDER/<world>.json instead of the world files")
    parser.add_argument("--today-after", type=int, default=1, metavar="DAYS",
                        help="regular: \"today\" is this many days after the world's last memory (default 1; 0 "
                             "makes the last memories ones of today)")
    parser.add_argument("--out", metavar="JSON", help="write settings, records and summary here")
    args = parser.parse_args(argv)
    stage = None
    if args.stage == "on":
        stage = {key: value for key, value in (("mode", args.mode), ("add", args.add), ("add_when", args.add_when),
                                               ("add_for", args.add_for)) if value is not None}
    try:
        if args.what == "dated":
            result = run_dated(args.split, args.backend, args.url, args.model, args.limit, stage)
            table = dated_table(result["summary"])
        elif args.what == "updates":
            result = run_updates(args.split, args.backend, args.url, args.model, args.limit, args.marks,
                                 args.superseded)
            table = updates_table(result["summary"])
        elif args.what == "partials":
            result = run_partials(args.split, args.backend, args.url, args.model, args.limit, args.marks,
                                  args.superseded, args.partials)
            table = partials_table(result["summary"])
        else:
            result = run_regular(args.split, args.backend, args.url, args.model, args.limit, stage,
                                 args.superseded, args.today_after)
            table = run.format_table(result["summary"])
    except run.RunError as error:
        raise SystemExit("run stopped: %s" % error)
    if args.out:
        run.write_json(args.out, result)
    run.say(table)
    return 0


if __name__ == "__main__":
    sys.exit(main())
