"""The date_range recall stage: a date phrase in the query puts the memories of that period first, and when nothing
of the period was found it lists some from the stores (the store capability `dated`)."""
import datetime
import json
import os
import tempfile
import time
import unittest
from unittest import mock

from feiyu_memgate import registry
from feiyu_memgate.backends.base import MemoryBackend
from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.client import LocalClient
from feiyu_memgate.config import build_gateway
from feiyu_memgate.core import stages
from feiyu_memgate.core.pool import Pool
from feiyu_memgate.core.recall import RecallContext, recall
from feiyu_memgate.errors import ConfigError
from feiyu_memgate.model import Candidate, Hit

TODAY = "2026-12-04"          # a Friday: "上周" is 2026-11-23 to 2026-11-29
RANGE = ("2026-11-23", "2026-11-29")
QUERY = "上周"


def cand(ref, score, date=None, fields=None, source="s", store=None):
    return Candidate(score=score, source=source, store=store, ref=ref, text="text of " + ref, date=date,
                     fields=dict(fields or {}))


class DatedStore(InMemoryBackend):
    """An in-memory store whose find() returns what the test scripts, and whose dated() can fail or hang."""

    def __init__(self, found=(), fail=False, delay=0.0):
        super().__init__()
        self.found = list(found)
        self.fail, self.delay = fail, delay
        self.calls = []

    def find(self, query, limit, timeout=None, ctl=None):
        return list(self.found)

    def dated(self, start, end, limit, timeout=None, ctl=None):
        self.calls.append((start, end, limit))
        if self.delay:
            time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("boom")
        return super().dated(start, end, limit, timeout, ctl)


class NoDated(MemoryBackend):
    """A store without the capability."""

    writable = False

    def find(self, query, limit, timeout=None, ctl=None):
        return []


class Garbage(NoDated):
    def dated(self, start, end, limit, timeout=None, ctl=None):
        return "not a list"


def week_store(**options):
    """A store holding six memories of last week, one on each side of it, and one dated by its event."""
    store = DatedStore(**options)
    for ref, day in (("m24", "2026-11-24"), ("m25", "2026-11-25"), ("m26", "2026-11-26"), ("m27", "2026-11-27"),
                     ("m28", "2026-11-28"), ("m29", "2026-11-29"), ("m22", "2026-11-22"), ("m30", "2026-11-30")):
        store.put("text of " + ref, ref=ref, date=day)
    return store


class Case(unittest.TestCase):
    def setUp(self):
        self.pool = Pool()
        self.addCleanup(self.pool.close)

    def ctx(self, query=QUERY, stores=None, limit=5, today=TODAY, seconds=3.0, **kw):
        self.notes, self.lines = [], []
        context = dict(kw.pop("context", {}))
        if today is not None:
            context["today"] = today
        ctx = RecallContext(query, limit, pool=self.pool, notes=self.notes, context=context, log=self.lines.append,
                            deadline=time.monotonic() + seconds, **kw)
        ctx.stores = dict(stores or {})
        return ctx

    def prepare(self, stage, cands, query=QUERY, stores=None, **kw):
        ctx = self.ctx(query, stores, **kw)
        return stage.prepare(cands, ctx), ctx

    @staticmethod
    def ids(items):
        return [c.ref for c in items]


# ------------------------------------------------------------------ the engine

class EngineTest(unittest.TestCase):
    def test_a_context_starts_with_no_stores(self):
        ctx = RecallContext("q", 5, pool=None)
        self.assertEqual(ctx.stores, {})

    def test_recall_gives_the_stages_a_copy_of_the_stores_in_order(self):
        seen = []

        class Spy(stages.RecallStage):
            def prepare(self, candidates, ctx):
                seen.append(ctx.stores)
                return candidates

        pool = Pool()
        self.addCleanup(pool.close)
        stores = {"b": InMemoryBackend(), "a": InMemoryBackend()}
        ctx = RecallContext("q", 5, pool=pool)
        recall(stores, [Spy()], ctx)
        self.assertEqual(list(seen[0]), ["b", "a"])
        self.assertIs(seen[0]["a"], stores["a"])
        self.assertIsNot(seen[0], stores)
        stores["c"] = InMemoryBackend()  # the request's own copy does not follow later changes
        self.assertEqual(list(seen[0]), ["b", "a"])


# ------------------------------------------------------------------ options

