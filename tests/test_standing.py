"""Core memory (feiyu_memgate.standing): the selection rule, the state file and the service that caches a day's
selection. Pure data in, pure data out: no gateway, no store."""
import os
import sqlite3
import tempfile
import unittest

from feiyu_memgate.core.stages import RecordAudience, record_visible
from feiyu_memgate.standing.engine import Standing
from feiyu_memgate.standing.select import about_owner, choose
from feiyu_memgate.standing.state import State

OWNER = "owner"


def rec(ref, text="x", date="2026-01-01", **fields):
    return {"ref": ref, "text": text, "date": date, "fields": dict(fields)}


def ident(ref, text="x", date="2026-01-01", **fields):
    return rec(ref, text, date, kind="identity", **fields)


def refs(pairs):
    return [ref for _, ref in pairs]


def add(ref, at, store="s"):
    return (store, ref, "add", at)


def remove(ref, at=1.0, store="s"):
    return (store, ref, "remove", at)


class AboutOwnerTest(unittest.TestCase):
    def test_truth_table(self):
        cases = [
            ({"about": OWNER}, True),
            ({"about": OWNER, "speaker": "someone"}, True),  # about decides when it is there
            ({"about": "someone"}, False),
            ({"about": "someone", "speaker": OWNER}, False),
            ({"speaker": OWNER}, True),
            ({"speaker": "someone"}, False),
            ({}, True),
            ({"kind": "identity"}, True),
        ]
        for fields, expected in cases:
            with self.subTest(fields=fields):
                self.assertIs(about_owner(fields, OWNER), expected)


