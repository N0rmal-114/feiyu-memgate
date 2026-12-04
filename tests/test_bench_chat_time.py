"""bench/chat time cases: the two optional lists `updates` and `dated` (validate.py) and the authoring tool
(time_tool.py).

Small hand-made worlds built on tests/fixtures/chat/fixture-world.json; the only test that reads the real dev files is
the one that runs the validator over bench/chat/dev.
"""
import contextlib
import copy
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
_CHAT = os.path.join(_ROOT, "bench", "chat")
FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "chat")


def _load(name):
    """A module of bench/chat under the name the other scripts give it, so all of them share one copy.
    (Not a plain `import validate`: bench/external has a validate.py too.)"""
    key = "bench_chat_" + name
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, os.path.join(_CHAT, name + ".py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


validate = _load("validate")


def update(uid, kind, old, text, date, said="跟你说个事，有变化了", asks=("周末想出去走走看", "现在是什么情况来着"),
           why="这件事变了"):
    return {"id": uid, "type": kind, "old": old, "said": said, "new": {"text": text, "date": date},
            "asks": list(asks), "why": why}


# The fixture world's latest memory day is 2026-10-12. Old memories: facts m001 m003 m006 m008, fillers m010 m011.
UPDATES = [
    update("u01", "change", "m001", "主人最近查出乳糖不耐受，不再吃冰淇淋了", "2026-10-20"),
    update("u02", "change", "m003", "主人的橘猫年糕搬去了外地的亲戚家养着", "2026-10-21"),
    update("u03", "refine", "m006", "主人给那台旧咖啡机换了一个新的水箱", "2026-10-22"),
    update("u04", "change", "m008", "主人膝盖受了伤，医生让先别出门跑步", "2026-10-23"),
    update("u05", "refine", "m010", "主人后来花钱把屏幕换成了新的", "2026-10-24"),
    update("u06", "change", "m011", "主人的老家那座小城去年起已经搬空了", "2026-10-25"),
]

TODAY = "2026-10-20"


def dated(did, kind, message, phrase, rng, direct, also_ok=(), today=TODAY, why="这句话说的是那段时间"):
    return {"id": did, "type": kind, "today": today, "message": message, "phrase": phrase, "range": list(rng),
            "direct": list(direct), "also_ok": list(also_ok), "why": why}


# Memory days of the fixture world: m004 09-03, m005 09-20, m012 09-28 in September; m009 10-12; m007 10-05.
DATED = [
    dated("d01", "date-only", "上个月我都忙了些啥", "上个月", ["2026-09-01", "2026-09-30"], ["m004", "m005", "m012"]),
    dated("d02", "date-only", "这周我都干了啥", "这周", ["2026-10-12", "2026-10-20"], ["m009"]),
    dated("d03", "date-topic", "九月年糕那次是怎么回事", "九月", ["2026-09-01", "2026-09-30"], ["m004"]),
    dated("d04", "date-topic", "八月在公园吃冰淇淋那次", "八月", ["2026-08-01", "2026-08-31"], ["m002"]),
    dated("d05", "empty-range", "去年冬天我在干嘛来着", "去年冬天", ["2025-12-01", "2026-02-28"], []),
    dated("d06", "aside", "上个月买的咖啡机又响了", "上个月", ["2026-09-01", "2026-09-30"], ["m006", "m007"]),
]


def partial(pid, old, new_text, date, said="跟你说个事，有一样不一样了", changed="其中一样变了", kept="另一样还照旧",
            ask="现在还是照旧吗", why="只有一半不成立"):
    return {"id": pid, "old": old, "said": said, "new": {"text": new_text, "date": date},
            "changed": changed, "kept": kept, "ask": ask, "why": why}


# Memories m002 and m004 are not the old of any update above.
PARTIALS = [
    partial("p01", "m002", "主人从那以后不去公园吃冰淇淋了", "2026-10-20"),
    partial("p02", "m004", "主人的橘猫年糕后来不挑食了", "2026-10-21"),
]


def base_world():
    with open(os.path.join(FIXTURES, "fixture-world.json"), encoding="utf-8") as handle:
        return json.load(handle)


def updates_world():
    world = base_world()
    world["updates"] = copy.deepcopy(UPDATES)
    return world


def dated_world():
    world = base_world()
    world["dated"] = copy.deepcopy(DATED)
    return world


def partials_world(with_updates=False):
    world = updates_world() if with_updates else base_world()
    world["partials"] = copy.deepcopy(PARTIALS)
    return world


def problems_of_world(world):
    """The validator's problems for a world held in memory, without the counts that belong to a full world."""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "w.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(world, handle, ensure_ascii=False)
        found = validate.problems_of(path)
    return [line for line in found if "expected" not in line]


def item(world, key, ident):
    return next(c for c in world[key] if c["id"] == ident)


class UpdatesValidatorTest(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(validate.UPDATES, 6)
        self.assertEqual(validate.UPDATE_TYPES, {"change": 4, "refine": 2})

    def test_a_valid_updates_list_passes(self):
        self.assertEqual(problems_of_world(updates_world()), [])

    def test_a_world_without_updates_still_passes(self):
        self.assertEqual(problems_of_world(base_world()), [])

    def test_a_problem_names_the_item(self):
        world = updates_world()
        world["updates"][1]["why"] = ""
        self.assertEqual(problems_of_world(world), ["w.json: update u02: needs its reason in 'why'"])

    def test_each_rule_rejects_what_it_is_for(self):
        def u(w, ident):
            return item(w, "updates", ident)

        def not_a_list(w):
            w["updates"] = {"u01": 1}

        def five(w):
            del w["updates"][5]

        def seven(w):
            w["updates"].append(update("u07", "change", "m012", "主人又换了一本新的历史书来读", "2026-10-26"))

        def not_an_object(w):
            w["updates"][2] = "u03"

        def id_outside(w):
            u(w, "u06")["id"] = "u07"

        def id_twice(w):
            u(w, "u06")["id"] = "u05"

        def five_changes(w):
            u(w, "u03")["type"] = "change"

        def unknown_type(w):
            u(w, "u03")["type"] = "other"

        def old_unknown(w):
            u(w, "u01")["old"] = "m999"

        def old_an_episode(w):
            u(w, "u01")["old"] = "m002"

        def old_not_a_string(w):
            u(w, "u01")["old"] = ["m001"]

        def old_twice(w):
            u(w, "u02")["old"] = "m001"

        def said_short(w):
            u(w, "u01")["said"] = "嗯"

        def said_long(w):
            u(w, "u01")["said"] = "好" * 41

        def said_not_a_string(w):
            u(w, "u01")["said"] = 12

        def why_missing(w):
            del u(w, "u01")["why"]

        def new_not_an_object(w):
            u(w, "u01")["new"] = "主人搬家了"

        def new_extra_key(w):
            u(w, "u01")["new"]["kind"] = "event"

        def new_missing_date(w):
            del u(w, "u01")["new"]["date"]

        def text_short(w):
            u(w, "u01")["new"]["text"] = "不吃了"

        def text_long(w):
            u(w, "u01")["new"]["text"] = "好" * 81

        def date_not_real(w):
            u(w, "u01")["new"]["date"] = "2026-11-31"

        def date_not_later(w):
            u(w, "u01")["new"]["date"] = "2026-10-12"

        def date_earlier(w):
            u(w, "u01")["new"]["date"] = "2026-09-01"

        def text_repeats_a_memory(w):
            u(w, "u01")["new"]["text"] = w["memories"]["m012"]["text"]

        def text_repeats_another_update(w):
            u(w, "u02")["new"]["text"] = u(w, "u01")["new"]["text"]

        def asks_one(w):
            u(w, "u01")["asks"] = ["周末想出去走走看"]

        def asks_three(w):
            u(w, "u01")["asks"].append("还有什么别的事吗")

        def asks_same(w):
            u(w, "u01")["asks"] = ["周末想出去走走看", "周末想出去走走看"]

        def ask_short(w):
            u(w, "u01")["asks"][0] = "嗯"

        def ask_long(w):
            u(w, "u01")["asks"][0] = "好" * 31

        def ask_equals_said(w):
            u(w, "u01")["asks"][0] = u(w, "u01")["said"]

        def asks_not_a_list(w):
            u(w, "u01")["asks"] = "周末想出去走走看"

        rules = [
            (not_a_list, "updates must be a list"), (five, "exactly 6"), (seven, "exactly 6"),
            (not_an_object, "update #3: is not an object"), (id_outside, "update u07: id is not one of u01 to u06"),
            (id_twice, "id is used twice"), (five_changes, "5 of type change"), (unknown_type, "type must be"),
            (old_unknown, "old names an unknown memory"), (old_an_episode, "old memory m002 must be a fact or a filler"),
            (old_not_a_string, "old must be"), (old_twice, "memory m001 is also the old of"),
            (said_short, "said must have 4 to 40"), (said_long, "said must have 4 to 40"),
            (said_not_a_string, "said must have 4 to 40"), (why_missing, "needs its reason"),
            (new_not_an_object, "new must be an object"), (new_extra_key, "new must hold exactly"),
            (new_missing_date, "new must hold exactly"), (text_short, "new text must have 8 to 80"),
            (text_long, "new text must have 8 to 80"), (date_not_real, "new date must be a real date"),
            (date_not_later, "later than every memory"), (date_earlier, "later than every memory"),
            (text_repeats_a_memory, "repeats the text of memory m012"),
            (text_repeats_another_update, "repeats the new text of u01"),
            (asks_one, "asks must be a list of 2"), (asks_three, "asks must be a list of 2"),
            (asks_same, "two different"), (ask_short, "each ask must have 4 to 30"),
            (ask_long, "each ask must have 4 to 30"), (ask_equals_said, "equals said"),
            (asks_not_a_list, "asks must be a list of 2"),
        ]
        for mutate, expected in rules:
            with self.subTest(rule=mutate.__name__):
                world = updates_world()
                mutate(world)
                found = problems_of_world(world)
                self.assertTrue(any(expected in line for line in found), (expected, found))

    def test_a_filler_may_be_old(self):
        self.assertEqual(item(updates_world(), "updates", "u05")["old"], "m010")
        self.assertEqual(problems_of_world(updates_world()), [])

    def test_the_new_date_is_compared_with_every_memory_even_an_event_date(self):
        world = updates_world()
        world["memories"]["m012"]["event_date"] = "2026-10-22"  # later than u01's and u02's date
        found = problems_of_world(world)
        self.assertEqual(sum("later than every memory" in line for line in found), 3)  # u01 u02 u03

    def test_one_problem_does_not_hide_the_others(self):
        world = updates_world()
        item(world, "updates", "u01")["said"] = "嗯"
        item(world, "updates", "u02")["asks"] = ["a"]
        self.assertEqual(len(problems_of_world(world)), 2)


class DatedValidatorTest(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(validate.DATED, 6)
        self.assertEqual(validate.DATED_TYPES, {"date-only": 2, "date-topic": 2, "empty-range": 1, "aside": 1})

    def test_a_valid_dated_list_passes(self):
        self.assertEqual(problems_of_world(dated_world()), [])

    def test_a_problem_names_the_item(self):
        world = dated_world()
        world["dated"][0]["why"] = " "
        self.assertEqual(problems_of_world(world), ["w.json: dated d01: needs its reason in 'why'"])

    def test_each_rule_rejects_what_it_is_for(self):
        def d(w, ident):
            return item(w, "dated", ident)

        def not_a_list(w):
            w["dated"] = {"d01": 1}

        def five(w):
            del w["dated"][5]

        def seven(w):
            w["dated"].append(copy.deepcopy(d(w, "d05")))
            w["dated"][-1]["id"] = "d07"

        def not_an_object(w):
            w["dated"][2] = "d03"

        def id_outside(w):
            d(w, "d06")["id"] = "d07"

        def id_twice(w):
            d(w, "d06")["id"] = "d05"

        def unknown_type(w):
            d(w, "d06")["type"] = "other"

        def three_only(w):
            d(w, "d02")["type"] = "aside"

        def today_not_real(w):
            d(w, "d05")["today"] = "2026-02-30"

        def today_before_the_latest_day(w):
            d(w, "d05")["today"] = "2026-10-11"

        def today_too_late(w):
            d(w, "d05")["today"] = "2027-11-17"  # 400 days after 2026-10-12 is 2027-11-16: one more

        def message_short(w):
            d(w, "d05")["message"] = "去年"

        def message_long(w):
            d(w, "d05")["message"] = "去年冬天" + "好" * 30

        def message_not_a_string(w):
            d(w, "d05")["message"] = 5

        def phrase_empty(w):
            d(w, "d05")["phrase"] = ""

        def phrase_not_in_the_message(w):
            d(w, "d05")["phrase"] = "前年冬天"

        def why_missing(w):
            del d(w, "d05")["why"]

        def range_not_a_list(w):
            d(w, "d05")["range"] = "2025-12-01"

        def range_three_items(w):
            d(w, "d05")["range"] = ["2025-12-01", "2026-01-01", "2026-02-28"]

        def range_not_real(w):
            d(w, "d05")["range"] = ["2025-12-01", "2026-02-30"]

        def range_backwards(w):
            d(w, "d05")["range"] = ["2026-02-28", "2025-12-01"]

        def direct_unknown(w):
            d(w, "d03")["direct"] = ["m999"]

        def also_ok_unknown(w):
            d(w, "d03")["also_ok"] = ["m999"]

        def in_both(w):
            d(w, "d03")["also_ok"] = ["m004"]

        def only_misses_one_in_range(w):
            d(w, "d01")["direct"] = ["m004", "m005"]

        def date_only_has_five(w):
            d(w, "d01")["range"] = ["2026-06-01", "2026-09-30"]
            d(w, "d01")["direct"] = ["m001", "m003", "m004", "m005", "m006", "m008", "m012"]

        def date_only_names_a_cluster(w):
            d(w, "d01")["message"] = "上个月年糕忙了些啥"

        def date_only_empty(w):
            d(w, "d02")["range"] = ["2026-10-13", "2026-10-20"]
            d(w, "d02")["direct"] = []

        def topic_outside_the_range(w):
            d(w, "d03")["direct"] = ["m003"]

        def topic_two_clusters(w):
            d(w, "d03")["range"] = ["2026-09-01", "2026-10-12"]
            d(w, "d03")["direct"] = ["m004", "m009"]

        def topic_three(w):
            d(w, "d03")["range"] = ["2026-09-01", "2026-09-30"]
            d(w, "d03")["direct"] = ["m004", "m005", "m012"]

        def topic_a_filler(w):
            d(w, "d03")["direct"] = ["m012"]

        def topic_cluster_has_nothing_outside(w):
            # all three memories of c02 (06-10, 09-03, 09-20) lie in the range
            d(w, "d03")["range"] = ["2026-06-01", "2026-09-30"]
            d(w, "d03")["direct"] = ["m003", "m004"]

        def empty_range_has_memories(w):
            d(w, "d05")["range"] = ["2026-09-01", "2026-09-30"]

        def empty_range_has_direct(w):
            d(w, "d05")["direct"] = ["m004"]

        def empty_range_has_also_ok(w):
            d(w, "d05")["also_ok"] = ["m004"]

        def aside_all_inside(w):
            d(w, "d06")["range"] = ["2026-06-01", "2026-10-31"]

        def aside_three(w):
            d(w, "d06")["direct"] = ["m006", "m007", "m006"]

        def aside_two_clusters(w):
            d(w, "d06")["direct"] = ["m006", "m001"]

        def aside_empty(w):
            d(w, "d06")["direct"] = []

        rules = [
            (not_a_list, "dated must be a list"), (five, "exactly 6"), (seven, "exactly 6"),
            (not_an_object, "dated #3: is not an object"), (id_outside, "dated d07: id is not one of d01 to d06"),
            (id_twice, "id is used twice"), (unknown_type, "type must be"), (three_only, "1 of type date-only"),
            (today_not_real, "today must be a real date"), (today_before_the_latest_day, "or later"),
            (today_too_late, "at most 400 days"), (message_short, "message must have 4 to 30"),
            (message_long, "message must have 4 to 30"), (message_not_a_string, "message must have 4 to 30"),
            (phrase_empty, "phrase must"), (phrase_not_in_the_message, "phrase must"),
            (why_missing, "needs its reason"), (range_not_a_list, "range must be"),
            (range_three_items, "range must be"), (range_not_real, "range must be"),
            (range_backwards, "first end is after the second"), (direct_unknown, "direct names an unknown memory"),
            (also_ok_unknown, "also_ok names an unknown memory"), (in_both, "both direct and also_ok"),
            (only_misses_one_in_range, "exactly the memories in the range"),
            (date_only_has_five, "1 to 4 memories"), (date_only_names_a_cluster, "names the cluster of the term"),
            (date_only_empty, "1 to 4 memories"),
            (topic_outside_the_range, "direct memory m003 is not in the range"),
            (topic_two_clusters, "one cluster"), (topic_three, "1 or 2 memories"),
            (topic_a_filler, "one cluster"), (topic_cluster_has_nothing_outside, "outside the range"),
            (empty_range_has_memories, "memories in the range"), (empty_range_has_direct, "direct and also_ok must be empty"),
            (empty_range_has_also_ok, "direct and also_ok must be empty"),
            (aside_all_inside, "outside the range"), (aside_three, "1 or 2 memories"),
            (aside_two_clusters, "one cluster"), (aside_empty, "1 or 2 memories"),
        ]
        for mutate, expected in rules:
            with self.subTest(rule=mutate.__name__):
                world = dated_world()
                mutate(world)
                found = problems_of_world(world)
                self.assertTrue(any(expected in line for line in found), (expected, found))

    def test_today_may_be_exactly_400_days_after_the_latest_day(self):
        world = dated_world()
        item(world, "dated", "d05")["today"] = "2027-11-16"  # 2026-10-12 plus 400 days
        self.assertEqual(problems_of_world(world), [])
        item(world, "dated", "d05")["today"] = "2026-10-12"
        self.assertEqual(problems_of_world(world), [])

    def test_a_memorys_day_is_its_event_date_when_it_has_one(self):
        world = dated_world()
        # m004 happened in August, said in September: the September list no longer holds it
        world["memories"]["m004"]["event_date"] = "2026-08-30"
        found = problems_of_world(world)
        self.assertTrue(any("dated d01" in line and "exactly the memories in the range" in line for line in found), found)
        self.assertTrue(any("dated d03" in line and "m004 is not in the range" in line for line in found), found)

    def test_the_range_ends_are_inside(self):
        world = dated_world()
        world["memories"]["m004"]["date"] = "2026-09-01"
        world["memories"]["m012"]["date"] = "2026-09-30"
        self.assertEqual(problems_of_world(world), [])

    def test_the_real_dev_files_have_no_problems(self):
        dev = os.path.join(_CHAT, "dev")
        files = list(validate.world_files([dev]))
        self.assertEqual(len(files), 12)
        self.assertEqual([line for path in files for line in validate.problems_of(path)], [])


class PartialsValidatorTest(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(validate.PARTIALS, 2)

    def test_a_valid_partials_list_passes_with_and_without_updates(self):
        self.assertEqual(problems_of_world(partials_world()), [])
        self.assertEqual(problems_of_world(partials_world(with_updates=True)), [])

    def test_a_problem_names_the_item(self):
        world = partials_world()
        world["partials"][1]["why"] = ""
        self.assertEqual(problems_of_world(world), ["w.json: partials p02: needs its reason in 'why'"])

    def test_each_rule_rejects_what_it_is_for(self):
        def p(w, ident):
            return item(w, "partials", ident)

        def not_a_list(w):
            w["partials"] = {"p01": 1}

        def one(w):
            del w["partials"][1]

        def three(w):
            w["partials"].append(partial("p03", "m005", "主人后来不再画画了呢", "2026-10-22"))

        def not_an_object(w):
            w["partials"][1] = "p02"

        def extra_key(w):
            p(w, "p01")["type"] = "change"

        def missing_key(w):
            del p(w, "p01")["kept"]

        def id_outside(w):
            p(w, "p02")["id"] = "p03"

        def id_twice(w):
            p(w, "p02")["id"] = "p01"

        def ids_swapped(w):
            w["partials"].reverse()

        def old_unknown(w):
            p(w, "p01")["old"] = "m999"

        def old_not_a_string(w):
            p(w, "p01")["old"] = ["m002"]

        def old_twice(w):
            p(w, "p02")["old"] = "m002"

        def old_used_by_an_update(w):
            w["updates"] = copy.deepcopy(UPDATES)
            p(w, "p01")["old"] = "m001"

        def said_short(w):
            p(w, "p01")["said"] = "嗯"

        def said_long(w):
            p(w, "p01")["said"] = "好" * 41

        def said_not_a_string(w):
            p(w, "p01")["said"] = 12

        def ask_short(w):
            p(w, "p01")["ask"] = "嗯"

        def ask_long(w):
            p(w, "p01")["ask"] = "好" * 31

        def ask_equals_said(w):
            p(w, "p01")["ask"] = p(w, "p01")["said"]

        def changed_empty(w):
            p(w, "p01")["changed"] = " "

        def kept_missing_value(w):
            p(w, "p01")["kept"] = ""

        def why_not_a_string(w):
            p(w, "p01")["why"] = 3

        def new_not_an_object(w):
            p(w, "p01")["new"] = "主人搬家了"

        def new_extra_key(w):
            p(w, "p01")["new"]["kind"] = "event"

        def new_missing_date(w):
            del p(w, "p01")["new"]["date"]

        def text_short(w):
            p(w, "p01")["new"]["text"] = "不吃了"

        def text_long(w):
            p(w, "p01")["new"]["text"] = "好" * 81

        def text_repeats_a_memory(w):
            p(w, "p01")["new"]["text"] = w["memories"]["m012"]["text"]

        def text_repeats_the_other(w):
            p(w, "p02")["new"]["text"] = p(w, "p01")["new"]["text"]

        def text_repeats_an_update(w):
            w["updates"] = copy.deepcopy(UPDATES)
            p(w, "p01")["new"]["text"] = UPDATES[0]["new"]["text"]

        def date_not_real(w):
            p(w, "p01")["new"]["date"] = "2026-11-31"

        def date_not_later(w):
            p(w, "p01")["new"]["date"] = "2026-10-12"

        def second_date_not_later(w):
            p(w, "p02")["new"]["date"] = "2026-09-01"

        rules = [
            (not_a_list, "partials must be a list"), (one, "exactly 2"), (three, "exactly 2"),
            (not_an_object, "partials #2: is not an object"), (extra_key, "exactly the keys"),
            (missing_key, "exactly the keys"), (id_outside, "partials p03: id is not one of p01, p02"),
            (id_twice, "id is used twice"), (ids_swapped, "id is not"), (old_unknown, "old names an unknown memory"),
            (old_not_a_string, "old must be"), (old_twice, "memory m002 is also the old of"),
            (old_used_by_an_update, "old memory m001 is already the old of update u01"),
            (said_short, "said must have 4 to 40"), (said_long, "said must have 4 to 40"),
            (said_not_a_string, "said must have 4 to 40"), (ask_short, "ask must have 4 to 30"),
            (ask_long, "ask must have 4 to 30"), (ask_equals_said, "ask equals said"),
            (changed_empty, "changed must be a non-empty"), (kept_missing_value, "kept must be a non-empty"),
            (why_not_a_string, "needs its reason"), (new_not_an_object, "new must be an object"),
            (new_extra_key, "new must hold exactly"), (new_missing_date, "new must hold exactly"),
            (text_short, "new text must have 8 to 80"), (text_long, "new text must have 8 to 80"),
            (text_repeats_a_memory, "repeats the text of memory m012"),
            (text_repeats_the_other, "repeats the new text of p01"),
            (text_repeats_an_update, "repeats the new text of update u01"),
            (date_not_real, "new date must be a real date"), (date_not_later, "later than every memory"),
            (second_date_not_later, "partials p02: new date must be later than every memory"),
        ]
        for mutate, expected in rules:
            with self.subTest(rule=mutate.__name__):
                world = partials_world()
                mutate(world)
                found = problems_of_world(world)
                self.assertTrue(any(expected in line for line in found), (expected, found))

    def test_the_new_date_is_compared_with_every_memory_even_an_event_date(self):
        world = partials_world()
        world["memories"]["m012"]["event_date"] = "2026-10-21"
        found = problems_of_world(world)
        self.assertEqual(sum("later than every memory" in line for line in found), 2)

    def test_one_problem_does_not_hide_the_others(self):
        world = partials_world()
        item(world, "partials", "p01")["said"] = "嗯"
        item(world, "partials", "p02")["ask"] = "a"
        self.assertEqual(len(problems_of_world(world)), 2)


class DayHelperTest(unittest.TestCase):
    def test_the_day_of_a_memory(self):
        self.assertEqual(validate.memory_day({"date": "2026-01-02"}).isoformat(), "2026-01-02")
        self.assertEqual(validate.memory_day({"date": "2026-01-02", "event_date": "2025-12-30"}).isoformat(), "2025-12-30")
        self.assertIsNone(validate.memory_day({"date": "nope"}))
        self.assertIsNone(validate.memory_day({"date": "2026-01-02", "event_date": "2026-02-30"}))


class TimeToolTest(unittest.TestCase):
    """bench/chat/time_tool.py: show prints the dates, the setters write and check, ranges answers a question."""

    @classmethod
    def setUpClass(cls):
        cls.tool = _load("time_tool")
        n = len(base_world()["memories"])
        cls.counts = dict(MEMORIES=n, CLUSTERS=(4, 18),
                          CASES={"remark-assoc": 3, "remark-named": 2, "follow-up": 2, "quiet": 1})

    def run_tool(self, *arguments):
        """The tool's main with the validator's counts set to the small world's: (exit code, printed text)."""
        stream = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        with mock.patch.object(self.tool, "_validator", return_value=validate), \
                mock.patch.multiple(validate, **self.counts), contextlib.redirect_stdout(stream):
            code = self.tool.main(list(arguments))
        stream.flush()
        return code, stream.buffer.getvalue().decode("utf-8")

    def write(self, folder, name, document, **dump):
        path = os.path.join(folder, name)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(document, ensure_ascii=False, **dump) + "\n")
        return path

    def raw(self, path):
        with open(path, "rb") as handle:
            return handle.read()

    def full_world(self):
        world = base_world()
        world["memories"]["m001"].update(kind="preference", event_date="2026-06-03")
        world["updates"] = copy.deepcopy(UPDATES)
        world["dated"] = copy.deepcopy(DATED)
        return world

    # ---- show

    def test_show_prints_the_world_and_a_timeline_but_no_cases_labels_updates_or_dated(self):
        world = self.full_world()
        world["sessions"] = [{"id": "s01", "turns": [{"user": "独一无二的会话句子"}]}]
        world["standing"] = [{"id": "k01", "message": "独一无二的常驻句子", "why": "独一无二的常驻理由"}]
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", world, indent=1)
            code, printed = self.run_tool("show", path)
            self.assertEqual(self.run_tool("show", path), (code, printed))  # the same twice
        self.assertEqual(code, 0)
        self.assertIn(world["persona"], printed)
        self.assertIn("c02  entity: 年糕  terms: 年糕, 橘猫", printed)
        self.assertIn("m003  fact", printed)
        self.assertIn(world["memories"]["m002"]["text"], printed)
        self.assertIn("2026-08-15 周六", printed)  # 15 August 2026 is a Saturday
        self.assertIn(world["memories"]["m010"]["text"], printed)
        for case in world["cases"]:
            self.assertNotIn(case["message"], printed)
        for entry in world["updates"]:
            for text in (entry["said"], entry["why"], entry["new"]["text"]):
                self.assertNotIn(text, printed)
            for ask in entry["asks"]:
                self.assertNotIn(ask, printed)
        for entry in world["dated"]:
            self.assertNotIn(entry["message"], printed)
            self.assertNotIn(entry["why"], printed)
        for text in ("独一无二的会话句子", "独一无二的常驻句子", "独一无二的常驻理由"):
            self.assertNotIn(text, printed)
        for label in ("kind", "preference"):
            self.assertNotIn(label, printed)

    def test_show_uses_the_event_date_as_the_day_and_orders_the_timeline(self):
        world = self.full_world()
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", world, indent=1)
            code, printed = self.run_tool("show", path)
        lines = printed.rstrip("\n").split("\n")
        timeline = [line for line in lines if line.startswith("2026-")]
        self.assertEqual(len(timeline), 12)
        self.assertEqual(timeline[0], "2026-06-03 周三 m001 c01")  # event_date 06-03, not the date 06-02
        self.assertEqual(timeline[1], "2026-06-10 周三 m003 c02")
        self.assertIn("2026-08-20 周四 m010 -", timeline)
        self.assertEqual(timeline, sorted(timeline))
        self.assertEqual(lines[-1], "earliest 2026-06-03  latest 2026-10-12")
        self.assertEqual(timeline[-1], "2026-10-12 周一 m009 c04")

    def test_show_names_the_weekday_in_chinese(self):
        names = [self.tool.weekday(day) for day in ("2026-10-12", "2026-10-13", "2026-10-14", "2026-10-15",
                                                      "2026-10-16", "2026-10-17", "2026-10-18")]
        self.assertEqual(names, ["周一", "周二", "周三", "周四", "周五", "周六", "周日"])

    # ---- set-updates / set-dated

    def test_set_updates_puts_the_key_last_and_keeps_every_other_byte(self):
        world = base_world()
        world["sessions"] = [{"id": "s01", "turns": []}]
        world["updates"] = [{"id": "old"}]
        world["standing"] = [{"id": "k01"}]
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", world, indent=1)
            given = self.write(folder, "u.json", UPDATES)
            code, printed = self.run_tool("set-updates", path, given)
            raw = self.raw(path)
        text = raw.decode("utf-8")
        self.assertEqual(code, 1)  # the standing and sessions of this made-up world are not valid
        document = json.loads(text)
        self.assertEqual(list(document), ["world", "persona", "clusters", "memories", "cases", "sessions", "standing",
                                          "updates"])
        self.assertEqual(document["updates"], UPDATES)
        self.assertNotIn(b"\r", raw)
        self.assertTrue(raw.endswith(b"}\n") and not raw.endswith(b"\n\n"))
        self.assertIn("跟你说个事", text)  # characters as they are, not escaped
        self.assertNotIn("\\u", text)
        self.assertEqual(text, json.dumps(document, ensure_ascii=False, indent=1) + "\n")
        for key in ("memories", "cases", "sessions", "standing"):
            self.assertEqual(document[key], world[key])

    def test_set_updates_success_prints_one_line_and_exits_0(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", base_world(), indent=1)
            given = self.write(folder, "u.json", UPDATES)
            code, printed = self.run_tool("set-updates", path, given)
        self.assertEqual((code, printed), (0, "fixture-demo: 6 updates, 0 problem(s)\n"))

    def test_set_dated_success_prints_one_line_and_exits_0(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", base_world(), indent=1)
            given = self.write(folder, "d.json", DATED)
            code, printed = self.run_tool("set-dated", path, given)
            document = json.loads(self.raw(path).decode("utf-8"))
        self.assertEqual((code, printed), (0, "fixture-demo: 6 dated, 0 problem(s)\n"))
        self.assertEqual(list(document)[-2:], ["cases", "dated"])

    def test_the_two_keys_sit_in_the_order_they_were_written(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", base_world(), indent=1)
            u = self.write(folder, "u.json", UPDATES)
            d = self.write(folder, "d.json", DATED)
            self.run_tool("set-dated", path, d)
            self.run_tool("set-updates", path, u)
            self.assertEqual(list(json.loads(self.raw(path).decode("utf-8")))[-2:], ["dated", "updates"])
            self.run_tool("set-dated", path, d)  # replaced: now last
            self.assertEqual(list(json.loads(self.raw(path).decode("utf-8")))[-2:], ["updates", "dated"])

    def test_a_file_written_again_with_unchanged_content_is_byte_identical(self):
        world = self.full_world()
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", world, indent=1)
            before = self.raw(path)
            u = self.write(folder, "u.json", UPDATES)
            d = self.write(folder, "d.json", DATED)
            self.assertEqual(self.run_tool("set-updates", path, u)[0], 0)
            self.assertEqual(self.run_tool("set-dated", path, d)[0], 0)
            self.assertEqual(self.raw(path), before)

    def test_problems_are_printed_the_exit_is_1_and_the_file_is_written_all_the_same(self):
        updates = copy.deepcopy(UPDATES)
        updates[1]["said"] = "嗯"
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", base_world(), indent=1)
            given = self.write(folder, "u.json", updates)
            code, printed = self.run_tool("set-updates", path, given)
            written = json.loads(self.raw(path).decode("utf-8"))
        self.assertEqual(code, 1)
        self.assertIn("w.json: update u02: said must have 4 to 40 characters", printed)
        self.assertTrue(printed.strip().split("\n")[-1].endswith("1 problem(s)"))
        self.assertEqual(written["updates"], updates)

    def test_the_checks_cover_the_whole_file_not_only_the_new_key(self):
        world = base_world()
        world["memories"]["m010"]["text"] = "短"
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", world, indent=1)
            given = self.write(folder, "d.json", DATED)
            code, printed = self.run_tool("set-dated", path, given)
        self.assertEqual(code, 1)
        self.assertIn("m010: text must have", printed)

    def test_a_setter_refuses_a_file_that_is_not_a_list_and_leaves_the_world_alone(self):
        for command in ("set-updates", "set-dated"):
            with self.subTest(command), tempfile.TemporaryDirectory() as folder:
                path = self.write(folder, "w.json", base_world(), indent=1)
                before = self.raw(path)
                given = self.write(folder, "x.json", {"id": "u01"})
                code, printed = self.run_tool(command, path, given)
                self.assertEqual(code, 2)
                self.assertIn("JSON list", printed)
                self.assertEqual(self.raw(path), before)

    # ---- ranges

    def test_ranges_lists_the_memories_of_a_range_with_both_ends_inside(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", self.full_world(), indent=1)
            code, printed = self.run_tool("ranges", path, "2026-09-03", "2026-09-28")
        self.assertEqual(code, 0)
        lines = printed.rstrip("\n").split("\n")
        self.assertEqual([line.split()[0] for line in lines], ["m004", "m005", "m012"])
        self.assertEqual(lines[0], "m004  2026-09-03  " + base_world()["memories"]["m004"]["text"])

    def test_ranges_uses_the_event_date(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", self.full_world(), indent=1)
            code, printed = self.run_tool("ranges", path, "2026-06-03", "2026-06-03")
            self.assertEqual([line.split()[0] for line in printed.splitlines()], ["m001"])
            code, printed = self.run_tool("ranges", path, "2026-06-02", "2026-06-02")
            self.assertEqual(code, 0)
            self.assertNotIn("m001", printed)

    def test_ranges_says_so_when_there_is_none(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", base_world(), indent=1)
            code, printed = self.run_tool("ranges", path, "2025-12-01", "2026-02-28")
        self.assertEqual((code, printed), (0, "no memory in 2025-12-01 to 2026-02-28\n"))

    def test_ranges_with_a_bad_date_exits_2(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", base_world(), indent=1)
            for start, end in (("2026-02-30", "2026-03-01"), ("2026-01-01", "x"), ("2026-9-1", "2026-09-30"),
                               ("2026-09-30", "2026-09-01")):
                code, printed = self.run_tool("ranges", path, start, end)
                self.assertEqual(code, 2, (start, end))
                self.assertNotIn("m0", printed)

    # ---- set-partials and the memories already taken

    def test_set_partials_success_prints_one_line_and_puts_the_key_last(self):
        world = self.full_world()
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", world, indent=1)
            before = self.raw(path)
            given = self.write(folder, "p.json", PARTIALS)
            code, printed = self.run_tool("set-partials", path, given)
            raw = self.raw(path)
            document = json.loads(raw.decode("utf-8"))
        self.assertEqual((code, printed), (0, "fixture-demo: 2 partials, 0 problem(s)\n"))
        self.assertEqual(list(document)[-3:], ["updates", "dated", "partials"])
        self.assertEqual(document["partials"], PARTIALS)
        self.assertTrue(raw.endswith(b"}\n") and not raw.endswith(b"\n\n"))
        self.assertTrue(raw.startswith(before[:-3]))  # everything up to the closing of the old last key is the same
        self.assertNotIn(b"\r", raw)
        self.assertNotIn(b"\\u", raw)

    def test_set_partials_replaces_the_list_and_keeps_every_other_byte(self):
        world = self.full_world()
        world["partials"] = [{"id": "old"}]
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", world, indent=1)
            given = self.write(folder, "p.json", PARTIALS)
            self.run_tool("set-partials", path, given)
            replaced = self.raw(path)
            self.run_tool("set-partials", path, given)
            self.assertEqual(self.raw(path), replaced)
            expected = dict(world)
            expected.pop("partials")
            expected["partials"] = PARTIALS
            self.assertEqual(replaced.decode("utf-8"), json.dumps(expected, ensure_ascii=False, indent=1) + "\n")

    def test_set_partials_prints_problems_exits_1_and_writes_all_the_same(self):
        partials = copy.deepcopy(PARTIALS)
        partials[1]["said"] = "嗯"
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", base_world(), indent=1)
            given = self.write(folder, "p.json", partials)
            code, printed = self.run_tool("set-partials", path, given)
            written = json.loads(self.raw(path).decode("utf-8"))
        self.assertEqual(code, 1)
        self.assertIn("w.json: partials p02: said must have 4 to 40 characters", printed)
        self.assertTrue(printed.strip().split("\n")[-1].endswith("1 problem(s)"))
        self.assertEqual(written["partials"], partials)

    def test_set_partials_refuses_a_file_that_is_not_a_list(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", base_world(), indent=1)
            before = self.raw(path)
            given = self.write(folder, "x.json", {"id": "p01"})
            code, printed = self.run_tool("set-partials", path, given)
            self.assertEqual(code, 2)
            self.assertIn("JSON list", printed)
            self.assertEqual(self.raw(path), before)

    def test_show_names_the_memories_the_updates_use_on_the_last_but_one_line(self):
        world = self.full_world()
        world["partials"] = copy.deepcopy(PARTIALS)
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", world, indent=1)
            code, printed = self.run_tool("show", path)
        lines = printed.rstrip("\n").split("\n")
        self.assertEqual(lines[-2], "memories already used by updates: m001, m003, m006, m008, m010, m011")
        self.assertEqual(lines[-1], "earliest 2026-06-03  latest 2026-10-12")
        for entry in PARTIALS:
            for text in (entry["said"], entry["ask"], entry["changed"], entry["kept"], entry["new"]["text"]):
                self.assertNotIn(text, printed)

    def test_show_has_no_such_line_when_the_world_has_no_updates(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "w.json", base_world(), indent=1)
            code, printed = self.run_tool("show", path)
        self.assertNotIn("already used", printed)
        self.assertTrue(printed.rstrip("\n").split("\n")[-1].startswith("earliest "))

    def test_a_bad_command_line_prints_the_usage(self):
        for arguments in ((), ("show",), ("set-updates", "a"), ("set-dated", "a", "b", "c"), ("ranges", "a", "b"),
                          ("set-partials", "a"), ("nope", "a")):
            code, printed = self.run_tool(*arguments)
            self.assertEqual(code, 2, arguments)
            self.assertIn("usage:", printed)


class DatePhrasesFileTest(unittest.TestCase):
    def test_the_table_is_in_the_chat_folder_unchanged(self):
        source = os.path.join("E:/workspace/feiyu-memgate-bench/work/time-2026-12-04/DATE-PHRASES.md")
        copy_path = os.path.join(_CHAT, "DATE-PHRASES.md")
        self.assertTrue(os.path.exists(copy_path))
        if os.path.exists(source):
            with open(source, "rb") as a, open(copy_path, "rb") as b:
                self.assertEqual(a.read(), b.read())

    def test_the_readme_points_to_it(self):
        with open(os.path.join(_CHAT, "README.md"), encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("DATE-PHRASES.md", text)
        self.assertIn("time_tool.py", text)


if __name__ == "__main__":
    unittest.main()