class OptionsTest(unittest.TestCase):
    def test_the_defaults(self):
        stage = stages.DateRange()
        self.assertEqual((stage.mode, stage.add, stage.add_when, stage.add_for, stage.future, stage.utc_offset_hours),
                         ("prefer", 4, "none", "past", True, None))

    def test_the_ranges(self):
        for options in ({"mode": "only"}, {"mode": "prefer"}, {"add": 0}, {"add": 8}, {"add_when": "always"},
                        {"add_when": "none"}, {"add_for": "past"}, {"add_for": "any"},
                        {"future": False}, {"utc_offset_hours": -12}, {"utc_offset_hours": 14},
                        {"utc_offset_hours": 8}, {"utc_offset_hours": 5.5}, {"utc_offset_hours": 0},
                        {"utc_offset_hours": None}, {"clock": lambda: datetime.datetime.now(datetime.timezone.utc)}):
            stages.DateRange(**options)
        for options in ({"mode": "x"}, {"mode": None}, {"mode": 1}, {"add": -1}, {"add": 9}, {"add": 1.5},
                        {"add": True}, {"add": "4"}, {"add_when": "x"}, {"add_when": True},
                        {"add_when": "bare"}, {"add_for": "x"}, {"add_for": None}, {"add_for": True},
                        {"add_for": "Past"}, {"future": "yes"},
                        {"future": 1}, {"future": None}, {"utc_offset_hours": True}, {"utc_offset_hours": "8"},
                        {"utc_offset_hours": 15}, {"utc_offset_hours": -13}, {"utc_offset_hours": float("nan")},
                        {"utc_offset_hours": float("inf")}, {"clock": "now"}):
            with self.assertRaises(ConfigError, msg=options):
                stages.DateRange(**options)

    def test_it_is_registered_and_is_not_a_default_stage(self):
        stage = registry.create("recall_stage", {"type": "date_range", "mode": "only", "add": 2})
        self.assertIsInstance(stage, stages.DateRange)
        self.assertEqual(stage.name, "date_range")
        self.assertEqual((stage.mode, stage.add), ("only", 2))
        self.assertNotIn("date_range", stages.DEFAULT_STAGES)

    def test_it_acts_after_the_score_lines_and_placement_is_checked(self):
        self.assertEqual(stages.DateRange.after, ("min_score", "relative_score"))
        wrong = [registry.create("recall_stage", "date_range"), registry.create("recall_stage", "min_score")]
        self.assertEqual(stages.misplaced(wrong), ["date_range"])
        right = [registry.create("recall_stage", n) for n in ("min_score", "relative_score", "date_range")]
        self.assertEqual(stages.misplaced(right), [])

    def test_a_bad_option_in_a_configuration_is_refused(self):
        cfg = {"stores": {"private": {"type": "inmemory"}},
               "clients": {"owner": {"recall": ["private"], "write": "private"}},
               "recall": {"stages": ["min_score", {"type": "date_range", "add": 9}]}}
        with self.assertRaises(ConfigError):
            build_gateway(cfg, env={}, log=lambda line: None)


# ------------------------------------------------------------------ "today"

class TodayTest(Case):
    def yesterday_wins(self, stage, **kw):
        """Which day the stage takes as today, seen from a request for "昨天": the candidate dated the day before
        today is of the range, so it comes first."""
        yesterday = kw.pop("yesterday")
        cands = [cand("other", 0.9, "2020-01-01"), cand("of-range", 0.5, yesterday)]
        out, _ = self.prepare(stage, cands, query="昨天", **kw)
        return self.ids(out)[0] == "of-range"

    def test_the_context_today_wins_over_the_clock(self):
        stage = stages.DateRange(clock=lambda: datetime.datetime(2030, 1, 1, tzinfo=datetime.timezone.utc))
        self.assertTrue(self.yesterday_wins(stage, yesterday="2026-12-03", today="2026-12-04"))

    def test_without_one_the_clock_is_today_in_utc(self):
        stage = stages.DateRange(clock=lambda: datetime.datetime(2026, 12, 4, 23, 30, tzinfo=datetime.timezone.utc))
        self.assertTrue(self.yesterday_wins(stage, yesterday="2026-12-03", today=None))

    def test_the_offset_moves_the_clock(self):
        clock = lambda: datetime.datetime(2026, 12, 4, 23, 30, tzinfo=datetime.timezone.utc)  # noqa: E731
        for offset, yesterday in ((8, "2026-12-04"), (-12, "2026-12-03"), (0.25, "2026-12-03"), (0.5, "2026-12-04"),
                                  (14, "2026-12-04"), (0, "2026-12-03")):
            with self.subTest(offset=offset):
                self.assertTrue(self.yesterday_wins(stages.DateRange(clock=clock, utc_offset_hours=offset),
                                                    yesterday=yesterday, today=None))

    def test_a_context_today_that_is_not_a_real_day_is_ignored(self):
        stage = stages.DateRange(clock=lambda: datetime.datetime(2026, 12, 4, 12, 0, tzinfo=datetime.timezone.utc))
        for bad in ("2026-13-45", "20261204", "2026-12-04T00:00", "2026-2-3", "", "tomorrow", 20261204, True, None):
            with self.subTest(today=bad):
                self.assertTrue(self.yesterday_wins(stage, yesterday="2026-12-03", today=bad))
        self.assertTrue(self.yesterday_wins(stage, yesterday="2026-12-03", today=None, context={"today": 5}))

    def test_the_default_clock_is_the_utc_clock(self):
        stage = stages.DateRange()
        before = datetime.datetime.now(datetime.timezone.utc).date()
        won = self.yesterday_wins(stage, yesterday=(before - datetime.timedelta(days=1)).isoformat(), today=None)
        if datetime.datetime.now(datetime.timezone.utc).date() == before:  # not across midnight
            self.assertTrue(won)


# ------------------------------------------------------------------ no phrase, no effect

class NoPhraseTest(Case):
    def cands(self):
        return [cand("a", 0.9, "2026-11-24"), cand("b", 0.7, "2026-12-01"), cand("c", 0.5)]

    def assert_untouched(self, query, stage=None, **kw):
        stage = stage or stages.DateRange(add_when="always")
        store = week_store()
        cands = self.cands()
        before = [(c, c.score, dict(c.meta), c.text, c.date, dict(c.fields)) for c in cands]
        out, ctx = self.prepare(stage, cands, query=query, stores={"s": store}, **kw)
        self.assertIs(out, cands)
        self.assertEqual([(c, c.score, dict(c.meta), c.text, c.date, dict(c.fields)) for c in out], before)
        self.assertEqual(self.notes, [])
        self.assertEqual(self.lines, [])
        self.assertEqual(store.calls, [])  # nothing was listed

    def test_a_query_without_a_phrase(self):
        for query in ("你好吗", "what is up", "那天晚上发生了什么", "", "上次的事"):
            with self.subTest(query=query):
                self.assert_untouched(query)

    def test_a_future_phrase_when_future_is_false(self):
        for query in ("明天", "next week", "下个月", "后天去哪玩", "in 3 days"):
            with self.subTest(query=query):
                self.assert_untouched(query, stages.DateRange(future=False, add_when="always"))

    def test_a_future_phrase_counts_when_future_is_true(self):
        out, ctx = self.prepare(stages.DateRange(), self.cands(), query="明天")
        self.assertEqual(self.notes, ["date-range"])

    def test_a_phrase_that_is_not_in_the_future_counts_with_future_false(self):
        out, ctx = self.prepare(stages.DateRange(future=False), self.cands(), query="上周")
        self.assertEqual(self.notes, ["date-range"])

    def test_the_whole_default_pipeline_answers_the_same_with_and_without_the_stage(self):
        def build(with_stage):
            names = list(stages.DEFAULT_STAGES)
            if with_stage:
                names.insert(names.index("newer_first"), "date_range")
            return [registry.create("recall_stage", n) for n in names]

        def answer(stage_list, query):
            store = InMemoryBackend()
            store.put("主人喜欢吃冰淇淋", ref="a", date="2026-11-24")
            store.put("主人养了一只狗", ref="b", date="2026-11-26")
            store.put("写代码调试程序", ref="c", date="2026-11-01")
            ctx = RecallContext(query, 5, pool=self.pool, notes=[], context={"today": TODAY})
            return recall({"s": store}, stage_list, ctx), ctx.notes

        for query in ("主人喜欢吃什么冰淇淋", "写代码", "完全无关的一句话", "你好"):
            with self.subTest(query=query):
                self.assertEqual(answer(build(True), query), answer(build(False), query))


