"""bench/chat/timecases.py: the measurement of `dated`, `updates`, `partials` and the ordinary cases with a fixed "today".

No network and no embedding service: every run here uses the `sqlite` (keyword) backend over small worlds written to a
temporary folder, built on tests/fixtures/chat/fixture-world.json. Three kinds of test:

* the pure parts (stage_specs, the metrics of one record, the summaries and tables) with hand-worked numbers, some of
  them over a scripted `delivered` so that the arithmetic does not depend on what the keyword store finds;
* the pieces that touch a store (write_new, write_items, marked_ids, make_client) checked through the store itself;
* end to end runs of the four commands through a real in-process gateway, and main().

The numbers of the end to end runs were worked out from what the keyword store finds for the short asks used here
(the old memory and the new memory share or do not share a word with the ask, on purpose).
"""
import contextlib
import copy
import importlib.util
import io
import json
import os
import sys
import tempfile
import types
import unittest
import uuid
from unittest import mock

from feiyu_memgate.core import stages as stages_module

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
_CHAT = os.path.join(_ROOT, "bench", "chat")
FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "chat")


def _load(name):
    """A module of bench/chat under the name the other scripts give it, so that all of them share one copy.
    (Not a plain `import`: bench/external has a run.py and a validate.py too.)"""
    key = "bench_chat_" + name
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, os.path.join(_CHAT, name + ".py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


run = _load("run")
tc = _load("timecases")

# ---------------------------------------------------------------- small worlds

# The fixture world: facts m001 (ice cream) m003 (cat) m006 (coffee machine) m008 (running), episodes m002 m004 m005
# m007 m009, fillers m010 m011 m012. Its latest memory day is 2026-10-12 (m009).
UPDATES = [
    # the new text shares no word with the asks: only the old memory is found for them
    {"id": "u01", "type": "change", "old": "m001", "said": "跟你说个事", "why": "x",
     "new": {"text": "主人最近查出乳糖不耐受，不能吃凉的东西了", "date": "2026-10-20"},
     "asks": ["冰淇淋", "吃冰淇淋的事"]},
    # the new text shares the word with the asks: new and old are both found
    {"id": "u02", "type": "refine", "old": "m006", "said": "跟你说个事", "why": "x",
     "new": {"text": "主人给咖啡机换了一个新的水箱", "date": "2026-10-21"},
     "asks": ["咖啡机", "咖啡机水箱"]},
]

PARTIALS = [
    {"id": "p01", "old": "m008", "said": "跟你说个事", "why": "x", "changed": "a", "kept": "b",
     "new": {"text": "主人最近不再出门运动了", "date": "2026-10-22"}, "ask": "跑步的习惯"},
]

TODAY = "2026-10-20"


def dated(did, kind, message, rng, direct, also_ok=()):
    return {"id": did, "type": kind, "today": TODAY, "message": message, "phrase": "x", "range": list(rng),
            "direct": list(direct), "also_ok": list(also_ok), "why": "x"}


SEPTEMBER = ["2026-09-01", "2026-09-30"]
DATED = [
    dated("d01", "date-only", "上个月我都忙了些啥", SEPTEMBER, ["m004", "m005", "m012"]),
    dated("d03", "date-topic", "九月年糕那次是怎么回事", SEPTEMBER, ["m004"]),
    dated("d05", "empty-range", "去年冬天我在干嘛来着", ["2025-12-01", "2026-02-28"], []),
    dated("d06", "aside", "上个月买的咖啡机又响了", SEPTEMBER, ["m006", "m007"]),
]


def base_world():
    with open(os.path.join(FIXTURES, "fixture-world.json"), encoding="utf-8") as handle:
        return json.load(handle)


def full_world(name="fixture-demo"):
    world = base_world()
    world["world"] = name
    world["updates"] = copy.deepcopy(UPDATES)
    world["partials"] = copy.deepcopy(PARTIALS)
    world["dated"] = copy.deepcopy(DATED)
    return world


def write_json(path, document):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(document, handle, ensure_ascii=False)
    return path


def write_split(root, *worlds):
    """root/dev/<world>.json for each world; the folder."""
    folder = os.path.join(root, "dev")
    for world in worlds:
        write_json(os.path.join(folder, world["world"] + ".json"), world)
    return folder


@contextlib.contextmanager
def temp_folder():
    with tempfile.TemporaryDirectory(prefix="timecases-test-", ignore_cleanup_errors=True) as folder:
        yield folder


@contextlib.contextmanager
def opened(world, replace=False, superseded=None, stage=None, limit=8):
    """(session, client) over a fresh sqlite store holding the world's memories."""
    with temp_folder() as folder:
        session = run.Session(world, "sqlite", None, None, folder)
        try:
            yield session, tc.make_client(session, limit, stage, replace=replace, superseded=superseded)
        finally:
            session.close()


def ref_of(session, memory_id):
    return next(ref for ref, mid in session.refs.items() if mid == memory_id)


def mark_of(session, memory_id):
    """The superseded_by field (as a ref) of a stored memory, or None."""
    ref = ref_of(session, memory_id)
    record = next(r for r in session.store().records() if r["ref"] == ref)
    return (record.get("fields") or {}).get("superseded_by")


class FakeWarnings:
    def __init__(self, *lines):
        self.lines = list(lines)


class FakeSession:
    def __init__(self, name="w", refs=None, warnings=()):
        self.world = {"world": name}
        self.refs = dict(refs or {})
        self.warnings = FakeWarnings(*warnings)


class ScriptedClient:
    """recall_detail answers from {message: [ids] or None}; keeps the calls."""

    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def recall_detail(self, message, context=None):
        self.calls.append((message, context))
        answer = self.answers[message]
        return None if answer is None else {"results": [{"id": ident} for ident in answer]}


def scripted(answers):
    """A stand-in for tc.delivered: the ids written down for each message."""
    return lambda session, client, message, today=None: list(answers[message])


# ---------------------------------------------------------------- stage_specs

class StageSpecsTest(unittest.TestCase):
    DEFAULTS = list(stages_module.DEFAULT_STAGES)

    def test_without_options_it_is_the_gateways_default_list(self):
        self.assertEqual(tc.stage_specs(None), self.DEFAULTS)
        self.assertEqual(tc.stage_specs(None, None), self.DEFAULTS)

    def test_the_date_stage_stands_right_after_linked_with_its_options(self):
        options = {"mode": "only", "add": 3}
        specs = tc.stage_specs(options)
        at = self.DEFAULTS.index("linked")
        self.assertEqual(specs[at], "linked")
        self.assertEqual(specs[at + 1], {"mode": "only", "add": 3, "type": "date_range"})
        self.assertEqual(len(specs), len(self.DEFAULTS) + 1)
        self.assertEqual(specs[:at + 1] + specs[at + 2:], self.DEFAULTS)
        self.assertEqual(options, {"mode": "only", "add": 3})  # the caller's dict is left alone

    def test_options_that_are_empty_still_put_the_stage_in(self):
        # `--stage on` with no other option gives {}: that is "on", not "off"
        specs = tc.stage_specs({})
        self.assertIn({"type": "date_range"}, specs)
        self.assertEqual(specs.index({"type": "date_range"}), self.DEFAULTS.index("linked") + 1)

    def test_superseded_off_takes_that_stage_out_and_touches_nothing_else(self):
        specs = tc.stage_specs(None, "off")
        self.assertEqual(specs, [name for name in self.DEFAULTS if name != "superseded"])
        self.assertNotIn("superseded", specs)

    def test_a_superseded_mode_is_that_stage_with_the_mode_in_its_own_place(self):
        at = self.DEFAULTS.index("superseded")
        for mode in ("drop", "after"):
            specs = tc.stage_specs(None, mode)
            self.assertEqual(specs[at], {"type": "superseded", "mode": mode})
            self.assertEqual(specs[:at] + specs[at + 1:], self.DEFAULTS[:at] + self.DEFAULTS[at + 1:])

    def test_both_options_together(self):
        specs = tc.stage_specs({"add": 2}, "drop")
        self.assertIn({"type": "superseded", "mode": "drop"}, specs)
        self.assertIn({"add": 2, "type": "date_range"}, specs)
        self.assertEqual(specs[specs.index("linked") + 1], {"add": 2, "type": "date_range"})
        self.assertNotIn("superseded", specs)  # only the dict form of it is there
        self.assertEqual(tc.stage_specs({"add": 2}, "off").count("linked"), 1)

    def test_a_mode_for_a_gateway_without_that_stage_is_an_error(self):
        without = tuple(name for name in stages_module.DEFAULT_STAGES if name != "superseded")
        with mock.patch.object(stages_module, "DEFAULT_STAGES", without):
            for asked in ("drop", "after", "off"):
                with self.assertRaises(run.RunError, msg=asked) as context:
                    tc.stage_specs(None, asked)
                self.assertIn("superseded", str(context.exception))
            self.assertEqual(tc.stage_specs(None), list(without))  # asking for nothing is fine
            self.assertEqual(tc.stage_specs(None, None), list(without))

    def test_the_specs_are_what_the_gateway_is_built_from(self):
        def names(**options):
            with opened(base_world(), **options) as (session, client):
                return [type(stage).__name__ for stage in client.gateway.stages]

        dated = names(stage={"mode": "only"})
        self.assertEqual(dated.index("DateRange"), dated.index("Linked") + 1)
        self.assertEqual(dated.count("Superseded"), 1)
        plain = names(superseded="drop")
        self.assertEqual(plain[stages_module.DEFAULT_STAGES.index("superseded")], "Superseded")
        self.assertNotIn("DateRange", plain)
        self.assertNotIn("Superseded", names(superseded="off"))


# ---------------------------------------------------------------- readers

class ReadersTest(unittest.TestCase):
    def test_quotes_of_without_a_folder_is_nothing(self):
        self.assertEqual(tc.quotes_of(None, {"world": "w"}), {})
        self.assertEqual(tc.quotes_of("", {"world": "w"}), {})

    def test_quotes_of_reads_the_file_of_the_world(self):
        with temp_folder() as folder:
            write_json(os.path.join(folder, "w.json"), {"u01": {"replaces": "旧的话"}})
            write_json(os.path.join(folder, "other.json"), {"u09": {"replaces": "别的"}})
            self.assertEqual(tc.quotes_of(folder, {"world": "w"}), {"u01": {"replaces": "旧的话"}})

    def test_quotes_of_a_missing_file_is_an_error_not_an_empty_answer(self):
        with temp_folder() as folder:
            with self.assertRaises(OSError):
                tc.quotes_of(folder, {"world": "w"})

    def test_partials_of_reads_the_world_own_list(self):
        world = {"world": "w", "partials": [{"id": "p01"}]}
        self.assertEqual(tc.partials_of(world, None), [{"id": "p01"}])
        self.assertEqual(tc.partials_of(world, ""), [{"id": "p01"}])

    def test_partials_of_a_folder_replaces_the_world_list_and_works_without_one(self):
        with temp_folder() as folder:
            write_json(os.path.join(folder, "w.json"), [{"id": "p77"}])
            self.assertEqual(tc.partials_of({"world": "w", "partials": [{"id": "p01"}]}, folder), [{"id": "p77"}])
            self.assertEqual(tc.partials_of({"world": "w"}, folder), [{"id": "p77"}])

    def test_partials_of_without_any_list_stops(self):
        for world in ({"world": "w"}, {"world": "w", "partials": {"p01": 1}}):
            with self.assertRaises(SystemExit):
                tc.partials_of(world, None)

    def test_partials_of_a_folder_without_the_file_is_an_error(self):
        with temp_folder() as folder:
            with self.assertRaises(OSError):
                tc.partials_of({"world": "w", "partials": []}, folder)

    def test_worlds_of_checks_the_key_when_one_is_asked_for(self):
        with temp_folder() as root:
            world = base_world()
            world["updates"] = copy.deepcopy(UPDATES)
            split = write_split(root, world)
            self.assertEqual([w["world"] for w in tc.worlds_of(split, "updates")], ["fixture-demo"])
            self.assertEqual(len(tc.worlds_of(split, None)), 1)
            with self.assertRaises(SystemExit) as context:
                tc.worlds_of(split, "dated")
            self.assertIn("no 'dated' list", str(context.exception))
            world["updates"] = {"u01": 1}
            write_json(os.path.join(split, "fixture-demo.json"), world)
            with self.assertRaises(SystemExit):
                tc.worlds_of(split, "updates")

    def test_worlds_of_reads_every_file_in_name_order(self):
        with temp_folder() as root:
            split = write_split(root, full_world("b-world"), full_world("a-world"))
            self.assertEqual([w["world"] for w in tc.worlds_of(split, "dated")], ["a-world", "b-world"])

    def test_the_mean_leaves_out_what_is_not_defined(self):
        self.assertIsNone(tc._mean([]))
        self.assertIsNone(tc._mean([None, None]))
        self.assertEqual(tc._mean([1, None, 0]), 0.5)
        self.assertEqual(tc._mean([1, 0, 0]), 0.3333)  # four places


class LaterIdsTest(unittest.TestCase):
    def test_a_counter_far_above_the_worlds_own_ids_that_goes_on_across_uses(self):
        original = uuid.uuid4
        with tc.later_ids():
            first = [uuid.uuid4().int for _ in range(3)]
        with tc.later_ids():
            second = uuid.uuid4().int
        self.assertTrue(all(number > 1000000 for number in first + [second]))
        self.assertEqual(first, [first[0], first[0] + 1, first[0] + 2])
        self.assertEqual(second, first[2] + 1)  # never the same name twice, also across worlds
        self.assertIs(uuid.uuid4, original)
        self.assertNotEqual(uuid.uuid4(), uuid.uuid4())  # real random ids again

    def test_the_real_function_is_back_after_an_error(self):
        original = uuid.uuid4
        with self.assertRaises(ValueError):
            with tc.later_ids():
                raise ValueError("x")
        self.assertIs(uuid.uuid4, original)


# ---------------------------------------------------------------- delivered and the dated records

class DeliveredTest(unittest.TestCase):
    def test_names_the_ids_in_order_and_marks_the_unknown_ones(self):
        session = FakeSession(refs={"r1": "m001", "r2": "u01:new"})
        client = ScriptedClient({"hi": ["r2", "zzz", "r1"]})
        self.assertEqual(tc.delivered(session, client, "hi"), ["u01:new", "unknown:zzz", "m001"])

    def test_today_goes_into_the_context_only_when_given(self):
        session = FakeSession()
        client = ScriptedClient({"a": [], "b": []})
        tc.delivered(session, client, "a")
        tc.delivered(session, client, "b", "2026-10-20")
        self.assertEqual(client.calls, [("a", None), ("b", {"today": "2026-10-20"})])

    def test_a_failed_lookup_stops_the_run_and_names_the_world_and_the_last_reasons(self):
        session = FakeSession("world-x", warnings=["one", "two", "three", "four"])
        with self.assertRaises(run.RunError) as context:
            tc.delivered(session, ScriptedClient({"a": None}), "a")
        text = str(context.exception)
        self.assertIn("world-x", text)
        self.assertIn("two; three; four", text)
        self.assertNotIn("one", text)
        with self.assertRaises(run.RunError) as context:
            tc.delivered(FakeSession("world-y"), ScriptedClient({"a": None}), "a")
        self.assertIn("no reason logged", str(context.exception))


class DatedRecordTest(unittest.TestCase):
    CASE = {"id": "d01", "type": "date-only", "today": TODAY, "message": "上个月我都忙了些啥", "range": SEPTEMBER,
            "direct": ["m1", "m2"], "also_ok": ["m3"]}

    def record(self, delivered_refs, **changes):
        case = dict(self.CASE, **changes)
        session = FakeSession("w", refs={"r%d" % i: "m%d" % i for i in range(1, 10)})
        client = ScriptedClient({case["message"]: delivered_refs})
        return tc.dated_record(session, client, case), client

    def test_part_of_the_direct_memories_and_one_unrelated(self):
        record, client = self.record(["r1", "r3", "r9"])
        self.assertEqual(record["delivered"], ["m1", "m3", "m9"])
        self.assertEqual((record["recall"], record["all"]), (0.5, 0))
        self.assertEqual((record["items"], record["noise"], record["quiet"]), (3, 1, 0))  # m3 is also_ok, m9 is noise
        self.assertEqual((record["world"], record["id"], record["type"]), ("w", "d01", "date-only"))
        self.assertEqual(client.calls, [("上个月我都忙了些啥", {"today": TODAY})])

    def test_every_direct_memory_delivered_with_an_also_ok_one_besides(self):
        record, _ = self.record(["r2", "r1", "r3"])
        self.assertEqual((record["recall"], record["all"], record["noise"], record["items"]), (1.0, 1, 0, 3))

    def test_the_parsed_range_is_checked_against_the_label(self):
        record, _ = self.record(["r1"])
        self.assertEqual((record["range"], record["parsed"]), (SEPTEMBER, 1))
        record, _ = self.record(["r1"], range=["2026-09-01", "2026-09-29"])
        self.assertEqual((record["range"], record["parsed"]), (SEPTEMBER, 0))

    def test_a_sentence_with_no_date_reads_no_range(self):
        record, _ = self.record([], message="你好呀在吗", range=SEPTEMBER)
        self.assertEqual((record["range"], record["parsed"]), (None, 0))

    def test_no_direct_memory_means_no_recall_and_no_all_and_nothing_delivered_is_quiet(self):
        record, _ = self.record([], direct=[], also_ok=[])
        self.assertEqual((record["recall"], record["all"]), (None, None))
        self.assertEqual((record["items"], record["noise"], record["quiet"]), (0, 0, 1))
        record, _ = self.record(["r4"], direct=[], also_ok=[])
        self.assertEqual((record["noise"], record["quiet"]), (1, 0))

    def test_a_missing_also_ok_is_none(self):
        case = {key: value for key, value in self.CASE.items() if key != "also_ok"}
        session = FakeSession("w", refs={"r1": "m1", "r3": "m3"})
        record = tc.dated_record(session, ScriptedClient({case["message"]: ["r1", "r3"]}), case)
        self.assertEqual(record["noise"], 1)

    def test_parsed_range_reads_the_gateways_parser_for_the_given_day(self):
        self.assertEqual(tc.parsed_range("上个月我都忙了些啥", "2026-10-20"), SEPTEMBER)
        self.assertEqual(tc.parsed_range("上个月我都忙了些啥", "2026-12-05"), ["2026-11-01", "2026-11-30"])
        self.assertEqual(tc.parsed_range("昨天我吃了啥", "2026-10-20"), ["2026-10-19", "2026-10-19"])
        self.assertIsNone(tc.parsed_range("你好呀在吗", "2026-10-20"))


class DatedSummaryTest(unittest.TestCase):
    RECORDS = [
        {"type": "date-only", "parsed": 1, "recall": 0.5, "all": 0, "items": 3, "noise": 1, "quiet": 0},
        {"type": "date-only", "parsed": 0, "recall": 1.0, "all": 1, "items": 1, "noise": 0, "quiet": 0},
        {"type": "empty-range", "parsed": 1, "recall": None, "all": None, "items": 0, "noise": 0, "quiet": 1},
    ]

    def test_means_over_all_and_per_type_with_the_undefined_left_out(self):
        summary = tc.dated_summary(self.RECORDS)
        self.assertEqual(summary["all"], {"n": 3, "parsed": 0.6667, "recall": 0.75, "all": 0.5, "items": 1.3333,
                                          "noise": 0.3333, "quiet": 0.3333})
        self.assertEqual(summary["types"]["date-only"], {"n": 2, "parsed": 0.5, "recall": 0.75, "all": 0.5,
                                                         "items": 2.0, "noise": 0.5, "quiet": 0.0})
        self.assertEqual(summary["types"]["empty-range"], {"n": 1, "parsed": 1.0, "recall": None, "all": None,
                                                           "items": 0.0, "noise": 0.0, "quiet": 1.0})
        self.assertEqual(list(summary["types"]), list(tc.DATED_TYPES))
        self.assertEqual(summary["types"]["aside"]["n"], 0)
        self.assertIsNone(summary["types"]["aside"]["items"])

    def test_the_table_shows_percent_for_shares_and_a_dash_for_nothing(self):
        lines = tc.dated_table(tc.dated_summary(self.RECORDS)).split("\n")
        self.assertEqual(lines, [
            "| type | n | parsed | recall | all | items | noise | quiet |", "|---|---|---|---|---|---|---|---|",
            "| all | 3 | 66.7 | 75.0 | 50.0 | 1.33 | 0.33 | 33.3 |",
            "| date-only | 2 | 50.0 | 75.0 | 50.0 | 2.00 | 0.50 | 0.0 |",
            "| date-topic | 0 | - | - | - | - | - | - |",
            "| empty-range | 1 | 100.0 | - | - | 0.00 | 0.00 | 100.0 |",
            "| aside | 0 | - | - | - | - | - | - |"])


# ---------------------------------------------------------------- writing the new memories

class WriteNewTest(unittest.TestCase):
    def test_the_new_memory_is_one_more_in_the_store_named_after_its_item(self):
        world = full_world()
        with opened(world) as (session, client):
            before = len(list(session.store().items()))
            ref = tc.write_new(session, client, world["updates"][0])
            items = {r: (text, date) for r, text, date in session.store().items()}
            self.assertEqual(len(items), before + 1)
            self.assertEqual(items[ref], (UPDATES[0]["new"]["text"], "2026-10-20"))
            self.assertEqual(session.refs[ref], "u01:new")
            self.assertNotIn(ref, [ref_of(session, mid) for mid in world["memories"]])

    def test_each_new_memory_gets_a_name_of_its_own_and_none_of_a_world_memory(self):
        world = full_world()
        with opened(world) as (session, client):
            first = tc.write_new(session, client, world["updates"][0])
            second = tc.write_new(session, client, world["updates"][1])
            self.assertEqual(len({first, second, *session.refs}), len(world["memories"]) + 2)
            self.assertLess(first, second)  # the counter goes up, so a later memory sorts later in ties

    def test_a_status_other_than_saved_stops_the_run(self):
        world = full_world()
        with opened(world) as (session, client):
            fake = types.SimpleNamespace(remember_messages=lambda messages: "skipped")
            with self.assertRaises(run.RunError) as context:
                tc.write_new(session, fake, world["updates"][0])
        self.assertIn("fixture-demo/u01", str(context.exception))
        self.assertIn("'skipped'", str(context.exception))

    def test_a_write_that_adds_nothing_or_two_memories_stops_the_run(self):
        world = full_world()
        with opened(world) as (session, client):
            nothing = types.SimpleNamespace(remember_messages=lambda messages: "saved")
            with self.assertRaises(run.RunError) as context:
                tc.write_new(session, nothing, world["updates"][0])
            self.assertIn("0 memories appeared, 1 expected", str(context.exception))

            def two(messages):
                client.remember_messages(messages)
                return client.remember_messages([{"role": "user", "content": "另一条完全不同的记忆内容在这里",
                                                  "time": "2026-10-30"}])

            with self.assertRaises(run.RunError) as context:
                tc.write_new(session, types.SimpleNamespace(remember_messages=two), world["updates"][0])
            self.assertIn("2 memories appeared, 1 expected", str(context.exception))


class MakeClientTest(unittest.TestCase):
    def test_clients_are_kept_by_their_settings_and_the_world_is_written_once(self):
        world = base_world()
        with opened(world) as (session, first):
            self.assertIs(tc.make_client(session, 8), first)
            other = tc.make_client(session, 8, superseded="drop")
            self.assertIsNot(other, first)
            self.assertIs(tc.make_client(session, 8, superseded="drop"), other)
            self.assertIsNot(tc.make_client(session, 8, {"mode": "only"}), first)
            self.assertIsNot(tc.make_client(session, 3), first)
            self.assertEqual(len(list(session.store().items())), len(world["memories"]))
            self.assertEqual(len(session.refs), len(world["memories"]))


class MarkedIdsTest(unittest.TestCase):
    def test_names_the_marked_memory_and_its_replacement(self):
        world = full_world()
        with opened(world) as (session, client):
            self.assertEqual(tc.marked_ids(session), {})
            new = tc.write_new(session, client, world["updates"][0])
            session.store().set_fields(ref_of(session, "m001"), {"superseded_by": new})
            session.store().set_fields(ref_of(session, "m003"), {"superseded_by": "nobody"})
            self.assertEqual(tc.marked_ids(session), {"m001": "u01:new", "m003": "nobody"})


class WriteItemsTest(unittest.TestCase):
    def test_marks_none_writes_the_new_memories_and_marks_nothing(self):
        world = full_world()
        with opened(world) as (session, client):
            state = tc.write_items(session, client, world["updates"], "none", {})
            self.assertEqual(state, {"u01": {"marked": "none", "also_marked": []},
                                     "u02": {"marked": "none", "also_marked": []}})
            self.assertEqual(tc.marked_ids(session), {})
            self.assertEqual(len(list(session.store().items())), len(world["memories"]) + 2)
            self.assertEqual({session.refs[r] for r in session.refs if session.refs[r].endswith(":new")},
                             {"u01:new", "u02:new"})
            self.assertIsNone(mark_of(session, "m001"))

    def test_marks_oracle_marks_the_old_memory_of_the_items_the_oracle_picks(self):
        world = full_world()
        with opened(world) as (session, client):
            state = tc.write_items(session, client, world["updates"], "oracle", {},
                                   oracle=lambda item: item["type"] == "change")
            self.assertEqual(state["u01"], {"marked": "right", "also_marked": []})
            self.assertEqual(state["u02"], {"marked": "none", "also_marked": []})
            self.assertEqual(mark_of(session, "m001"), ref_of(session, "u01:new"))  # through the store
            self.assertIsNone(mark_of(session, "m006"))
            self.assertEqual(tc.marked_ids(session), {"m001": "u01:new"})

    def test_marks_oracle_marks_every_item_without_an_oracle_function(self):
        world = full_world()
        with opened(world) as (session, client):
            state = tc.write_items(session, client, world["updates"], "oracle", {})
            self.assertEqual([state[i]["marked"] for i in ("u01", "u02")], ["right", "right"])
            self.assertEqual(tc.marked_ids(session), {"m001": "u01:new", "m006": "u02:new"})

    def test_the_oldest_new_memory_is_written_first(self):
        world = full_world()
        items = list(reversed(world["updates"]))  # u02 (10-21) listed before u01 (10-20)
        with opened(world) as (session, client):
            tc.write_items(session, client, items, "none", {})
            self.assertLess(ref_of(session, "u01:new"), ref_of(session, "u02:new"))

    def test_quotes_mark_what_the_gateway_finds_and_the_label_says_whether_it_was_the_old_memory(self):
        world = full_world()
        world["updates"].append({"id": "u03", "type": "change", "old": "m003", "said": "x", "why": "x",
                                 "new": {"text": "年糕搬去了外地的亲戚家", "date": "2026-10-22"}, "asks": ["a", "b"]})
        world["updates"].append({"id": "u04", "type": "change", "old": "m008", "said": "x", "why": "x",
                                 "new": {"text": "主人膝盖受了伤暂时不出门", "date": "2026-10-23"},
                                 "asks": ["a", "b"]})
        memories = world["memories"]
        quotes = {"u01": {"replaces": memories["m001"]["text"]},     # names the old memory: right
                  "u02": {"replaces": memories["m010"]["text"]},     # names another memory: wrong
                  "u03": {"replaces": "火星上的矿泉水瓶子"},         # names nothing that is stored: none
                  # u04: no quote at all: none
                  }
        with opened(world, replace=True) as (session, client):
            state = tc.write_items(session, client, world["updates"], "quotes-folder", quotes)
            self.assertEqual(state["u01"], {"marked": "right", "also_marked": []})
            self.assertEqual(state["u02"], {"marked": "wrong", "also_marked": ["m010"]})
            self.assertEqual(state["u03"], {"marked": "none", "also_marked": []})
            self.assertEqual(state["u04"], {"marked": "none", "also_marked": []})
            self.assertEqual(mark_of(session, "m001"), ref_of(session, "u01:new"))  # through the store
            self.assertEqual(mark_of(session, "m010"), ref_of(session, "u02:new"))
            self.assertIsNone(mark_of(session, "m006"))  # u02's own old memory stays unmarked
            self.assertIsNone(mark_of(session, "m003"))
            self.assertIsNone(mark_of(session, "m008"))
            self.assertEqual(tc.marked_ids(session), {"m001": "u01:new", "m010": "u02:new"})

    def test_an_empty_quote_is_not_sent(self):
        world = full_world()
        sent = []
        with opened(world, replace=True) as (session, client):
            real = client.remember_messages
            client.remember_messages = lambda messages: (sent.extend(messages), real(messages))[1]
            tc.write_items(session, client, world["updates"], "quotes-folder",
                           {"u01": {"replaces": ""}, "u02": {"replaces": world["memories"]["m006"]["text"]}})
        self.assertNotIn("replaces", sent[0])
        self.assertEqual(sent[1]["replaces"], [world["memories"]["m006"]["text"]])

    def test_a_gateway_without_the_replace_policy_ignores_the_quotes(self):
        world = full_world()
        with opened(world, replace=False) as (session, client):
            state = tc.write_items(session, client, world["updates"], "quotes-folder",
                                   {"u01": {"replaces": world["memories"]["m001"]["text"]}})
            self.assertEqual(state["u01"]["marked"], "none")
            self.assertEqual(tc.marked_ids(session), {})

    def test_the_label_follows_the_marks_in_the_store(self):
        world = full_world()
        new = "u01:new"
        cases = [({"m001": new}, {"marked": "right", "also_marked": []}),
                 ({"m001": new, "m002": new}, {"marked": "right", "also_marked": ["m002"]}),
                 ({"m002": new}, {"marked": "wrong", "also_marked": ["m002"]}),
                 ({"m001": "u02:new"}, {"marked": "none", "also_marked": []}),  # marked, but by another item's memory
                 ({}, {"marked": "none", "also_marked": []})]
        for marks, expected in cases:
            with self.subTest(marks=marks), opened(world) as (session, client):
                with mock.patch.object(tc, "marked_ids", return_value=marks):
                    state = tc.write_items(session, client, world["updates"][:1], "none", {})
                self.assertEqual(state["u01"], expected)


# ---------------------------------------------------------------- run_updates

def updates_of(result, kind):
    return result["summary"][kind]


class RunUpdatesTest(unittest.TestCase):
    """The tiny world: for u01 (change) the new memory shares no word with the asks, so a keyword lookup finds only
    the old memory m001; for u02 (refine) it does, so both are found."""

    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.TemporaryDirectory(prefix="timecases-test-", ignore_cleanup_errors=True)
        cls.split = write_split(cls.root.name, full_world())
        cls.cache = {}

    @classmethod
    def tearDownClass(cls):
        cls.root.cleanup()

    def measure(self, marks, superseded=None):
        key = (marks, superseded)
        if key not in self.cache:
            self.cache[key] = tc.run_updates(self.split, "sqlite", None, None, 8, marks, superseded)
        return self.cache[key]

    def delivered_of(self, result):
        return {ask["id"]: ask["delivered"] for ask in result["asks"]}

    def test_without_marks_the_stale_memory_comes_alone(self):
        for superseded in (None, "off", "drop", "after"):
            with self.subTest(superseded=superseded):
                result = self.measure("none", superseded)
                self.assertEqual(self.delivered_of(result)["u01.1"], ["m002", "m001"])
                change = updates_of(result, "change")
                self.assertEqual((change["n"], change["new"], change["old"], change["stale_only"]), (2, 0.0, 1.0, 1.0))
                self.assertEqual((change["old_first"], change["both"], change["items"]), (0.0, 0.0, 2.0))
                self.assertEqual(result["summary"]["marks"]["change"], {"n": 1, "right": 0, "wrong": 0, "none": 1})

    def test_the_refine_item_is_the_same_whatever_the_marks_and_the_stage(self):
        reference = None
        for marks, superseded in (("none", None), ("oracle", None), ("oracle", "off"), ("oracle", "drop"),
                                  ("oracle", "after")):
            with self.subTest(marks=marks, superseded=superseded):
                result = self.measure(marks, superseded)
                got = {k: v for k, v in self.delivered_of(result).items() if k.startswith("u02")}
                self.assertEqual(got, {"u02.1": ["u02:new", "m007", "m006"], "u02.2": ["u02:new"]})
                refine = updates_of(result, "refine")
                self.assertEqual((refine["n"], refine["new"], refine["old"], refine["stale_only"]), (2, 1.0, 0.5, 0.0))
                self.assertEqual((refine["both"], refine["old_first"], refine["items"]), (0.5, 0.0, 2.0))
                self.assertEqual(result["summary"]["marks"]["refine"], {"n": 1, "right": 0, "wrong": 0, "none": 1})
                reference = reference or refine
                self.assertEqual(refine, reference)

    def test_oracle_marks_without_the_stage_change_nothing_but_the_label(self):
        for superseded in ("off",):
            result = self.measure("oracle", superseded)
            self.assertEqual(result["summary"]["marks"]["change"], {"n": 1, "right": 1, "wrong": 0, "none": 0})
            self.assertEqual(self.delivered_of(result)["u01.1"], ["m002", "m001"])
            self.assertEqual(updates_of(result, "change")["stale_only"], 1.0)

    def test_with_marks_and_drop_the_old_memory_is_not_delivered(self):
        result = self.measure("oracle", "drop")
        self.assertEqual(self.delivered_of(result)["u01.1"], ["m002"])
        self.assertEqual(self.delivered_of(result)["u01.2"], ["m002"])
        change = updates_of(result, "change")
        self.assertEqual((change["old"], change["stale_only"], change["both"], change["old_first"]), (0.0, 0.0, 0.0, 0.0))
        self.assertEqual((change["new"], change["items"]), (0.0, 1.0))  # the new one was never found by the ask
        self.assertEqual(result["summary"]["marks"]["change"], {"n": 1, "right": 1, "wrong": 0, "none": 0})

    def test_with_marks_and_after_the_new_memory_stands_before_the_old_one(self):
        for superseded in (None, "after"):  # None is the gateway's own: the same stage, mode after
            with self.subTest(superseded=superseded):
                result = self.measure("oracle", superseded)
                got = self.delivered_of(result)
                for name in ("u01.1", "u01.2"):
                    self.assertIn("u01:new", got[name])
                    self.assertIn("m001", got[name])
                    self.assertLess(got[name].index("u01:new"), got[name].index("m001"))
                change = updates_of(result, "change")
                self.assertEqual((change["new"], change["old"], change["both"], change["stale_only"]), (1.0, 1.0, 1.0, 0.0))
                self.assertEqual((change["old_first"], change["items"]), (0.0, 3.0))

    def test_the_records(self):
        result = self.measure("oracle", "after")
        self.assertEqual([a["id"] for a in result["asks"]], ["u01.1", "u01.2", "u02.1", "u02.2"])
        first = dict(result["asks"][0])
        # (the order of the three depends on where the stage `superseded` stands in the default list)
        self.assertCountEqual(first["delivered"], ["u01:new", "m002", "m001"])
        self.assertLess(first["delivered"].index("u01:new"), first["delivered"].index("m001"))
        del first["delivered"]
        self.assertEqual(first, {"world": "fixture-demo", "id": "u01.1", "type": "change", "new": 1, "old": 1,
                                 "stale_only": 0, "old_first": 0, "both": 1, "items": 3})
        self.assertEqual(result["items"], [
            {"marked": "right", "also_marked": [], "world": "fixture-demo", "id": "u01", "type": "change"},
            {"marked": "none", "also_marked": [], "world": "fixture-demo", "id": "u02", "type": "refine"}])
        self.assertEqual(result["settings"], {"backend": "sqlite", "limit": 8, "marks": "oracle",
                                              "superseded": "after", "split": "dev"})

    def test_marks_from_a_folder_of_quotes(self):
        world = full_world()
        with temp_folder() as folder:
            quotes = os.path.join(folder, "quotes")
            write_json(os.path.join(quotes, "fixture-demo.json"),
                       {"u01": {"replaces": world["memories"]["m001"]["text"]},
                        "u02": {"replaces": world["memories"]["m010"]["text"]}})
            result = tc.run_updates(self.split, "sqlite", None, None, 8, quotes, "after")
        self.assertEqual(result["settings"]["marks"], "quotes")  # the folder is not written into the result
        self.assertEqual([(i["id"], i["marked"], i["also_marked"]) for i in result["items"]],
                         [("u01", "right", []), ("u02", "wrong", ["m010"])])
        self.assertEqual(result["summary"]["marks"]["change"], {"n": 1, "right": 1, "wrong": 0, "none": 0})
        self.assertEqual(result["summary"]["marks"]["refine"], {"n": 1, "right": 0, "wrong": 1, "none": 0})
        got = self.delivered_of(result)
        self.assertLess(got["u01.1"].index("u01:new"), got["u01.1"].index("m001"))  # the quote worked as a mark

    def test_the_asks_carry_no_today(self):
        # the asks of updates and partials are looked up as they are; only dated and regular set a "today"
        contexts = []
        original = tc.LocalClient.recall_detail

        def spy(client, query, *args, **kwargs):
            contexts.append((args, kwargs.get("context")))
            return original(client, query, *args, **kwargs)

        with temp_folder() as root:
            split = write_split(root, full_world())
            with mock.patch.object(tc.LocalClient, "recall_detail", spy):
                tc.run_updates(split, "sqlite", None, None, 8, "none")
                tc.run_partials(split, "sqlite", None, None, 8, "none")
        self.assertEqual(len(contexts), 5)  # four asks of two updates, one of the partial
        self.assertEqual(contexts, [((), None)] * 5)

    def test_the_limit_is_what_the_gateway_is_asked_for(self):
        with temp_folder() as root:
            split = write_split(root, full_world())
            result = tc.run_updates(split, "sqlite", None, None, 1, "none")
        self.assertEqual(result["settings"]["limit"], 1)
        self.assertEqual({a["id"]: a["delivered"] for a in result["asks"]},
                         {"u01.1": ["m002"], "u01.2": ["m002"], "u02.1": ["u02:new"], "u02.2": ["u02:new"]})

    def test_a_folder_without_the_file_of_a_world_is_an_error(self):
        with temp_folder() as folder:
            with self.assertRaises(OSError):
                tc.run_updates(self.split, "sqlite", None, None, 8, folder)

    def test_every_world_is_measured_on_a_store_of_its_own(self):
        with temp_folder() as root:
            split = write_split(root, full_world("w-a"), full_world("w-b"))
            result = tc.run_updates(split, "sqlite", None, None, 8, "oracle", "drop")
        self.assertEqual([(a["world"], a["id"]) for a in result["asks"]],
                         [(w, i) for w in ("w-a", "w-b") for i in ("u01.1", "u01.2", "u02.1", "u02.2")])
        self.assertEqual({a["id"]: a["delivered"] for a in result["asks"] if a["world"] == "w-a"},
                         {a["id"]: a["delivered"] for a in result["asks"] if a["world"] == "w-b"})
        self.assertEqual(result["summary"]["marks"]["change"], {"n": 2, "right": 2, "wrong": 0, "none": 0})
        self.assertEqual(result["summary"]["change"]["n"], 4)

    def test_a_world_without_the_list_stops_the_run(self):
        with temp_folder() as root:
            split = write_split(root, base_world())
            with self.assertRaises(SystemExit):
                tc.run_updates(split, "sqlite", None, None, 8, "none")


class UpdatesArithmeticTest(unittest.TestCase):
    """The numbers of one run worked out by hand over a scripted lookup (the stores only do the writing)."""

    ASKS = {"冰淇淋": ["u01:new", "m001"],       # new and old, new ahead
            "吃冰淇淋的事": ["m001"],              # the old one alone: stale only
            "咖啡机": ["m006", "u02:new"],        # both, the old one ahead
            "咖啡机水箱": []}                      # nothing

    def run_it(self, marks="oracle"):
        with temp_folder() as root:
            split = write_split(root, full_world())
            with mock.patch.object(tc, "delivered", scripted(self.ASKS)):
                return tc.run_updates(split, "sqlite", None, None, 8, marks)

    def test_asks_and_groups(self):
        result = self.run_it()
        rows = {a["id"]: a for a in result["asks"]}
        self.assertEqual((rows["u01.1"]["new"], rows["u01.1"]["old"], rows["u01.1"]["stale_only"],
                          rows["u01.1"]["old_first"], rows["u01.1"]["both"], rows["u01.1"]["items"]), (1, 1, 0, 0, 1, 2))
        self.assertEqual((rows["u01.2"]["new"], rows["u01.2"]["old"], rows["u01.2"]["stale_only"],
                          rows["u01.2"]["old_first"], rows["u01.2"]["both"], rows["u01.2"]["items"]), (0, 1, 1, 0, 0, 1))
        self.assertEqual((rows["u02.1"]["new"], rows["u02.1"]["old"], rows["u02.1"]["stale_only"],
                          rows["u02.1"]["old_first"], rows["u02.1"]["both"], rows["u02.1"]["items"]), (1, 1, 0, 1, 1, 2))
        self.assertEqual((rows["u02.2"]["new"], rows["u02.2"]["old"], rows["u02.2"]["stale_only"],
                          rows["u02.2"]["old_first"], rows["u02.2"]["both"], rows["u02.2"]["items"]), (0, 0, 0, 0, 0, 0))
        self.assertEqual(result["summary"]["change"], {"n": 2, "new": 0.5, "old": 1.0, "stale_only": 0.5,
                                                       "old_first": 0.0, "both": 0.5, "items": 1.5})
        self.assertEqual(result["summary"]["refine"], {"n": 2, "new": 0.5, "old": 0.5, "stale_only": 0.0,
                                                       "old_first": 0.5, "both": 0.5, "items": 1.0})

    def test_the_marks_counts(self):
        marks = self.run_it("oracle")["summary"]["marks"]
        self.assertEqual(marks, {"change": {"n": 1, "right": 1, "wrong": 0, "none": 0},
                                 "refine": {"n": 1, "right": 0, "wrong": 0, "none": 1}})
        marks = self.run_it("none")["summary"]["marks"]
        self.assertEqual(marks["change"], {"n": 1, "right": 0, "wrong": 0, "none": 1})

    def test_the_table(self):
        lines = tc.updates_table(self.run_it()["summary"]).split("\n")
        self.assertEqual(lines, [
            "| type | n | new | old | stale only | old first | both | items |", "|---|---|---|---|---|---|---|---|",
            "| change | 2 | 50.0 | 100.0 | 50.0 | 0.0 | 50.0 | 1.50 |",
            "| refine | 2 | 50.0 | 50.0 | 0.0 | 50.0 | 50.0 | 1.00 |",
            "marks on change items: 1 right, 0 wrong, 0 none (of 1)",
            "marks on refine items: 0 right, 0 wrong, 1 none (of 1)"])

    def test_an_item_marked_right_and_also_wrong_counts_in_both_columns(self):
        # pins what the summary does today: an item whose old memory is marked right AND another memory is marked
        # as replaced by its new memory is one `right` and one `wrong`, so right + wrong + none can exceed n
        state = {"u01": {"marked": "right", "also_marked": ["m002"]}, "u02": {"marked": "none", "also_marked": []}}
        with temp_folder() as root:
            split = write_split(root, full_world())
            with mock.patch.object(tc, "delivered", scripted(self.ASKS)), \
                    mock.patch.object(tc, "write_items", return_value=state):
                result = tc.run_updates(split, "sqlite", None, None, 8, "none")
        self.assertEqual(result["summary"]["marks"]["change"], {"n": 1, "right": 1, "wrong": 1, "none": 0})
        self.assertEqual(result["items"][0]["also_marked"], ["m002"])


# ---------------------------------------------------------------- run_partials

class RunPartialsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.TemporaryDirectory(prefix="timecases-test-", ignore_cleanup_errors=True)
        cls.split = write_split(cls.root.name, full_world())

    @classmethod
    def tearDownClass(cls):
        cls.root.cleanup()

    def measure(self, marks, superseded=None, folder=None):
        return tc.run_partials(self.split, "sqlite", None, None, 8, marks, superseded, folder)

    def test_without_marks_the_two_fact_memory_is_kept_and_the_new_one_is_not_found(self):
        for superseded in (None, "drop", "after"):
            with self.subTest(superseded=superseded):
                result = self.measure("none", superseded)
                self.assertEqual(result["cases"][0]["delivered"], ["m008"])
                self.assertEqual(result["summary"], {"n": 1, "marked": 0, "kept": 1.0, "new": 0.0, "new_first": 0.0,
                                                     "items": 1.0})

    def test_marked_and_dropped_the_memory_with_the_fact_that_stayed_true_is_lost(self):
        result = self.measure("oracle", "drop")
        delivered = result["cases"][0]["delivered"]
        self.assertNotIn("m008", delivered)
        self.assertEqual(result["summary"], {"n": 1, "marked": 1, "kept": 0.0, "new": 0.0, "new_first": 0.0,
                                             "items": float(len(delivered))})

    def test_marked_and_after_both_are_delivered_the_new_one_first(self):
        for superseded in (None, "after"):
            with self.subTest(superseded=superseded):
                result = self.measure("oracle", superseded)
                self.assertEqual(result["cases"][0]["delivered"], ["p01:new", "m008"])
                self.assertEqual(result["summary"], {"n": 1, "marked": 1, "kept": 1.0, "new": 1.0, "new_first": 1.0,
                                                     "items": 2.0})

    def test_marked_with_the_stage_off_keeps_the_old_memory_and_has_no_new_one(self):
        result = self.measure("oracle", "off")
        self.assertEqual(result["cases"][0]["delivered"], ["m008"])
        self.assertEqual(result["summary"]["marked"], 1)

    def test_the_record_and_the_settings(self):
        result = self.measure("oracle", "after")
        self.assertEqual(result["cases"][0], {"world": "fixture-demo", "id": "p01", "delivered": ["p01:new", "m008"],
                                              "marked": "right", "kept": 1, "new": 1, "new_first": 1, "items": 2})
        self.assertEqual(result["settings"], {"backend": "sqlite", "limit": 8, "marks": "oracle",
                                              "superseded": "after", "split": "dev"})

    def test_the_cases_may_come_from_a_folder_instead_of_the_world(self):
        world = full_world()
        del world["partials"]
        other = [{"id": "p77", "old": "m003", "said": "x", "why": "x", "changed": "a", "kept": "b", "ask": "年糕",
                  "new": {"text": "年糕搬去了外地的亲戚家", "date": "2026-10-22"}}]
        with temp_folder() as root:
            split = write_split(root, world)
            write_json(os.path.join(root, "p", "fixture-demo.json"), other)
            result = tc.run_partials(split, "sqlite", None, None, 8, "oracle", "after", os.path.join(root, "p"))
        self.assertEqual([r["id"] for r in result["cases"]], ["p77"])
        self.assertEqual(result["cases"][0]["marked"], "right")

    def test_marks_from_a_folder_of_quotes(self):
        world = full_world()
        with temp_folder() as folder:
            write_json(os.path.join(folder, "fixture-demo.json"), {"p01": {"replaces": world["memories"]["m008"]["text"]}})
            result = self.measure(folder, "after")
        self.assertEqual(result["settings"]["marks"], "quotes")
        self.assertEqual((result["cases"][0]["marked"], result["summary"]["marked"]), ("right", 1))

    def test_a_quote_that_hits_another_memory_is_not_a_right_mark(self):
        world = full_world()
        with temp_folder() as folder:
            write_json(os.path.join(folder, "fixture-demo.json"), {"p01": {"replaces": world["memories"]["m010"]["text"]}})
            result = self.measure(folder, "after")
        self.assertEqual(result["cases"][0]["marked"], "wrong")
        self.assertEqual(result["summary"]["marked"], 0)  # `marked` counts the right marks only

    def test_a_world_without_partials_and_no_folder_stops_the_run(self):
        world = base_world()
        with temp_folder() as root:
            split = write_split(root, world)
            with self.assertRaises(SystemExit):
                tc.run_partials(split, "sqlite", None, None, 8, "none")


class PartialsArithmeticTest(unittest.TestCase):
    ASKS = {"a": ["p01:new", "m008"],   # both, new ahead
            "b": [],                    # nothing
            "c": ["m005", "p03:new"]}   # both, the old one ahead

    def world(self):
        world = full_world()
        template = world["partials"][0]
        world["partials"] = [dict(copy.deepcopy(template), id="p0%d" % n, old=old, ask=ask,
                                  new={"text": "主人新的第%d件事发生了" % n, "date": "2026-10-2%d" % n})
                             for n, old, ask in ((1, "m008", "a"), (2, "m003", "b"), (3, "m005", "c"))]
        return world

    def run_it(self, marks="oracle"):
        with temp_folder() as root:
            split = write_split(root, self.world())
            with mock.patch.object(tc, "delivered", scripted(self.ASKS)):
                return tc.run_partials(split, "sqlite", None, None, 8, marks)

    def test_records_and_summary(self):
        result = self.run_it()
        rows = {r["id"]: r for r in result["cases"]}
        self.assertEqual([(rows[i]["kept"], rows[i]["new"], rows[i]["new_first"], rows[i]["items"])
                          for i in ("p01", "p02", "p03")], [(1, 1, 1, 2), (0, 0, 0, 0), (1, 1, 0, 2)])
        self.assertEqual(result["summary"], {"n": 3, "marked": 3, "kept": 0.6667, "new": 0.6667, "new_first": 0.3333,
                                             "items": 1.3333})

    def test_marked_counts_only_the_right_marks(self):
        self.assertEqual(self.run_it("none")["summary"]["marked"], 0)

    def test_the_table(self):
        lines = tc.partials_table(self.run_it()["summary"]).split("\n")
        self.assertEqual(lines, ["| n | marked | kept | new | new first | items |", "|---|---|---|---|---|---|",
                                 "| 3 | 3 | 66.7 | 66.7 | 33.3 | 1.33 |"])


# ---------------------------------------------------------------- run_dated

class RunDatedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        world = full_world()
        world["dated"][3]["range"] = ["2026-09-01", "2026-09-29"]  # d06: a label the parser does not agree with
        cls.root = tempfile.TemporaryDirectory(prefix="timecases-test-", ignore_cleanup_errors=True)
        cls.split = write_split(cls.root.name, world)
        cls.cache = {}

    @classmethod
    def tearDownClass(cls):
        cls.root.cleanup()

    def measure(self, stage):
        key = json.dumps(stage, sort_keys=True)
        if key not in self.cache:
            self.cache[key] = tc.run_dated(self.split, "sqlite", None, None, 8, stage)
        return self.cache[key]

    def by_id(self, result):
        return {c["id"]: c for c in result["cases"]}

    def test_the_gateways_own_stages_do_not_know_the_date_of_the_sentence(self):
        result = self.measure(None)
        got = self.by_id(result)
        self.assertEqual(got["d03"]["delivered"], [])  # the keyword store finds nothing for it
        self.assertEqual(got["d03"]["quiet"], 1)
        self.assertEqual(got["d01"]["delivered"], ["m004"])

    def test_with_the_stage_on_the_memories_of_that_month_come(self):
        got = self.by_id(self.measure({}))
        self.assertEqual(set(got["d03"]["delivered"]), {"m004", "m005", "m012"})
        self.assertEqual((got["d03"]["recall"], got["d03"]["all"]), (1.0, 1))
        self.assertEqual(got["d03"]["noise"], 2)  # m005 and m012 are not in its labels
        self.assertEqual(got["d05"]["delivered"], [])  # an empty range stays empty

    def test_the_stage_options_reach_the_stage(self):
        plain, only = self.by_id(self.measure({})), self.by_id(self.measure({"mode": "only"}))
        self.assertIn("m007", plain["d06"]["delivered"])        # a memory of another month, found by the words
        self.assertNotIn("m007", only["d06"]["delivered"])      # mode only: the range alone
        added = self.by_id(self.measure({"add": 3, "add_when": "always", "add_for": "any"}))
        self.assertEqual(set(added["d01"]["delivered"]), {"m004", "m005", "m012"})  # more than {} gives
        self.assertEqual(self.by_id(self.measure({}))["d01"]["delivered"], ["m004"])

    def test_the_records_and_the_summary(self):
        result = self.measure({})
        self.assertEqual([c["id"] for c in result["cases"]], ["d01", "d03", "d05", "d06"])
        self.assertEqual([c["parsed"] for c in result["cases"]], [1, 1, 1, 0])
        self.assertEqual(self.by_id(result)["d06"]["range"], SEPTEMBER)  # what the parser read, not the label
        self.assertEqual(result["settings"], {"backend": "sqlite", "limit": 8, "stage": {}, "split": "dev"})
        summary = result["summary"]
        self.assertEqual(summary["all"]["n"], 4)
        self.assertEqual(summary["all"]["parsed"], 0.75)
        self.assertEqual({t: g["n"] for t, g in summary["types"].items()},
                         {"date-only": 1, "date-topic": 1, "empty-range": 1, "aside": 1})
        self.assertIsNone(summary["types"]["empty-range"]["recall"])
        self.assertEqual(summary["types"]["aside"]["parsed"], 0.0)
        self.assertEqual(summary, tc.dated_summary(result["cases"]))

    def test_the_settings_say_which_stage_was_on(self):
        self.assertIsNone(self.measure(None)["settings"]["stage"])
        self.assertEqual(self.measure({"mode": "only"})["settings"]["stage"], {"mode": "only"})

    def test_a_world_without_dated_stops_the_run(self):
        with temp_folder() as root:
            split = write_split(root, base_world())
            with self.assertRaises(SystemExit):
                tc.run_dated(split, "sqlite", None, None, 8, None)


# ---------------------------------------------------------------- run_regular

class RunRegularTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.TemporaryDirectory(prefix="timecases-test-", ignore_cleanup_errors=True)
        cls.split = write_split(cls.root.name, base_world())

    @classmethod
    def tearDownClass(cls):
        cls.root.cleanup()

    def measure(self, stage=None, superseded=None, after=1, split=None):
        return tc.run_regular(split or self.split, "sqlite", None, None, 8, stage, superseded, after)

    def test_with_nothing_marked_the_stage_on_or_off_gives_the_same_records(self):
        reference = self.measure()["cases"]
        self.assertEqual([c["id"] for c in reference], ["r01", "r02", "r03", "n01", "n02", "f01", "f02", "q01"])
        for superseded in ("off", "drop", "after"):
            with self.subTest(superseded=superseded):
                self.assertEqual(self.measure(superseded=superseded)["cases"], reference)

    def test_the_cases_are_run_with_the_settings_of_run_py_and_summed_by_it(self):
        result = self.measure()
        self.assertEqual(result["summary"], run.summarize(result["cases"]))
        self.assertEqual(result["summary"]["all"]["n"], 8)
        first = result["cases"][0]
        self.assertEqual((first["world"], first["id"], first["type"], first["profile"]),
                         ("fixture-demo", "r01", "remark-assoc", "broad"))
        self.assertEqual(first["final"], ["m001"])
        self.assertEqual(result["settings"], {"backend": "sqlite", "limit": 8, "stage": None, "superseded": None,
                                              "today_after": 1, "split": "dev"})

    def test_the_options_reach_the_gateway(self):
        with mock.patch.object(tc, "stage_specs", wraps=tc.stage_specs) as spy:
            result = self.measure({"mode": "only"}, "drop", 2)
        spy.assert_called_once_with({"mode": "only"}, "drop")
        self.assertEqual(result["settings"]["stage"], {"mode": "only"})
        self.assertEqual((result["settings"]["superseded"], result["settings"]["today_after"]), ("drop", 2))

    def test_today_is_the_given_number_of_days_after_the_latest_memory_in_every_lookup(self):
        original = tc.LocalClient.recall_detail
        for after, today in ((1, "2026-10-13"), (0, "2026-10-12"), (5, "2026-10-17")):
            contexts = []

            def spy(client, query, *args, **kwargs):
                contexts.append(kwargs.get("context"))
                return original(client, query, *args, **kwargs)

            with self.subTest(after=after), mock.patch.object(tc.LocalClient, "recall_detail", spy):
                self.measure(after=after)
            self.assertGreaterEqual(len(contexts), 8)
            self.assertEqual(contexts, [{"today": today}] * len(contexts))

    def test_today_follows_the_latest_memory_of_each_world(self):
        late = base_world()
        late["world"] = "later-world"
        late["memories"]["m009"]["date"] = "2026-11-02"
        seen = []
        original = tc.LocalClient.recall_detail

        def spy(client, query, *args, **kwargs):
            seen.append(kwargs["context"]["today"])
            return original(client, query, *args, **kwargs)

        with temp_folder() as root:
            split = write_split(root, base_world(), late)
            with mock.patch.object(tc.LocalClient, "recall_detail", spy):
                self.measure(split=split)
        self.assertEqual(set(seen), {"2026-10-13", "2026-11-03"})

    def test_a_relative_phrase_meets_the_memories_of_the_day_it_is_said_on(self):
        world = base_world()
        world["cases"] = [{"id": "r9", "type": "remark-assoc", "history": [], "message": "昨天发生了什么",
                           "direct": ["m009"], "chain": [], "also_ok": [], "why": "x"}]
        stage = {"add": 3, "add_when": "always", "add_for": "any"}
        with temp_folder() as root:
            split = write_split(root, world)
            self.assertEqual(self.measure(stage, after=1, split=split)["cases"][0]["final"], ["m009"])  # 10-13: yesterday is 10-12
            self.assertEqual(self.measure(stage, after=0, split=split)["cases"][0]["final"], [])        # 10-12: yesterday is 10-11
            self.assertEqual(self.measure(None, after=1, split=split)["cases"][0]["final"], [])         # no date stage

    def test_a_world_with_the_other_keys_only_still_runs(self):
        with temp_folder() as root:
            split = write_split(root, full_world())
            self.assertEqual(len(self.measure(split=split)["cases"]), 8)


# ---------------------------------------------------------------- main

class MainTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.TemporaryDirectory(prefix="timecases-test-", ignore_cleanup_errors=True)
        cls.split = write_split(cls.root.name, full_world())

    @classmethod
    def tearDownClass(cls):
        cls.root.cleanup()

    def call(self, *argv):
        """(exit code, printed text) of main(argv)."""
        stream = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        with contextlib.redirect_stdout(stream):
            code = tc.main(list(argv))
        stream.flush()
        return code, stream.buffer.getvalue().decode("utf-8")

    def wired(self, what, *extra):
        """The argument list main hands to the run_* function for `what`, with the run and the table stubbed."""
        name = {"dated": "run_dated", "updates": "run_updates", "partials": "run_partials",
                "regular": "run_regular"}[what]
        table = {"dated": "dated_table", "updates": "updates_table", "partials": "partials_table"}.get(what)
        patches = [mock.patch.object(tc, name, return_value={"summary": {"x": 1}})]
        if table:
            patches.append(mock.patch.object(tc, table, return_value="THE TABLE"))
        else:
            patches.append(mock.patch.object(run, "format_table", return_value="THE TABLE"))
        with contextlib.ExitStack() as stack:
            mocks = [stack.enter_context(p) for p in patches]
            code, printed = self.call(what, "--split", "S", "--backend", "sqlite", *extra)
        self.assertEqual((code, printed), (0, "THE TABLE\n"))
        return mocks[0].call_args.args

    def test_dated_arguments(self):
        self.assertEqual(self.wired("dated"), ("S", "sqlite", run.DEFAULT_URL, run.DEFAULT_MODEL, 8, None))
        self.assertEqual(self.wired("dated", "--stage", "on", "--url", "U", "--model", "M", "--limit", "3"),
                         ("S", "sqlite", "U", "M", 3, {}))

    def test_the_date_stage_options_are_taken_only_with_the_stage_on_and_zero_counts(self):
        every = ("--mode", "only", "--add", "0", "--add-when", "always", "--add-for", "any")
        self.assertEqual(self.wired("dated", "--stage", "on", *every)[5],
                         {"mode": "only", "add": 0, "add_when": "always", "add_for": "any"})
        self.assertIsNone(self.wired("dated", "--stage", "off", *every)[5])
        self.assertIsNone(self.wired("dated", *every)[5])
        self.assertEqual(self.wired("dated", "--stage", "on", "--add-for", "past")[5], {"add_for": "past"})
        self.assertEqual(self.wired("regular", "--stage", "on", "--mode", "prefer")[5], {"mode": "prefer"})

    def test_updates_arguments(self):
        self.assertEqual(self.wired("updates"), ("S", "sqlite", run.DEFAULT_URL, run.DEFAULT_MODEL, 8, "none", None))
        self.assertEqual(self.wired("updates", "--marks", "oracle", "--superseded", "drop", "--limit", "5"),
                         ("S", "sqlite", run.DEFAULT_URL, run.DEFAULT_MODEL, 5, "oracle", "drop"))
        self.assertEqual(self.wired("updates", "--marks", "quotes-folder", "--superseded", "off")[5:],
                         ("quotes-folder", "off"))

    def test_partials_arguments(self):
        self.assertEqual(self.wired("partials"), ("S", "sqlite", run.DEFAULT_URL, run.DEFAULT_MODEL, 8, "none", None,
                                                  None))
        self.assertEqual(self.wired("partials", "--marks", "oracle", "--superseded", "after", "--partials", "F")[5:],
                         ("oracle", "after", "F"))

    def test_regular_arguments(self):
        self.assertEqual(self.wired("regular"), ("S", "sqlite", run.DEFAULT_URL, run.DEFAULT_MODEL, 8, None, None, 1))
        self.assertEqual(self.wired("regular", "--stage", "on", "--superseded", "off", "--today-after", "0")[5:],
                         ({}, "off", 0))

    def test_a_run_error_ends_with_a_message_and_writes_nothing(self):
        with temp_folder() as folder:
            out = os.path.join(folder, "o.json")
            with mock.patch.object(tc, "run_updates", side_effect=run.RunError("boom")):
                with self.assertRaises(SystemExit) as context:
                    self.call("updates", "--split", "S", "--backend", "sqlite", "--out", out)
            self.assertEqual(str(context.exception), "run stopped: boom")
            self.assertFalse(os.path.exists(out))

    def test_a_bad_command_line_is_refused(self):
        for argv in (["nothing", "--split", "S", "--backend", "sqlite"],
                     ["updates", "--split", "S", "--backend", "sqlite", "--superseded", "sometimes"],
                     ["dated", "--split", "S", "--backend", "sqlite", "--stage", "maybe"],
                     ["dated", "--backend", "sqlite"]):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as context:
                    tc.main(argv)
                self.assertEqual(context.exception.code, 2)

    def run_to_file(self, *argv):
        with temp_folder() as folder:
            out = os.path.join(folder, "nested", "result.json")
            code, printed = self.call(*argv, "--out", out)
            with open(out, "rb") as handle:
                raw = handle.read()
        self.assertEqual(code, 0)
        self.assertNotIn(b"\r", raw)
        self.assertTrue(raw.endswith(b"\n"))
        return json.loads(raw.decode("utf-8")), printed

    def test_dated_writes_settings_cases_and_summary_and_prints_the_table(self):
        document, printed = self.run_to_file("dated", "--split", self.split, "--backend", "sqlite", "--stage", "on",
                                             "--mode", "only")
        self.assertEqual(list(document), ["settings", "cases", "summary"])
        self.assertEqual(document["settings"], {"backend": "sqlite", "limit": 8, "stage": {"mode": "only"},
                                                "split": "dev"})
        self.assertEqual([c["id"] for c in document["cases"]], ["d01", "d03", "d05", "d06"])
        self.assertEqual(document["summary"]["all"]["n"], 4)
        self.assertEqual(printed.split("\n")[0], "| type | n | parsed | recall | all | items | noise | quiet |")
        self.assertEqual(printed, tc.dated_table(document["summary"]) + "\n")

    def test_updates_writes_settings_asks_items_and_summary(self):
        document, printed = self.run_to_file("updates", "--split", self.split, "--backend", "sqlite", "--marks",
                                             "oracle", "--superseded", "drop")
        self.assertEqual(list(document), ["settings", "asks", "items", "summary"])
        self.assertEqual(document["settings"], {"backend": "sqlite", "limit": 8, "marks": "oracle",
                                                "superseded": "drop", "split": "dev"})
        self.assertEqual(document["summary"]["change"]["old"], 0.0)  # oracle marks and drop: the old one is gone
        self.assertEqual([a["id"] for a in document["asks"]], ["u01.1", "u01.2", "u02.1", "u02.2"])
        self.assertEqual([i["marked"] for i in document["items"]], ["right", "none"])
        self.assertIn("marks on change items: 1 right, 0 wrong, 0 none (of 1)", printed)

    def test_partials_writes_settings_cases_and_summary(self):
        document, printed = self.run_to_file("partials", "--split", self.split, "--backend", "sqlite", "--marks",
                                             "oracle", "--superseded", "after")
        self.assertEqual(list(document), ["settings", "cases", "summary"])
        self.assertEqual(document["summary"], {"n": 1, "marked": 1, "kept": 1.0, "new": 1.0, "new_first": 1.0,
                                               "items": 2.0})
        self.assertEqual(printed, tc.partials_table(document["summary"]) + "\n")

    def test_partials_from_a_folder_through_the_command_line(self):
        world = full_world()
        del world["partials"]
        with temp_folder() as root:
            split = write_split(root, world)
            write_json(os.path.join(root, "p", "fixture-demo.json"), [dict(PARTIALS[0], id="p05")])
            code, _ = self.call("partials", "--split", split, "--backend", "sqlite", "--partials",
                                os.path.join(root, "p"))
        self.assertEqual(code, 0)

    def test_regular_writes_settings_cases_and_summary(self):
        document, printed = self.run_to_file("regular", "--split", self.split, "--backend", "sqlite",
                                             "--today-after", "0", "--superseded", "drop")
        self.assertEqual(list(document), ["settings", "cases", "summary"])
        self.assertEqual(document["settings"], {"backend": "sqlite", "limit": 8, "stage": None, "superseded": "drop",
                                                "today_after": 0, "split": "dev"})
        self.assertEqual(len(document["cases"]), 8)
        self.assertEqual(printed, run.format_table(document["summary"]) + "\n")

    def test_without_out_no_file_is_written(self):
        with temp_folder() as folder:
            before = os.listdir(folder)
            code, printed = self.call("updates", "--split", self.split, "--backend", "sqlite")
            self.assertEqual(os.listdir(folder), before)
        self.assertEqual(code, 0)
        self.assertIn("| change |", printed)


if __name__ == "__main__":
    unittest.main()