class ChooseTest(unittest.TestCase):
    def pick(self, records, marks=(), **kwargs):
        kwargs.setdefault("rule", "identity")  # the rule is off unless asked for; these tests are about the rule
        return choose([("s", r) for r in records], list(marks), OWNER, **kwargs)

    def test_the_rule_is_off_by_default_and_only_the_owners_marks_count(self):
        records = [ident("a"), rec("b", kind="event"), rec("c")]
        self.assertEqual(choose([("s", r) for r in records], [], OWNER), ([], []))
        chosen, left = choose([("s", r) for r in records], [add("b", 1.0), remove("a")], OWNER)
        self.assertEqual((chosen, left), ([("s", "b")], []))
        self.assertEqual(choose([("s", r) for r in records], [], OWNER, rule="none"), ([], []))

    def test_an_added_memory_is_kept_with_the_rule_off_while_an_identity_one_is_not(self):
        records = [ident("i"), rec("e", kind="event")]
        chosen, _ = self.pick(records, [add("e", 1.0)], rule="none")
        self.assertEqual(refs(chosen), ["e"])
        chosen, _ = self.pick(records, [add("e", 1.0)], rule="identity")
        self.assertEqual(refs(chosen), ["e", "i"])

    def test_an_unknown_rule_is_refused(self):
        for value in ("", "all", "Identity", None, True):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    choose([("s", ident("a"))], [], OWNER, rule=value)

    def test_identity_records_about_the_owner_are_chosen(self):
        chosen, left = self.pick([ident("a"), rec("b", kind="event"), rec("c")])
        self.assertEqual((chosen, left), ([("s", "a")], []))

    def test_someone_elses_identity_fact_is_not_chosen(self):
        chosen, _ = self.pick([ident("a", about="someone"), ident("b", speaker="someone"), ident("c", about=OWNER)])
        self.assertEqual(refs(chosen), ["c"])

    def test_a_removed_pair_is_never_chosen(self):
        chosen, _ = self.pick([ident("a"), ident("b"), rec("c")], [remove("a")])
        self.assertEqual(refs(chosen), ["b"])

    def test_a_removed_pair_is_not_chosen_even_when_added_elsewhere_in_the_list(self):
        chosen, left = self.pick([rec("a")], [remove("a", 1.0), add("b", 2.0)])
        self.assertEqual((chosen, left), ([], []))

    def test_added_pairs_come_first_in_the_order_of_their_time(self):
        records = [ident("i1", date="2025-01-01"), rec("p"), rec("q"), rec("r")]
        chosen, _ = self.pick(records, [add("q", 5.0), add("r", 2.0), add("p", 9.0)])
        self.assertEqual(refs(chosen), ["r", "q", "p", "i1"])

    def test_an_added_record_that_is_not_in_the_records_is_ignored(self):
        chosen, left = self.pick([rec("a")], [add("gone", 1.0), add("a", 2.0)])
        self.assertEqual((chosen, left), ([("s", "a")], []))

    def test_an_added_record_in_another_store_is_not_confused_with_the_same_ref(self):
        chosen, _ = choose([("s", rec("a")), ("t", rec("a"))], [("t", "a", "add", 1.0)], OWNER)
        self.assertEqual(chosen, [("t", "a")])

    def test_added_records_beyond_the_budget_go_to_left_out(self):
        records = [rec("a", "x" * 50), rec("b", "x" * 60), rec("c", "x" * 10)]
        marks = [add("a", 1.0), add("b", 2.0), add("c", 3.0)]
        chosen, left = self.pick(records, marks, budget=100)
        # b does not fit (50 + 60 > 100) and c, though short, comes after it: left out as well
        self.assertEqual((refs(chosen), refs(left)), (["a"], ["b", "c"]))

    def test_the_added_record_that_just_fits_is_taken(self):
        chosen, left = self.pick([rec("a", "x" * 60), rec("b", "x" * 40)], [add("a", 1.0), add("b", 2.0)], budget=100)
        self.assertEqual((refs(chosen), left), (["a", "b"], []))

    def test_an_added_record_is_taken_whatever_its_length_while_it_fits(self):
        chosen, _ = self.pick([rec("a", "x" * 500)], [add("a", 1.0)], budget=800, item_max=120)
        self.assertEqual(refs(chosen), ["a"])

    def test_left_out_added_pairs_use_up_nothing_for_the_rule(self):
        records = [rec("a", "x" * 90), ident("i", "y" * 10)]
        chosen, left = self.pick(records, [add("a", 1.0)], budget=95)
        self.assertEqual((refs(chosen), left), (["a"], []))  # i (10) does not fit after 90, skipped

    def test_an_identity_record_longer_than_item_max_is_skipped_but_taken_when_added(self):
        long_one = ident("long", "x" * 130)
        chosen, _ = self.pick([long_one])
        self.assertEqual(chosen, [])
        chosen, _ = self.pick([long_one], [add("long", 1.0)])
        self.assertEqual(refs(chosen), ["long"])

    def test_item_max_is_inclusive(self):
        chosen, _ = self.pick([ident("a", "x" * 120), ident("b", "x" * 121)])
        self.assertEqual(refs(chosen), ["a"])

    def test_a_record_that_does_not_fit_is_skipped_and_a_later_shorter_one_still_taken(self):
        records = [ident("a", "x" * 70, date="2026-01-01"), ident("b", "x" * 70, date="2026-01-02"),
                   ident("c", "x" * 20, date="2026-01-03")]
        chosen, _ = self.pick(records, budget=100)
        self.assertEqual(refs(chosen), ["a", "c"])

    def test_the_rule_orders_by_date_then_store_then_ref_and_a_missing_date_sorts_first(self):
        records = [("t", ident("a", date="2026-01-01")), ("s", ident("b", date="2026-01-01")),
                   ("s", ident("a", date="2026-01-01")), ("s", ident("z", date=None)), ("s", ident("y", date="2025-12-31"))]
        chosen, _ = choose(records, [], OWNER, rule="identity")
        self.assertEqual(chosen, [("s", "z"), ("s", "y"), ("s", "a"), ("s", "b"), ("t", "a")])

    def test_the_order_is_stable_whatever_the_input_order(self):
        records = [ident("a", date="2026-01-03"), ident("b", date="2026-01-01"), ident("c", date="2026-01-02"),
                   rec("d"), rec("e")]
        marks = [add("e", 2.0), add("d", 1.0)]
        first, _ = self.pick(records, marks)
        second, _ = self.pick(list(reversed(records)), list(reversed(marks)))
        self.assertEqual(first, second)
        self.assertEqual(refs(first), ["d", "e", "b", "c", "a"])

    def test_an_added_identity_record_is_not_chosen_twice(self):
        chosen, _ = self.pick([ident("a"), ident("b")], [add("b", 1.0)])
        self.assertEqual(refs(chosen), ["b", "a"])

    def test_a_record_without_fields_is_just_an_ordinary_record(self):
        chosen, _ = choose([("s", {"ref": "a", "text": "x", "date": None})], [], OWNER, rule="identity")
        self.assertEqual(chosen, [])

    def test_lengths_are_the_stored_text_lengths_in_characters(self):
        chosen, _ = self.pick([ident("a", "你" * 120), ident("b", "你" * 120)], budget=200)
        self.assertEqual(refs(chosen), ["a"])  # 240 characters would not fit 200, even though each is at most 120