# ------------------------------------------------------------------ what is of the range

class RangeTest(Case):
    def test_a_candidate_is_of_the_range_by_its_day_event_date_first(self):
        cands = [cand("late", 0.9, "2026-12-01", {"event_date": "2026-11-25"}),   # said late, about last week
                 cand("early", 0.8, "2026-11-25", {"event_date": "2026-12-01"}),  # said last week, about this one
                 cand("bad", 0.7, "2026-11-25", {"event_date": "2026-02-30"}),    # a bad event date: the date counts
                 cand("none", 0.6), cand("worded", 0.5, "last tuesday"),
                 cand("first", 0.45, "2026-11-23"), cand("last", 0.4, "2026-11-29"),
                 cand("before", 0.35, "2026-11-22"), cand("after", 0.3, "2026-11-30")]
        out, _ = self.prepare(stages.DateRange(mode="only", add=0), cands)
        self.assertEqual(self.ids(out), ["late", "bad", "first", "last"])

    def test_only_drops_the_others_and_keeps_the_scores(self):
        cands = [cand("a", 0.9, "2026-12-01"), cand("b", 0.8, "2026-11-24"), cand("c", 0.7), cand("d", 0.6, "2026-11-25")]
        out, _ = self.prepare(stages.DateRange(mode="only", add=0), cands)
        self.assertEqual([(c.ref, c.score) for c in out], [("b", 0.8), ("d", 0.6)])
        self.assertEqual(out[0].meta, {})

    def test_prefer_exchanges_scores_so_the_range_takes_the_highest(self):
        a, b, c, d = (cand("a", 0.9, "2026-12-01"), cand("b", 0.8, "2026-11-24"), cand("c", 0.7, "2026-12-02"),
                      cand("d", 0.6, "2026-11-25"))
        out, _ = self.prepare(stages.DateRange(add=0), [a, b, c, d])
        self.assertEqual([(x.ref, x.score) for x in out], [("b", 0.9), ("d", 0.8), ("a", 0.7), ("c", 0.6)])
        self.assertEqual([x.meta["similarity"] for x in out], [0.8, 0.6, 0.9, 0.7])  # the scores they came with
        self.assertEqual(sorted(x.score for x in out), [0.6, 0.7, 0.8, 0.9])  # the multiset is unchanged
        self.assertTrue(all(x is y for x, y in zip(out, [b, d, a, c])))  # the same objects

    def test_prefer_keeps_an_existing_similarity(self):
        a, b = cand("a", 0.9, "2026-12-01"), cand("b", 0.8, "2026-11-24")
        a.meta["similarity"] = 0.99
        self.prepare(stages.DateRange(add=0), [a, b])
        self.assertEqual(a.meta["similarity"], 0.99)
        self.assertEqual(b.meta["similarity"], 0.8)

    def test_prefer_keeps_each_groups_own_order_also_on_equal_scores(self):
        cands = [cand("o1", 0.5), cand("r1", 0.5, "2026-11-24"), cand("o2", 0.5), cand("r2", 0.5, "2026-11-25")]
        out, _ = self.prepare(stages.DateRange(add=0), cands)
        self.assertEqual(self.ids(out), ["r1", "r2", "o1", "o2"])
        self.assertEqual([c.score for c in out], [0.5] * 4)

    def test_prefer_when_the_range_is_on_top_already_changes_nothing_but_the_note(self):
        cands = [cand("r", 0.9, "2026-11-24"), cand("o", 0.5, "2026-12-01")]
        out, _ = self.prepare(stages.DateRange(add=0), cands)
        self.assertEqual([(c.ref, c.score, c.meta) for c in out], [("r", 0.9, {}), ("o", 0.5, {})])
        self.assertEqual(self.notes, ["date-range"])

    def test_prefer_when_none_is_of_the_range_changes_no_score(self):
        cands = [cand("a", 0.9, "2026-12-01"), cand("b", 0.5)]
        out, _ = self.prepare(stages.DateRange(add=0), cands)
        self.assertEqual([(c.ref, c.score) for c in out], [("a", 0.9), ("b", 0.5)])

    def test_the_note_is_one_word_without_dates_and_is_written_once(self):
        out, ctx = self.prepare(stages.DateRange(add=0), [cand("a", 0.9, "2026-11-24")])
        self.assertEqual(self.notes, ["date-range"])
        stages.DateRange(add=0).prepare(out, ctx)
        self.assertEqual(self.notes, ["date-range"])

    def test_a_ranges_candidates_come_first_in_the_recall(self):
        store = DatedStore(found=[Hit(ref="x", score=0.9, text="outside", date="2026-12-01"),
                                  Hit(ref="y", score=0.6, text="inside", date="2026-11-25")])
        ctx = RecallContext(QUERY, 5, pool=self.pool, context={"today": TODAY})
        out = recall({"s": store}, [stages.DateRange(add=0)], ctx)
        self.assertEqual([r["id"] for r in out["results"]], ["y", "x"])
        self.assertEqual([r["score"] for r in out["results"]], [0.9, 0.6])