class RecordVisibleTest(unittest.TestCase):
    def test_a_missing_or_unknown_level_counts_as_owner(self):
        self.assertTrue(record_visible({}, "owner"))
        self.assertTrue(record_visible({"audience": "weird"}, "owner"))
        self.assertFalse(record_visible({}, "group"))
        self.assertFalse(record_visible({"audience": "weird"}, "public"))

    def test_a_record_narrower_than_the_asked_audience_is_not_visible(self):
        self.assertFalse(record_visible({"audience": "group"}, "public"))
        self.assertFalse(record_visible({"audience": "owner"}, "group"))
        self.assertTrue(record_visible({"audience": "public"}, "owner"))
        self.assertTrue(record_visible({"audience": "group"}, "group"))

    def test_the_default_asked_audience_is_owner_and_a_bad_one_counts_as_owner(self):
        self.assertTrue(record_visible({"audience": "owner"}))
        self.assertTrue(record_visible({"audience": "owner"}, "nonsense"))

    def test_the_record_audience_stage_goes_through_the_function(self):
        from unittest import mock
        from feiyu_memgate.model import Candidate

        class Store:
            checks_audience = True

        class Ctx:
            audience = "group"

        stage = RecordAudience()
        candidate = Candidate(0.5, "s", Store(), "r", fields={"audience": "owner"})
        with mock.patch("feiyu_memgate.core.stages.record_visible", return_value=True) as shared:
            stage.admit(candidate, Ctx())
        shared.assert_called_once_with({"audience": "owner"}, "group")


class StateTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.path = os.path.join(self._dir.name, "standing.db")
        self.clock = [100.0]
        self.opened = []

    def open(self, path=None):
        state = State(path or self.path, wall=lambda: self.clock[0])
        self.opened.append(state)
        self.addCleanup(state.close)
        return state

    def test_a_new_file_has_no_marks_and_generation_zero(self):
        state = self.open()
        self.assertEqual((state.marks(), state.marks_gen()), ([], 0))

    def test_marks_round_trip_ordered_by_time_then_store_then_ref(self):
        state = self.open()
        self.assertEqual(state.set_marks([("t", "b", "add"), ("s", "z", "remove")]), 2)
        self.clock[0] = 50.0
        state.set_marks([("s", "a", "add")])
        self.assertEqual(state.marks(), [("s", "a", "add", 50.0), ("s", "z", "remove", 100.0),
                                         ("t", "b", "add", 100.0)])

    def test_marks_can_be_limited_to_stores(self):
        state = self.open()
        state.set_marks([("s", "a", "add"), ("t", "b", "remove")])
        self.assertEqual([m[:2] for m in state.marks(["t"])], [("t", "b")])
        self.assertEqual(state.marks([]), [])

    def test_generation_moves_only_on_a_change(self):
        state = self.open()
        state.set_marks([("s", "a", "add")])
        self.assertEqual(state.marks_gen(), 1)
        self.assertEqual(state.set_marks([("s", "a", "add")]), 0)  # the value it already has
        self.assertEqual(state.set_marks([("s", "nothing", None)]), 0)  # deleting what is not there
        self.assertEqual(state.set_marks([]), 0)
        self.assertEqual(state.marks_gen(), 1)
        self.assertEqual(state.set_marks([("s", "a", "remove")]), 1)
        self.assertEqual(state.marks_gen(), 2)

    def test_the_same_mark_again_keeps_its_time(self):
        state = self.open()
        state.set_marks([("s", "a", "add")])
        self.clock[0] = 999.0
        state.set_marks([("s", "a", "add")])
        self.assertEqual(state.marks(), [("s", "a", "add", 100.0)])

    def test_a_changed_mark_gets_the_new_time(self):
        state = self.open()
        state.set_marks([("s", "a", "add")])
        self.clock[0] = 200.0
        state.set_marks([("s", "a", "remove")])
        self.assertEqual(state.marks(), [("s", "a", "remove", 200.0)])

    def test_none_deletes_the_mark(self):
        state = self.open()
        state.set_marks([("s", "a", "add"), ("s", "b", "add")])
        self.assertEqual(state.set_marks([("s", "a", None)]), 1)
        self.assertEqual([m[1] for m in state.marks()], ["b"])

    def test_a_bad_mark_changes_nothing(self):
        state = self.open()
        with self.assertRaises(ValueError):
            state.set_marks([("s", "a", "add"), ("s", "b", "maybe")])
        self.assertEqual((state.marks(), state.marks_gen()), ([], 0))

    def test_a_second_state_on_the_same_file_sees_the_marks_of_the_first(self):
        first, second = self.open(), self.open()
        first.set_marks([("s", "a", "add")])
        self.assertEqual(second.marks_gen(), 1)
        self.assertEqual(second.marks(), [("s", "a", "add", 100.0)])
        second.set_marks([("s", "b", "remove")])
        self.assertEqual(first.marks_gen(), 2)

    def test_marks_survive_a_reopen(self):
        self.open().set_marks([("s", "a", "add")])
        again = self.open()
        self.assertEqual((again.marks_gen(), len(again.marks())), (1, 1))

    def test_selection_round_trip(self):
        state = self.open()
        self.assertIsNone(state.selection("k"))
        state.save_selection("k", "2026-11-28", [("s", "a"), ("t", "b")], 3)
        self.assertEqual(state.selection("k"), ("2026-11-28", [("s", "a"), ("t", "b")], 3))
        state.save_selection("k", "2026-11-29", [], 4)
        self.assertEqual(state.selection("k"), ("2026-11-29", [], 4))
        self.assertIsNone(state.selection("other"))

    def test_the_file_holds_refs_and_never_memory_text(self):
        state = self.open()
        state.set_marks([("s", "ref-1", "add")])
        state.save_selection("k", "2026-11-28", [("s", "ref-1")], 1)
        state.close()
        db = sqlite3.connect(self.path)
        try:
            columns = {row[1] for table in ("marks", "selection", "info")
                       for row in db.execute("PRAGMA table_info(%s)" % table)}
        finally:
            db.close()
        self.assertFalse(columns & {"text", "content", "body"})

    def test_in_memory_state_works(self):
        state = State(":memory:", wall=lambda: 1.0)
        self.addCleanup(state.close)
        state.set_marks([("s", "a", "add")])
        self.assertEqual(state.marks_gen(), 1)

    def test_close_twice_is_fine(self):
        state = self.open()
        state.close()
        state.close()