# ------------------------------------------------------------------ listing

class ListingTest(Case):
    def run_stage(self, cands, options=None, stores=None, query=QUERY, **kw):
        stores = {"s": week_store()} if stores is None else stores
        out, ctx = self.prepare(stages.DateRange(**(options or {})), cands, query=query, stores=stores, **kw)
        return out, ctx, stores

    def test_when_no_candidate_is_of_the_range_the_newest_are_added(self):
        a = cand("a", 0.8, "2026-12-01")
        out, _, stores = self.run_stage([a])
        self.assertEqual(self.ids(out), ["m29", "m28", "m27", "m26", "a"])
        added = out[:4]
        for item, score in zip(added, (0.96, 0.92, 0.88, 0.84)):  # evenly between 0.8 and 1.0
            self.assertAlmostEqual(item.score, score)
        self.assertEqual(a.score, 0.8)
        self.assertIs(out[4], a)
        self.assertEqual(stores["s"].calls, [RANGE + (5,)])  # asked for room + the candidates already there

    def test_an_added_memory_is_a_candidate_of_the_store_it_came_from(self):
        store = DatedStore()
        store.put("said on the 24th", ref="m", date="2026-11-24", fields={"speaker": "owner", "event_date": "2026-11-25"})
        out, _, _ = self.run_stage([], stores={"mine": store})
        (item,) = out
        self.assertEqual((item.source, item.ref, item.text, item.date), ("mine", "m", "said on the 24th", "2026-11-24"))
        self.assertIs(item.store, store)
        self.assertEqual(item.fields, {"speaker": "owner", "event_date": "2026-11-25"})
        self.assertIsNot(item.fields, store.record("m")["fields"])
        self.assertIs(item.meta["by_date"], True)
        self.assertAlmostEqual(item.score, 0.5)  # alone: halfway between 0.0 and 1.0

    def test_scores_spread_strictly_between_the_lowest_of_the_range_and_the_highest_outside(self):
        cands = [cand("r", 0.6, "2026-11-24"), cand("o", 0.9, "2026-12-01")]
        out, _, _ = self.run_stage(cands, {"add_when": "always", "add": 2})
        # after the exchange r holds 0.9 and o 0.6: hi = 0.9, lo = 0.6
        self.assertEqual(self.ids(out), ["r", "m29", "m28", "o"])
        self.assertEqual(out[0].score, 0.9)
        self.assertAlmostEqual(out[1].score, 0.8)
        self.assertAlmostEqual(out[2].score, 0.7)
        self.assertEqual(out[3].score, 0.6)

    def test_with_nothing_outside_the_low_end_is_zero(self):
        out, _, _ = self.run_stage([], {"add": 3})
        self.assertEqual(self.ids(out), ["m29", "m28", "m27"])
        for item, score in zip(out, (0.75, 0.5, 0.25)):
            self.assertAlmostEqual(item.score, score)

    def test_in_only_mode_the_low_end_is_zero_too(self):
        out, _, _ = self.run_stage([cand("o", 0.9, "2026-12-01")], {"mode": "only", "add": 1})
        self.assertEqual(self.ids(out), ["m29"])
        self.assertAlmostEqual(out[0].score, 0.5)

    def test_when_the_two_ends_meet_every_added_memory_gets_that_score(self):
        cands = [cand("r", 0.7, "2026-11-24"), cand("o", 0.7, "2026-12-01")]
        out, _, _ = self.run_stage(cands, {"add_when": "always", "add": 2})
        self.assertEqual(self.ids(out), ["r", "m29", "m28", "o"])
        self.assertEqual([c.score for c in out], [0.7, 0.7, 0.7, 0.7])

    def test_no_score_leaves_zero_to_one(self):
        cands = [cand("r", 3.0, "2026-11-24"), cand("o", 0.5, "2026-12-01")]
        out, _, _ = self.run_stage(cands, {"add_when": "always", "add": 4}, limit=8)
        self.assertTrue(all(0.0 <= c.score <= 1.0 for c in out if c.meta.get("by_date")))

    def test_add_is_the_most_listed_and_zero_lists_nothing(self):
        for add, expected in ((1, ["m29"]), (2, ["m29", "m28"]), (8, ["m29", "m28", "m27", "m26", "m25", "m24"])):
            with self.subTest(add=add):
                out, _, _ = self.run_stage([], {"add": add}, limit=10)
                self.assertEqual(self.ids(out), expected)
        out, _, stores = self.run_stage([cand("o", 0.5)], {"add": 0})
        self.assertEqual(self.ids(out), ["o"])
        self.assertEqual(stores["s"].calls, [])

    def test_the_room_is_what_the_limit_leaves_after_the_candidates_of_the_range(self):
        cands = [cand("r1", 0.9, "2026-11-24"), cand("r2", 0.8, "2026-11-25"), cand("r3", 0.7, "2026-11-26")]
        out, _, stores = self.run_stage(cands, {"add_when": "always"}, limit=5)
        self.assertEqual(self.ids(out), ["r1", "r2", "r3", "m29", "m28"])  # min(4, 5 - 3)
        out, _, stores = self.run_stage(cands, {"add_when": "always"}, limit=3)
        self.assertEqual(self.ids(out), ["r1", "r2", "r3"])  # no room: no listing
        self.assertEqual(stores["s"].calls, [])
        out, _, stores = self.run_stage(cands, {"add_when": "always"}, limit=2)
        self.assertEqual(stores["s"].calls, [])

    def test_the_candidates_outside_the_range_do_not_use_up_the_room(self):
        cands = [cand("o%d" % i, 0.9 - i / 100, "2026-12-01") for i in range(6)]
        out, _, _ = self.run_stage(cands, limit=5)
        self.assertEqual(self.ids(out)[:4], ["m29", "m28", "m27", "m26"])

    def test_a_memory_that_is_a_candidate_already_is_not_added(self):
        cands = [cand("m29", 0.9, "2026-11-29", source="s"), cand("o", 0.5, "2026-12-01")]
        out, _, stores = self.run_stage(cands, {"add_when": "always"})
        self.assertEqual(self.ids(out), ["m29", "m28", "m27", "m26", "m25", "o"])  # the one of the range, 4 added, the rest
        self.assertIs(out[0], cands[0])
        self.assertEqual(stores["s"].calls, [RANGE + (4 + 2,)])

    def test_a_candidate_of_another_source_with_the_same_ref_does_not_block_a_listing(self):
        cands = [cand("m29", 0.9, "2026-12-01", source="other")]
        out, _, _ = self.run_stage(cands, {"add": 1})
        self.assertEqual([(c.source, c.ref) for c in out], [("s", "m29"), ("other", "m29")])

    def test_add_when_none_lists_only_when_no_candidate_of_the_range_is_left(self):
        _, _, stores = self.run_stage([cand("r", 0.9, "2026-11-24")])
        self.assertEqual(stores["s"].calls, [])
        _, _, stores = self.run_stage([cand("o", 0.9, "2026-12-01")])
        self.assertEqual(len(stores["s"].calls), 1)
        _, _, stores = self.run_stage([])
        self.assertEqual(len(stores["s"].calls), 1)

    def test_add_when_none_looks_after_only_mode_dropped_the_others(self):
        out, _, stores = self.run_stage([cand("o", 0.9, "2026-12-01")], {"mode": "only"})
        self.assertEqual(len(stores["s"].calls), 1)
        self.assertEqual(self.ids(out), ["m29", "m28", "m27", "m26"])

    def test_add_when_always_lists_beside_the_candidates_of_the_range(self):
        out, _, stores = self.run_stage([cand("r", 0.9, "2026-11-24")], {"add_when": "always"})
        self.assertEqual(len(stores["s"].calls), 1)
        self.assertEqual(self.ids(out)[0], "r")
        self.assertEqual(len(out), 5)

    def test_add_when_bare_and_bare_chars_are_gone(self):
        for options in ({"type": "date_range", "add_when": "bare"}, {"type": "date_range", "bare_chars": 6}):
            with self.assertRaises(ConfigError, msg=options):
                registry.create("recall_stage", options)
        with self.assertRaises(ConfigError) as caught:
            registry.create("recall_stage", {"type": "date_range", "bare_chars": 6})
        self.assertIn("bare_chars", str(caught.exception))
        with self.assertRaises(ConfigError) as caught:
            stages.DateRange(add_when="bare")
        self.assertEqual(str(caught.exception), "date_range: add_when must be one of none, always")
        self.assertFalse(hasattr(stages.DateRange, "_bare"))

    def test_add_for_must_be_past_or_any(self):
        with self.assertRaises(ConfigError) as caught:
            stages.DateRange(add_for="x")
        self.assertEqual(str(caught.exception), "date_range: add_for must be one of past, any")

    def test_add_for_past_lists_only_for_a_period_that_is_over(self):
        for query, listed in (("上周", True), ("昨天", True), ("上个月", True), ("去年", True), ("last week", True),
                              ("今天", False), ("这周", False), ("最近", False), ("明天", False),
                              ("下个月", False), ("这个月", False), ("this week", False), ("next week", False)):
            with self.subTest(query=query):
                _, _, stores = self.run_stage([], query=query)
                self.assertEqual(len(stores["s"].calls), 1 if listed else 0)
                _, _, stores = self.run_stage([], {"add_for": "any"}, query=query)
                self.assertEqual(len(stores["s"].calls), 1)

    def test_add_for_past_with_add_when_always_still_does_not_list_for_the_present(self):
        _, _, stores = self.run_stage([], {"add_when": "always"}, query="今天")
        self.assertEqual(stores["s"].calls, [])

    def test_add_for_past_still_puts_the_candidates_of_the_period_first(self):
        cands = [cand("o", 0.9, "2026-11-01"), cand("t", 0.5, "2026-12-04")]
        out, _, stores = self.run_stage(cands, query="今天")
        self.assertEqual(self.ids(out), ["t", "o"])
        self.assertEqual([c.score for c in out], [0.9, 0.5])
        self.assertEqual(stores["s"].calls, [])
        out, _, _ = self.run_stage(cands, {"mode": "only"}, query="今天")
        self.assertEqual(self.ids(out), ["t"])

    def test_add_when_none_does_not_look_at_the_rest_of_the_sentence(self):
        _, _, stores = self.run_stage([], query="上周我们聊了很多很多很多事情吧")
        self.assertEqual(len(stores["s"].calls), 1)

    def test_every_store_with_the_capability_is_listed_newest_first_a_tie_in_the_order_of_the_stores(self):
        one, two = DatedStore(), DatedStore()
        one.put("one", ref="a1", date="2026-11-24")
        one.put("one", ref="a2", date="2026-11-28")
        two.put("two", ref="b1", date="2026-11-28")
        two.put("two", ref="b2", date="2026-11-29")
        out, _, _ = self.run_stage([], {"add": 4}, stores={"first": one, "second": two, "plain": NoDated()})
        self.assertEqual([(c.source, c.ref) for c in out],
                         [("second", "b2"), ("first", "a2"), ("second", "b1"), ("first", "a1")])
        out, _, _ = self.run_stage([], {"add": 4}, stores={"second": two, "first": one})
        self.assertEqual([(c.source, c.ref) for c in out][1:3], [("second", "b1"), ("first", "a2")])

    def test_a_tie_inside_a_store_follows_the_stores_own_order(self):
        store = DatedStore()
        for ref in ("z", "m", "a"):
            store.put("t", ref=ref, date="2026-11-24")
        out, _, _ = self.run_stage([], {"add": 3}, stores={"s": store})
        self.assertEqual(self.ids(out), ["a", "m", "z"])

    def test_a_listed_memory_outside_the_range_or_without_a_day_is_not_taken(self):
        class Liar(NoDated):
            def dated(self, start, end, limit, timeout=None, ctl=None):
                return [Hit(ref="late", score=0.0, text="t", date="2026-12-01"), Hit(ref="none", score=0.0, text="t"),
                        Hit(ref="good", score=0.0, text="t", date="2026-11-24"),
                        Hit(ref="good", score=0.0, text="t", date="2026-11-24")]
        out, _, _ = self.run_stage([], stores={"s": Liar()})
        self.assertEqual(self.ids(out), ["good"])

    def test_a_store_without_the_capability_is_left_alone_without_a_word(self):
        out, ctx, _ = self.run_stage([cand("o", 0.5)], stores={"plain": NoDated(), "s": week_store()})
        self.assertEqual(self.ids(out)[0], "m29")
        self.assertEqual(self.notes, ["date-range"])
        self.assertEqual(self.lines, [])

    def test_with_no_store_at_all_nothing_is_listed(self):
        out, _, _ = self.run_stage([cand("o", 0.5)], stores={})
        self.assertEqual(self.ids(out), ["o"])

    def test_a_context_without_stores_is_fine(self):
        stage = stages.DateRange()
        ctx = RecallContext(QUERY, 5, pool=self.pool, context={"today": TODAY}, notes=[])
        del ctx.stores
        self.assertEqual(self.ids(stage.prepare([cand("o", 0.5)], ctx)), ["o"])


# ------------------------------------------------------------------ failures

class FailureTest(Case):
    def test_a_store_that_raises_is_a_fault_and_the_others_are_still_listed(self):
        bad = week_store(fail=True)
        good = DatedStore()
        good.put("t", ref="g", date="2026-11-24")
        out, ctx = self.prepare(stages.DateRange(), [cand("o", 0.5)], stores={"bad": bad, "good": good})
        self.assertEqual(self.ids(out), ["g", "o"])
        self.assertEqual(self.notes, ["date-range", "date-range-failed"])
        self.assertEqual(self.lines, ["piece-error client=- date-range-failed stage=date_range where=dated "
                                      "error=RuntimeError"])

    def test_nothing_logged_holds_the_query_a_text_a_date_or_an_id(self):
        bad = week_store(fail=True)
        self.prepare(stages.DateRange(), [cand("secret-ref", 0.5)], query="上周我们聊了什么事情", stores={"s": bad})
        line = " ".join(self.lines + self.notes)
        for word in ("上周", "聊", "text of", "secret-ref", "m29", "2026", "-11-"):
            self.assertNotIn(word, line)

    def test_a_store_that_answers_with_rubbish_is_a_fault(self):
        out, _ = self.prepare(stages.DateRange(), [cand("o", 0.5)], stores={"g": Garbage()})
        self.assertEqual(self.ids(out), ["o"])
        self.assertEqual(self.notes, ["date-range", "date-range-failed"])
        self.assertEqual(self.lines, ["piece-error client=- date-range-failed stage=date_range where=dated "
                                      "error=bad-result"])

    def test_a_store_that_hangs_costs_one_second_at_most_and_nothing_else(self):
        slow = week_store(delay=1.3)
        started = time.monotonic()
        out, _ = self.prepare(stages.DateRange(), [cand("o", 0.5)], stores={"s": slow})
        self.assertLess(time.monotonic() - started, 1.25)
        self.assertEqual(self.ids(out), ["o"])
        self.assertEqual(self.notes, ["date-range", "date-range-failed"])
        self.assertEqual(self.lines, ["piece-error client=- date-range-failed stage=date_range where=dated "
                                      "error=no-result"])

    def test_all_the_listings_of_one_request_share_one_budget(self):
        stores = {"a": week_store(delay=1.3), "b": week_store(delay=1.3), "c": week_store(delay=1.3)}
        started = time.monotonic()
        out, _ = self.prepare(stages.DateRange(), [cand("o", 0.5)], stores=stores)
        self.assertLess(time.monotonic() - started, 1.25)
        self.assertEqual(self.ids(out), ["o"])
        self.assertEqual(len(stores["b"].calls) + len(stores["c"].calls), 0)  # the budget was gone

    def test_a_few_milliseconds_left_do_not_start_another_listing(self):
        # A timed wait may return a little early (on Windows by up to one timer tick), so after one store used up
        # the shared second the clock can still read a few milliseconds before its end. That is not time for a
        # listing: the stage gives a listing 0.05 s at least.
        now = [1000.0]

        class Late(DatedStore):
            def dated(self, start, end, limit, timeout=None, ctl=None):
                self.calls.append((start, end, limit))
                now[0] += 0.99
                return []

        stores = {"a": Late(), "b": week_store()}
        self.notes, self.lines = [], []
        ctx = RecallContext(QUERY, 5, pool=self.pool, notes=self.notes, context={"today": TODAY},
                            log=self.lines.append, clock=lambda: now[0], deadline=1003.0)
        ctx.stores = stores
        out = stages.DateRange().prepare([cand("o", 0.5)], ctx)
        self.assertEqual(len(stores["a"].calls), 1)
        self.assertEqual(stores["b"].calls, [])
        self.assertEqual(self.ids(out), ["o"])

    def test_with_enough_left_the_next_store_is_still_asked(self):
        now = [1000.0]

        class Quick(DatedStore):
            def dated(self, start, end, limit, timeout=None, ctl=None):
                self.calls.append((start, end, limit))
                now[0] += 0.9
                return []

        stores = {"a": Quick(), "b": week_store()}
        self.notes, self.lines = [], []
        ctx = RecallContext(QUERY, 5, pool=self.pool, notes=self.notes, context={"today": TODAY},
                            log=self.lines.append, clock=lambda: now[0], deadline=1003.0)
        ctx.stores = stores
        stages.DateRange().prepare([cand("o", 0.5)], ctx)
        self.assertEqual(len(stores["b"].calls), 1)

    def test_the_budget_is_at_most_half_of_what_is_left(self):
        slow = week_store(delay=1.0)
        started = time.monotonic()
        out, _ = self.prepare(stages.DateRange(), [cand("o", 0.5)], stores={"s": slow}, seconds=0.8)
        self.assertLess(time.monotonic() - started, 0.7)
        self.assertEqual(self.ids(out), ["o"])

    def test_an_exception_inside_the_stage_is_a_fault_and_the_candidates_come_back_as_they_were(self):
        cands = [cand("a", 0.9, "2026-12-01"), cand("b", 0.5, "2026-11-24")]
        with mock.patch("feiyu_memgate.core.stages.dates.find_range", side_effect=RuntimeError("boom")):
            out, _ = self.prepare(stages.DateRange(), cands)
        self.assertIs(out, cands)
        self.assertEqual([(c.ref, c.score, c.meta) for c in out], [("a", 0.9, {}), ("b", 0.5, {})])
        self.assertEqual(self.notes, ["date-range-failed"])
        self.assertEqual(self.lines, ["piece-error client=- date-range-failed stage=date_range where=prepare "
                                      "error=RuntimeError"])

    def test_an_exception_after_the_range_was_found_leaves_the_scores_as_they_were(self):
        cands = [cand("a", 0.9, "2026-12-01"), cand("b", 0.5, "2026-11-24")]
        with mock.patch("feiyu_memgate.core.stages.memory_day", side_effect=[None, RuntimeError("boom")]):
            out, _ = self.prepare(stages.DateRange(), cands)
        self.assertIs(out, cands)
        self.assertEqual([(c.ref, c.score, c.meta) for c in out], [("a", 0.9, {}), ("b", 0.5, {})])
        self.assertIn("date-range-failed", self.notes)