class StandingServiceTest(unittest.TestCase):
    def setUp(self):
        self.clock = [1_000_000.0]  # 1970-01-12
        self.state = State(":memory:", wall=lambda: self.clock[0])
        self.addCleanup(self.state.close)
        self.standing = Standing(self.state, rule="identity", wall=lambda: self.clock[0])
        self.scans = []
        self.records = {"s": [ident("a", "fact a"), rec("b", "fact b"), ident("c", "fact c", date="2025-05-05")]}

    def scan(self, name):
        self.scans.append(name)
        records = self.records[name]
        if isinstance(records, Exception):
            raise records
        return list(records)

    def core(self, stores=("s",)):
        return self.standing.core(list(stores), OWNER, self.scan)

    def test_today_follows_the_offset(self):
        self.clock[0] = 1_000_000.0  # 1970-01-12 13:46:40 UTC
        self.assertEqual(Standing(self.state, wall=lambda: self.clock[0]).today(), "1970-01-12")
        later = Standing(self.state, utc_offset_hours=14, wall=lambda: self.clock[0])
        self.assertEqual(later.today(), "1970-01-13")
        earlier = Standing(self.state, utc_offset_hours=-14 + 2, wall=lambda: self.clock[0])
        self.assertEqual(earlier.today(), "1970-01-12")
        self.clock[0] = 1_000_000.0 - 14 * 3600  # 1970-01-11 23:46:40 UTC
        self.assertEqual(Standing(self.state, wall=lambda: self.clock[0]).today(), "1970-01-11")

    def test_the_selection_is_the_rule_over_the_scanned_records(self):
        day, chosen, stale = self.core()
        self.assertEqual((day, chosen, stale), ("1970-01-12", [("s", "c"), ("s", "a")], False))

    def test_it_is_cached_for_the_day(self):
        self.core()
        self.core()
        self.assertEqual(self.scans, ["s"])

    def test_a_new_day_recomputes(self):
        self.core()
        self.clock[0] += 86400
        day, _, _ = self.core()
        self.assertEqual((day, self.scans), ("1970-01-13", ["s", "s"]))

    def test_a_mark_recomputes_and_is_applied(self):
        self.core()
        self.assertEqual(self.standing.mark([("s", "b", "add"), ("s", "a", "remove")]), 2)
        _, chosen, stale = self.core()
        self.assertEqual((chosen, stale, self.scans), ([("s", "b"), ("s", "c")], False, ["s", "s"]))

    def test_a_mark_set_by_another_process_is_seen(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)  # runs last: the states below are closed first
        path = os.path.join(folder.name, "standing.db")
        mine = State(path, wall=lambda: self.clock[0])
        other = State(path, wall=lambda: self.clock[0])
        self.addCleanup(mine.close)
        self.addCleanup(other.close)
        standing = Standing(mine, rule="identity", wall=lambda: self.clock[0])
        standing.core(["s"], OWNER, self.scan)
        other.set_marks([("s", "b", "add")])
        _, chosen, _ = standing.core(["s"], OWNER, self.scan)
        self.assertEqual(chosen[0], ("s", "b"))

    def test_the_cache_is_per_set_of_stores_and_ignores_their_order(self):
        self.records["t"] = [ident("t1")]
        self.core(["s"])
        self.core(["s", "t"])
        self.core(["t", "s"])
        self.assertEqual(self.scans, ["s", "s", "t"])

    def test_the_selection_is_saved_in_the_state_under_the_key(self):
        self.records["t"] = []
        self.core(["t", "s"])
        saved = self.state.selection(self.standing._key(["s", "t"]))
        self.assertEqual(saved[:2], ("1970-01-12", [("s", "c"), ("s", "a")]))

    def test_a_raising_scan_gives_the_old_selection_stale_and_leaves_it_stored(self):
        _, first, _ = self.core()
        self.clock[0] += 86400
        self.records["s"] = OSError("store down")
        day, chosen, stale = self.core()
        self.assertEqual((chosen, stale), (first, True))
        self.assertEqual(day, "1970-01-12")  # the day of the selection that is returned
        self.assertEqual(self.state.selection(self.standing._key(["s"]))[0], "1970-01-12")  # not overwritten

    def test_a_raising_scan_after_a_mark_is_stale_too(self):
        _, first, _ = self.core()
        self.standing.mark([("s", "b", "add")])
        self.records["s"] = RuntimeError("down")
        _, chosen, stale = self.core()
        self.assertEqual((chosen, stale), (first, True))

    def test_a_raising_scan_with_nothing_stored_gives_an_empty_stale_answer(self):
        self.records["s"] = OSError("store down")
        self.assertEqual(self.core(), ("1970-01-12", [], True))
        self.assertIsNone(self.state.selection(self.standing._key(["s"])))

    def test_a_scan_that_works_again_replaces_a_stale_answer(self):
        self.core()
        self.clock[0] += 86400
        good = self.records["s"]
        self.records["s"] = OSError("down")
        self.core()
        self.records["s"] = good
        day, _, stale = self.core()
        self.assertEqual((day, stale), ("1970-01-13", False))

    def test_a_marks_on_a_store_that_is_not_taking_part_changes_nothing_there(self):
        self.core()
        self.standing.mark([("other", "x", "add")])
        _, chosen, _ = self.core()
        self.assertEqual(chosen, [("s", "c"), ("s", "a")])

    def test_two_requests_at_the_same_time_scan_once(self):
        import threading
        entered, release = threading.Event(), threading.Event()
        calls = []

        def slow(name):
            calls.append(name)
            entered.set()
            release.wait(5)
            return list(self.records[name])

        results = []
        threads = [threading.Thread(target=lambda: results.append(self.standing.core(["s"], OWNER, slow)))
                   for _ in range(2)]
        threads[0].start()
        entered.wait(5)
        threads[1].start()
        release.set()
        for thread in threads:
            thread.join(5)
        self.assertEqual((len(calls), len(results)), (1, 2))
        self.assertEqual(results[0], results[1])

    def test_overview_is_a_fresh_choice_and_does_not_write_the_cache(self):
        self.standing.mark([("s", "b", "add"), ("s", "a", "remove")])
        view = self.standing.overview(["s"], OWNER, self.scan)
        self.assertEqual(view["day"], "1970-01-12")
        self.assertEqual(view["chosen"], [("s", "b"), ("s", "c")])
        self.assertEqual(view["left_out"], [])
        self.assertEqual([m[:3] for m in view["marks"]], [("s", "a", "remove"), ("s", "b", "add")])  # one time: by ref
        self.assertEqual(view["characters"], len("fact b") + len("fact c"))
        self.assertIsNone(self.state.selection(self.standing._key(["s"])))

    def test_overview_names_what_did_not_fit(self):
        self.records["s"] = [rec("a", "x" * 60), rec("b", "x" * 60)]
        small = Standing(self.state, budget=100, rule="identity", wall=lambda: self.clock[0])
        small.mark([("s", "a", "add"), ("s", "b", "add")])
        view = small.overview(["s"], OWNER, self.scan)
        self.assertEqual((view["chosen"], view["left_out"]), ([("s", "a")], [("s", "b")]))

    def test_detail_chooses_again_saves_it_and_returns_the_parts(self):
        self.core()  # a selection of the day is cached: detail must not take it as it is
        self.state.set_marks([("s", "b", "add"), ("s", "a", "remove")])
        view = self.standing.detail(["s"], OWNER, self.scan)
        self.assertEqual(view["day"], "1970-01-12")
        self.assertEqual(view["chosen"], [("s", "b"), ("s", "c")])
        self.assertEqual(view["left_out"], [])
        self.assertEqual([m[:3] for m in view["marks"]], [("s", "a", "remove"), ("s", "b", "add")])
        self.assertEqual(view["characters"], len("fact b") + len("fact c"))
        self.assertEqual(self.scans, ["s", "s"])

    def test_detail_saves_the_selection_so_the_next_core_call_is_the_same_without_a_scan(self):
        self.standing.detail(["s"], OWNER, self.scan)
        saved = self.state.selection(self.standing._key(["s"]))
        self.assertEqual(saved[:2], ("1970-01-12", [("s", "c"), ("s", "a")]))
        self.assertEqual(self.core(), ("1970-01-12", [("s", "c"), ("s", "a")], False))
        self.assertEqual(self.scans, ["s"])

    def test_detail_replaces_a_selection_that_was_cached_for_older_marks(self):
        self.core()
        self.standing.mark([("s", "b", "add")])
        view = self.standing.detail(["s"], OWNER, self.scan)
        self.assertEqual(self.core(), ("1970-01-12", view["chosen"], False))
        self.assertEqual(self.scans, ["s", "s"])

    def test_detail_names_what_did_not_fit(self):
        self.records["s"] = [rec("a", "x" * 60), rec("b", "x" * 60)]
        small = Standing(self.state, budget=100, rule="identity", wall=lambda: self.clock[0])
        small.mark([("s", "a", "add"), ("s", "b", "add")])
        view = small.detail(["s"], OWNER, self.scan)
        self.assertEqual((view["chosen"], view["left_out"], view["characters"]), ([("s", "a")], [("s", "b")], 60))

    def test_detail_raises_what_the_scan_raises_and_saves_nothing(self):
        self.core()
        self.clock[0] += 86400
        self.records["s"] = OSError("store down")
        with self.assertRaises(OSError):
            self.standing.detail(["s"], OWNER, self.scan)
        self.assertEqual(self.state.selection(self.standing._key(["s"]))[0], "1970-01-12")  # the old selection stays

    def test_overview_still_does_not_write_the_cache(self):
        self.standing.overview(["s"], OWNER, self.scan)
        self.assertIsNone(self.state.selection(self.standing._key(["s"])))

    def test_budget_and_item_max_are_used(self):
        self.records["s"] = [ident("a", "x" * 30), ident("b", "x" * 30)]
        tight = Standing(self.state, budget=100, item_max=20, rule="identity", wall=lambda: self.clock[0])
        self.assertEqual(tight.core(["s"], OWNER, self.scan)[1], [])
        roomy = Standing(State(":memory:"), budget=100, item_max=30, rule="identity", wall=lambda: self.clock[0])
        self.addCleanup(roomy.close)
        self.assertEqual(len(roomy.core(["s"], OWNER, self.scan)[1]), 2)

    def test_the_rule_is_none_by_default_and_is_kept(self):
        self.assertEqual(Standing(self.state).rule, "none")
        self.assertEqual(self.standing.rule, "identity")
        with self.assertRaises(ValueError):
            Standing(self.state, rule="all")

    def test_with_the_rule_off_only_what_the_owner_added_is_in_the_core(self):
        plain = Standing(self.state, wall=lambda: self.clock[0])
        self.assertEqual(plain.core(["s"], OWNER, self.scan), ("1970-01-12", [], False))
        plain.mark([("s", "b", "add")])
        self.assertEqual(plain.core(["s"], OWNER, self.scan)[1], [("s", "b")])
        self.assertEqual(plain.overview(["s"], OWNER, self.scan)["chosen"], [("s", "b")])
        self.assertEqual(plain.detail(["s"], OWNER, self.scan)["chosen"], [("s", "b")])

    def test_the_views_name_the_rule(self):
        self.assertEqual(self.standing.overview(["s"], OWNER, self.scan)["rule"], "identity")
        self.assertEqual(self.standing.detail(["s"], OWNER, self.scan)["rule"], "identity")
        plain = Standing(self.state, wall=lambda: self.clock[0])
        self.assertEqual(plain.overview(["s"], OWNER, self.scan)["rule"], "none")
        self.assertEqual(plain.detail(["s"], OWNER, self.scan)["rule"], "none")

    def test_a_selection_cached_under_another_rule_is_not_served_after_the_setting_changed(self):
        self.assertEqual(self.core()[1], [("s", "c"), ("s", "a")])  # cached for the day under "identity"
        plain = Standing(self.state, rule="none", wall=lambda: self.clock[0])  # same state file, rule switched off
        self.assertEqual(plain.core(["s"], OWNER, self.scan), ("1970-01-12", [], False))
        self.assertEqual(self.scans, ["s", "s"])  # computed again, not read from the cache
        back = Standing(self.state, rule="identity", wall=lambda: self.clock[0])
        self.assertEqual(back.core(["s"], OWNER, self.scan)[1], [("s", "c"), ("s", "a")])
        self.assertEqual(self.scans, ["s", "s"])  # its own selection of the day is still current: kept per rule

    def test_close_closes_the_state(self):
        standing = Standing(State(":memory:"))
        standing.close()
        standing.close()


if __name__ == "__main__":
    unittest.main()