# ------------------------------------------------------------------ in a recall

class RecallTest(Case):
    def pipeline(self, *extra, with_stage=True, **options):
        names = ["min_score", "relative_score"] + ([registry.create("recall_stage", {"type": "date_range", **options})]
                                                   if with_stage else [])
        names += list(extra) or ["record_audience", "fill_text", "drop_oversize", "redact", "dedupe", "budget"]
        return [registry.create("recall_stage", n) if isinstance(n, str) else n for n in names]

    def store(self):
        store = InMemoryBackend()
        store.put("一起去公园散步", ref="park", date="2026-11-25")
        store.put("一起看电影到深夜", ref="film", date="2026-11-27")
        store.put("夏天去海边游泳", ref="sea", date="2026-07-15")
        store.put("主人喜欢吃冰淇淋", ref="ice", date="2026-12-01")
        return store

    def test_a_request_whose_finds_return_nothing_gets_the_memories_of_the_range(self):
        for with_stage, expected in ((False, []), (True, ["film", "park"])):
            with self.subTest(with_stage=with_stage):
                ctx = RecallContext("上周我都忙了些啥", 5, pool=self.pool, context={"today": TODAY}, notes=[])
                out = recall({"s": self.store()}, self.pipeline(with_stage=with_stage, add_when="always"), ctx)
                self.assertEqual([r["id"] for r in out["results"]], expected)

    def test_the_added_memories_are_read_cleaned_and_counted_like_any_other(self):
        class Marker(stages.RecallStage):
            """What a stage after this one sees: the memories date_range added are in front of it."""

            def prepare(self, candidates, ctx):
                self.seen = [(c.ref, c.meta.get("by_date")) for c in candidates]
                return candidates

        marker = Marker()
        stage_list = self.pipeline(marker, "fill_text", "redact", "budget")
        ctx = RecallContext(QUERY, 5, pool=self.pool, context={"today": TODAY}, notes=[])
        out = recall({"s": self.store()}, stage_list, ctx)
        self.assertEqual(marker.seen, [("film", True), ("park", True)])
        self.assertEqual([r["text"] for r in out["results"]], ["一起看电影到深夜", "一起去公园散步"])
        # budget counts them: a budget that fits one only delivers one, and the other is "more"
        small = self.pipeline(registry.create("recall_stage", {"type": "budget", "max_chars": 12}), with_stage=True)
        ctx = RecallContext(QUERY, 5, pool=self.pool, context={"today": TODAY}, notes=[])
        out = recall({"s": self.store()}, small, ctx)
        self.assertEqual(len(out["results"]), 1)
        self.assertEqual(out["more"], 1)

    def test_an_explained_recall_shows_them_as_added_by_the_stage(self):
        stage_list = self.pipeline("fill_text")
        ctx = RecallContext(QUERY, 5, pool=self.pool, context={"today": TODAY}, trace=True)
        out = recall({"s": self.store()}, stage_list, ctx)
        rows = {row["id"]: row for row in out["candidates"]}
        self.assertEqual(rows["film"]["added_by"], "date_range")
        self.assertEqual(rows["park"]["added_by"], "date_range")
        self.assertEqual(rows["film"]["outcome"], "delivered")
        self.assertEqual(out["stages"], ["min_score", "relative_score", "date_range", "fill_text"])

    def test_a_memory_the_finds_brought_is_not_marked_as_added(self):
        store = week_store(found=[Hit(ref="m25", score=0.9, text="text of m25", date="2026-11-25")])
        stage_list = [registry.create("recall_stage", "date_range"), registry.create("recall_stage", "fill_text")]
        ctx = RecallContext(QUERY, 5, pool=self.pool, context={"today": TODAY}, trace=True)
        out = recall({"s": store}, stage_list, ctx)
        rows = {row["id"]: row for row in out["candidates"]}
        self.assertIsNone(rows["m25"]["added_by"])
        self.assertEqual(rows["m25"]["outcome"], "delivered")
        self.assertNotIn("m29", rows)  # a candidate of the range was there: nothing was listed

    def test_the_memories_of_the_period_beat_the_better_match_of_another_period(self):
        store = InMemoryBackend()
        store.put("墩墩那次在公园里追着鸽子跑，那次玩得最开心", ref="summer", date="2026-07-20")  # the better match
        store.put("墩墩那次在公园里", ref="winter", date="2025-12-20")
        plain = registry.create("recall_stage", {"type": "date_range", "add": 0})

        def top(query, stage_list):
            ctx = RecallContext(query, 1, pool=self.pool, context={"today": TODAY}, notes=[])
            return [r["id"] for r in recall({"s": store}, stage_list, ctx)["results"]]

        self.assertEqual(top("墩墩那次在公园里追着鸽子跑", []), ["summer"])
        self.assertEqual(top("去年冬天墩墩那次在公园里追着鸽子跑", [plain]), ["winter"])
        self.assertEqual(top("墩墩那次在公园里追着鸽子跑", [plain]), ["summer"])  # no phrase: as without the stage

    def test_a_memory_added_by_date_that_the_client_may_not_see_is_dropped_by_record_audience(self):
        store = InMemoryBackend()
        store.put("a public memory of last week", ref="pub", date="2026-11-24", fields={"audience": "public"})
        store.put("a private memory of last week", ref="priv", date="2026-11-25", fields={"audience": "owner"})
        store.put("a memory with no audience", ref="none", date="2026-11-26")
        store.stamp_audience("owner")
        self.assertTrue(store.checks_audience)
        for audience, expected in (("public", ["pub"]), ("owner", ["none", "priv", "pub"])):
            with self.subTest(audience=audience):
                stage_list = self.pipeline("record_audience", "fill_text", "redact")
                ctx = RecallContext(QUERY, 8, pool=self.pool, context={"today": TODAY}, audience=audience,
                                    public=audience != "owner", notes=[])
                out = recall({"s": store}, stage_list, ctx)
                self.assertEqual(sorted(r["id"] for r in out["results"]), expected)


# ------------------------------------------------------------------ through a gateway built from a file

TOML = """
[stores.private]
type = "inmemory"
audience = "public"

[clients.owner]
recall = ["private"]
write = "private"
rate_limit = 100000

[clients.guest]
recall = ["private"]
audience = "public"
rate_limit = 100000

[recall]
stages = ["min_score", "relative_score", {type = "date_range", utc_offset_hours = 8}, "record_audience",
          "fill_text", "drop_oversize", "redact", "dedupe", "budget"]
"""


class GatewayTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.path = os.path.join(self._tmp.name, "gateway.toml")
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write(TOML)
        self.client = LocalClient.from_config(self.path, client="owner", env={}, log=lambda line: None)
        self.addCleanup(self.client.close)
        self.store = self.client.gateway.stores["private"]
        self.store.put("一起去公园散步", ref="park", date="2026-11-25", fields={"audience": "public"})
        self.store.put("一起看电影到深夜", ref="film", date="2026-11-27", fields={"audience": "owner"})
        self.store.put("夏天去海边游泳", ref="sea", date="2026-07-15", fields={"audience": "public"})

    def ids(self, query, **kw):
        detail = self.client.recall_detail(query, **kw)
        self.assertIsNotNone(detail)
        return [r["id"] for r in detail["results"]]

    def test_the_stage_is_built_from_the_file_with_its_option(self):
        stage = next(s for s in self.client.gateway.stages if s.name == "date_range")
        self.assertEqual(stage.utc_offset_hours, 8)
        self.assertEqual(stages.misplaced(self.client.gateway.stages), [])

    def test_the_context_today_reaches_the_stage(self):
        self.assertEqual(self.ids("上周我都忙了些啥", context={"today": TODAY}), ["film", "park"])
        # another today, another last week: nothing of it was stored
        self.assertEqual(self.ids("上周我都忙了些啥", context={"today": "2020-01-08"}), [])
        # the day itself moves the range: "昨天" of the 28th is the 27th
        self.assertEqual(self.ids("昨天晚上", context={"today": "2026-11-28"}), ["film"])

    def test_a_today_that_is_not_a_day_is_not_taken_and_the_request_is_answered(self):
        detail = self.client.recall_detail("上周我都忙了些啥", context={"today": "someday", "channel": "x"})
        self.assertIsNotNone(detail)
        # not taken as today: the answer is the one a request with no `today` gets (the clock decides both)
        self.assertEqual([r["id"] for r in detail["results"]], self.ids("上周我都忙了些啥"))

    def test_a_request_with_no_phrase_is_answered_as_without_the_stage(self):
        self.assertEqual(self.ids("海边", context={"today": TODAY}), ["sea"])

    def test_the_audience_of_the_client_still_decides(self):
        guest = LocalClient.from_config(self.path, client="guest", env={}, log=lambda line: None)
        self.addCleanup(guest.close)
        for ref, text, day, level in (("park", "一起去公园散步", "2026-11-25", "public"),
                                      ("film", "一起看电影到深夜", "2026-11-27", "owner")):
            guest.gateway.stores["private"].put(text, ref=ref, date=day, fields={"audience": level})
        detail = guest.recall_detail("上周我都忙了些啥", context={"today": TODAY})
        self.assertEqual([r["id"] for r in detail["results"]], ["park"])
        self.assertNotIn("电影", json.dumps(detail, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
