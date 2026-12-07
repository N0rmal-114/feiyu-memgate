"""The superseded recall stage: a memory marked `superseded_by` another stands behind the newer one (mode "after", the
default: nothing is hidden) or is left out (mode "drop"), and the mark only counts while the newer memory still exists
in the same store and is visible to the lookup."""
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
from feiyu_memgate.core.recall import DROP, KEEP, RecallContext, recall
from feiyu_memgate.errors import ConfigError
from feiyu_memgate.model import Candidate, Hit

MARK = "superseded_by"


class Scripted(InMemoryBackend):
    """An in-memory store whose find() returns what the test scripts and whose record() can fail or hang."""

    def __init__(self, found=(), fail=False, delay=0.0):
        super().__init__()
        self.found = list(found)
        self.fail, self.delay = fail, delay
        self.reads = []

    def find(self, query, limit, timeout=None, ctl=None):
        return list(self.found)

    def record(self, ref):
        self.reads.append(ref)
        if self.delay:
            time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("boom")
        return super().record(ref)


class NoRecord(MemoryBackend):
    """A store that cannot read one memory by its ref."""

    writable = False

    def find(self, query, limit, timeout=None, ctl=None):
        return []


def cand(ref, score, store, fields=None, source="s", date=None):
    return Candidate(score=score, source=source, store=store, ref=ref, text="text of " + ref, date=date,
                     fields=dict(fields or {}))


def old_new_store(**options):
    """A store holding an old memory "old" (marked as replaced by "new") and the newer one."""
    store = Scripted(**options)
    store.put("text of new", ref="new", date="2026-06-01", fields={"audience": "owner"})
    store.put("text of old", ref="old", date="2026-01-01", fields={"audience": "owner", MARK: "new"})
    return store


class Case(unittest.TestCase):
    def setUp(self):
        self.pool = Pool()
        self.addCleanup(self.pool.close)

    def ctx(self, stores=None, limit=5, seconds=3.0, **kw):
        self.notes, self.lines = [], []
        ctx = RecallContext("a question", limit, pool=self.pool, notes=self.notes, log=self.lines.append,
                            deadline=time.monotonic() + seconds, **kw)
        ctx.stores = dict(stores or {})
        return ctx

    def prepare(self, stage, cands, **kw):
        ctx = self.ctx(**kw)
        return stage.prepare(cands, ctx), ctx

    @staticmethod
    def ids(items):
        return [c.ref for c in items]


# ------------------------------------------------------------------ options and placement

class OptionsTest(unittest.TestCase):
    def test_the_default_mode_is_after(self):
        self.assertEqual(stages.Superseded().mode, "after")

    def test_the_modes(self):
        for mode in ("after", "drop"):
            self.assertEqual(stages.Superseded(mode=mode).mode, mode)
        for mode in ("hide", "", None, 1, True, "After"):
            with self.assertRaises(ConfigError, msg=mode):
                stages.Superseded(mode=mode)

    def test_it_is_registered_cheap_and_stands_after_linked_in_the_default_stages(self):
        stage = registry.create("recall_stage", {"type": "superseded", "mode": "drop"})
        self.assertIsInstance(stage, stages.Superseded)
        self.assertEqual((stage.name, stage.mode, stage.cheap), ("superseded", "drop", True))
        self.assertEqual(stages.DEFAULT_STAGES, ("min_score", "relative_score", "newer_first", "linked", "superseded",
                                                 "record_audience", "fill_text", "drop_oversize", "redact", "dedupe",
                                                 "budget"))

    def test_a_bad_mode_in_a_configuration_is_refused(self):
        cfg = {"stores": {"private": {"type": "inmemory"}},
               "clients": {"owner": {"recall": ["private"], "write": "private"}},
               "recall": {"stages": [{"type": "superseded", "mode": "hide"}, "min_score"]}}
        with self.assertRaises(ConfigError):
            build_gateway(cfg, env={}, log=lambda line: None)

    def test_it_is_in_no_misplaced_pair_after_linked(self):
        names = ("min_score", "relative_score", "newer_first", "linked")
        self.assertEqual(stages.misplaced([registry.create("recall_stage", n) for n in names + ("superseded",)]), [])


# ------------------------------------------------------------------ nothing marked, nothing done

class NothingMarkedTest(Case):
    def test_the_list_object_comes_back_with_no_note_no_store_call_no_copy(self):
        store = old_new_store()
        for stage in (stages.Superseded(), stages.Superseded(mode="drop")):
            cands = [cand("new", 0.8, store), cand("x", 0.5, store, {"kind": "event"})]
            before = [(c, c.score, dict(c.meta), dict(c.fields)) for c in cands]
            out, ctx = self.prepare(stage, cands, stores={"s": store})
            self.assertIs(out, cands)
            self.assertEqual([(c, c.score, dict(c.meta), dict(c.fields)) for c in out], before)
            self.assertEqual((self.notes, self.lines, store.reads), ([], [], []))

    def test_an_empty_or_unusable_mark_is_no_mark(self):
        store = old_new_store()
        for value in ("", None, 5, ["new"], {"new": 1}):
            cands = [cand("old", 0.8, store, {MARK: value})]
            out, _ = self.prepare(stages.Superseded(), cands, stores={"s": store})
            self.assertIs(out, cands, msg=value)
        self.assertEqual(store.reads, [])

    def test_admit_keeps_an_unmarked_candidate_without_a_lookup(self):
        store = old_new_store()
        stage = stages.Superseded()
        ctx = self.ctx(stores={"s": store})
        stage.prepare([cand("new", 0.8, store)], ctx)
        self.assertEqual(stage.admit(cand("z", 0.7, store), ctx), KEEP)
        self.assertEqual(store.reads, [])


# ------------------------------------------------------------------ mode "after"

class AfterTest(Case):
    def test_the_newer_memory_is_added_with_the_score_of_the_older_and_stands_before_it(self):
        store = old_new_store()
        cands = [cand("a", 0.9, store), cand("old", 0.6, store, {"audience": "owner", MARK: "new"},
                                                 date="2026-01-01"), cand("b", 0.4, store)]
        out, ctx = self.prepare(stages.Superseded(), cands, stores={"s": store})
        self.assertEqual(self.ids(out), ["a", "new", "old", "b"])
        added = out[1]
        self.assertEqual((added.score, added.source, added.text, added.date), (0.6, "s", "text of new", "2026-06-01"))
        self.assertIs(added.store, store)
        self.assertEqual(added.fields, {"audience": "owner"})
        self.assertEqual(added.meta["replaces"], True)
        self.assertIsNone(added.excerpt)
        self.assertEqual(self.notes, ["superseded"])
        self.assertEqual(self.lines, [])

    def test_when_the_newer_one_is_a_candidate_both_take_the_higher_score_and_it_moves_before_the_older(self):
        store = old_new_store()
        old = cand("old", 0.8, store, {MARK: "new"})
        new = cand("new", 0.5, store)
        other = cand("x", 0.6, store)
        out, _ = self.prepare(stages.Superseded(), [old, other, new], stores={"s": store})
        self.assertEqual(self.ids(out), ["new", "old", "x"])
        self.assertEqual((old.score, new.score, other.score), (0.8, 0.8, 0.6))
        self.assertIs(out[0], new)  # the object that was a candidate, not a copy
        self.assertEqual(new.meta.get("similarity"), 0.5)  # the score it came with is kept, as newer_first does
        self.assertNotIn("replaces", new.meta)

    def test_a_newer_one_with_the_higher_score_raises_the_older(self):
        store = old_new_store()
        old, new = cand("old", 0.4, store, {MARK: "new"}), cand("new", 0.9, store)
        out, _ = self.prepare(stages.Superseded(), [new, old], stores={"s": store})
        self.assertEqual(self.ids(out), ["new", "old"])
        self.assertEqual((old.score, new.score), (0.9, 0.9))
        self.assertEqual(old.meta.get("similarity"), 0.4)

    def test_the_sorted_answer_has_the_newer_one_directly_before_the_older(self):
        store = old_new_store()
        cands = [cand("x", 0.7, store), cand("old", 0.7, store, {MARK: "new"}), cand("y", 0.7, store)]
        out, _ = self.prepare(stages.Superseded(), cands, stores={"s": store})
        out.sort(key=lambda c: -c.score)  # what the engine does
        self.assertEqual(self.ids(out), ["x", "new", "old", "y"])

    def test_a_replacement_that_does_not_exist_leaves_the_memory_ordinary(self):
        store = Scripted()
        store.put("text of old", ref="old", fields={"audience": "owner", MARK: "gone"})
        cands = [cand("old", 0.8, store, {MARK: "gone"})]
        out, _ = self.prepare(stages.Superseded(), cands, stores={"s": store})
        self.assertIs(out[0], cands[0])
        self.assertEqual((self.ids(out), self.notes, self.lines), (["old"], [], []))
        self.assertEqual(out[0].score, 0.8)

    def test_a_mark_naming_the_memory_itself_is_no_mark(self):
        store = old_new_store()
        cands = [cand("old", 0.8, store, {MARK: "old"})]
        out, _ = self.prepare(stages.Superseded(), cands, stores={"s": store})
        self.assertEqual((self.ids(out), self.notes), (["old"], []))

    def test_the_replacement_must_be_in_the_same_store(self):
        here, there = Scripted(), Scripted()
        there.put("text of new", ref="new", fields={"audience": "owner"})
        here.put("text of old", ref="old", fields={"audience": "owner", MARK: "new"})
        cands = [cand("old", 0.8, here, {MARK: "new"}, source="here")]
        out, _ = self.prepare(stages.Superseded(), cands, stores={"here": here, "there": there})
        self.assertEqual((self.ids(out), self.notes), (["old"], []))
        self.assertEqual(there.reads, [])

    def test_two_stores_each_resolve_their_own_marks(self):
        one, two = old_new_store(), old_new_store()
        cands = [cand("old", 0.8, one, {MARK: "new"}, source="one"), cand("old", 0.6, two, {MARK: "new"}, source="two")]
        out, _ = self.prepare(stages.Superseded(), cands, stores={"one": one, "two": two})
        self.assertEqual([(c.source, c.ref) for c in out],
                         [("one", "new"), ("one", "old"), ("two", "new"), ("two", "old")])
        self.assertEqual([c.score for c in out], [0.8, 0.8, 0.6, 0.6])

    def test_the_replacements_of_one_store_are_read_in_one_call(self):
        store = Scripted()
        for n in ("n1", "n2", "n3"):
            store.put("text of " + n, ref=n, fields={"audience": "owner"})
        for o, n in (("o1", "n1"), ("o2", "n2"), ("o3", "n3")):
            store.put("text of " + o, ref=o, fields={"audience": "owner", MARK: n})
        cands = [cand(o, 0.5, store, {MARK: n}) for o, n in (("o1", "n1"), ("o2", "n2"), ("o3", "n3"))]
        ctx = self.ctx(stores={"s": store})
        with mock.patch.object(ctx, "run", wraps=ctx.run) as run:
            out = stages.Superseded().prepare(cands, ctx)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(sorted(store.reads), ["n1", "n2", "n3"])
        self.assertEqual(self.ids(out), ["n1", "o1", "n2", "o2", "n3", "o3"])

    def test_one_newer_memory_for_two_older_ones_stands_before_the_first(self):
        store = Scripted()
        store.put("text of new", ref="new", fields={"audience": "owner"})
        cands = [cand("o1", 0.6, store, {MARK: "new"}), cand("o2", 0.5, store, {MARK: "new"})]
        out, _ = self.prepare(stages.Superseded(), cands, stores={"s": store})
        self.assertEqual(self.ids(out), ["new", "o1", "o2"])
        self.assertEqual([c.score for c in out], [0.6, 0.6, 0.6])

    # ---- visibility

    def stamped(self, level="owner"):
        store = Scripted()
        store.put("text of new", ref="new", fields={"audience": level})
        store.put("text of old", ref="old", fields={"audience": "public", MARK: "new"})
        store.stamp_audience("owner")
        self.assertTrue(store.checks_audience)
        return store

    def test_a_replacement_the_lookup_may_not_see_does_not_count(self):
        store = self.stamped("owner")
        cands = [cand("old", 0.8, store, {"audience": "public", MARK: "new"})]
        for audience in ("group", "public"):
            out, _ = self.prepare(stages.Superseded(), cands, stores={"s": store}, audience=audience)
            self.assertIs(out, cands, msg=audience)
            self.assertEqual(self.notes, [])

    def test_a_replacement_the_lookup_may_see_counts(self):
        store = self.stamped("public")
        cands = [cand("old", 0.8, store, {"audience": "public", MARK: "new"})]
        for audience in ("owner", "group", "public"):
            out, _ = self.prepare(stages.Superseded(), cands, stores={"s": store}, audience=audience)
            self.assertEqual(self.ids(out), ["new", "old"], msg=audience)

    def test_a_replacement_without_an_audience_counts_as_owner_only(self):
        store = Scripted()
        store.put("text of new", ref="new")  # no audience
        store.put("text of old", ref="old", fields={MARK: "new"})
        store.stamp_audience("owner")  # gives "old" an audience, and "new" too: reset new's by hand
        store.set_fields("new", {"audience": None})
        self.assertNotIn("audience", store.record("new")["fields"])
        cands = [cand("old", 0.8, store, {"audience": "public", MARK: "new"})]
        out, _ = self.prepare(stages.Superseded(), cands, stores={"s": store}, audience="public")
        self.assertIs(out, cands)

    def test_a_store_that_checks_no_audience_shows_its_replacement_to_everyone(self):
        store = old_new_store()  # never stamped: checks_audience is False, like record_audience's rule
        self.assertFalse(store.checks_audience)
        cands = [cand("old", 0.8, store, {MARK: "new"})]
        out, _ = self.prepare(stages.Superseded(), cands, stores={"s": store}, audience="public")
        self.assertEqual(self.ids(out), ["new", "old"])

    # ---- failures

    def test_a_failing_store_leaves_the_memory_ordinary_and_logs_a_fault_without_content(self):
        store = old_new_store(fail=True)
        cands = [cand("old", 0.8, store, {MARK: "new"})]
        out, _ = self.prepare(stages.Superseded(), cands, stores={"s": store}, client="owner")
        self.assertIs(out[0], cands[0])
        self.assertEqual(self.ids(out), ["old"])
        self.assertEqual(self.notes, ["superseded-failed"])
        self.assertEqual(len(self.lines), 1)
        line = self.lines[0]
        self.assertTrue(line.startswith("piece-error client=owner superseded-failed"), line)
        for secret in ("new", "old", "text of", "boom"):
            self.assertNotIn(secret, line.replace("superseded", "").replace("owner", ""))

    def test_a_store_that_runs_out_of_time_is_a_fault_too(self):
        store = old_new_store(delay=1.5)
        cands = [cand("old", 0.8, store, {MARK: "new"})]
        started = time.monotonic()
        out, _ = self.prepare(stages.Superseded(), cands, stores={"s": store}, seconds=0.6)
        self.assertLess(time.monotonic() - started, 1.2)
        self.assertEqual((self.ids(out), self.notes), (["old"], ["superseded-failed"]))

    def test_a_store_without_the_capability_is_left_alone_without_a_word(self):
        store = NoRecord()
        cands = [cand("old", 0.8, store, {MARK: "new"})]
        out, _ = self.prepare(stages.Superseded(), cands, stores={"s": store})
        self.assertEqual((self.ids(out), self.notes, self.lines), (["old"], [], []))

    def test_a_failing_store_does_not_stop_the_others(self):
        bad, good = old_new_store(fail=True), old_new_store()
        cands = [cand("old", 0.8, bad, {MARK: "new"}, source="bad"), cand("old", 0.7, good, {MARK: "new"}, source="good")]
        out, _ = self.prepare(stages.Superseded(), cands, stores={"bad": bad, "good": good})
        self.assertEqual([(c.source, c.ref) for c in out], [("bad", "old"), ("good", "new"), ("good", "old")])
        self.assertEqual(self.notes.count("superseded-failed"), 1)
        self.assertIn("superseded", self.notes)

    def test_a_row_that_is_not_a_record_is_not_believed(self):
        class Odd(Scripted):
            def record(self, ref):
                return "not a record"

        store = Odd()
        cands = [cand("old", 0.8, store, {MARK: "new"})]
        out, _ = self.prepare(stages.Superseded(), cands, stores={"s": store})
        self.assertEqual(self.ids(out), ["old"])

    # ---- chains

    def chain(self, length, break_at=None):
        store = Scripted()
        for i in range(length + 1):
            fields = {"audience": "owner"}
            if i < length:
                fields[MARK] = "m%d" % (i + 1)
            if i != break_at:
                store.put("text of m%d" % i, ref="m%d" % i, fields=fields)
        return store

    def test_a_chain_is_followed_to_the_newest_and_stands_newest_first(self):
        store = self.chain(3)
        cands = [cand("x", 0.9, store), cand("m0", 0.5, store, {MARK: "m1"}), cand("y", 0.2, store)]
        out, _ = self.prepare(stages.Superseded(), cands, stores={"s": store})
        self.assertEqual(self.ids(out), ["x", "m3", "m2", "m1", "m0", "y"])
        self.assertEqual([c.score for c in out][1:5], [0.5] * 4)

    def test_a_chain_is_followed_at_most_four_steps(self):
        store = self.chain(6)
        out, _ = self.prepare(stages.Superseded(), [cand("m0", 0.5, store, {MARK: "m1"})], stores={"s": store})
        self.assertEqual(self.ids(out), ["m4", "m3", "m2", "m1", "m0"])

    def test_a_chain_stops_where_a_replacement_is_gone(self):
        store = self.chain(3, break_at=2)
        out, _ = self.prepare(stages.Superseded(), [cand("m0", 0.5, store, {MARK: "m1"})], stores={"s": store})
        self.assertEqual(self.ids(out), ["m1", "m0"])

    def test_a_chain_with_a_candidate_in_the_middle_keeps_one_consistent_order(self):
        store = self.chain(2)
        m0, m1 = cand("m0", 0.4, store, {MARK: "m1"}), cand("m1", 0.7, store, {MARK: "m2"})
        out, _ = self.prepare(stages.Superseded(), [m0, cand("x", 0.6, store), m1], stores={"s": store})
        self.assertEqual(self.ids(out), ["m2", "m1", "m0", "x"])
        self.assertEqual([c.score for c in out], [0.7, 0.7, 0.7, 0.6])

    def test_a_cycle_ends_and_loses_nothing(self):
        store = Scripted()
        store.put("text of a", ref="a", fields={"audience": "owner", MARK: "b"})
        store.put("text of b", ref="b", fields={"audience": "owner", MARK: "a"})
        a, b = cand("a", 0.6, store, {MARK: "b"}), cand("b", 0.5, store, {MARK: "a"})
        out, _ = self.prepare(stages.Superseded(), [a, b], stores={"s": store})
        self.assertEqual(sorted(self.ids(out)), ["a", "b"])
        self.assertEqual(len(out), 2)

    # ---- admit

    def test_admit_keeps_what_prepare_saw_even_when_marked(self):
        store = old_new_store()
        stage = stages.Superseded()
        ctx = self.ctx(stores={"s": store})
        out = stage.prepare([cand("old", 0.8, store, {MARK: "new"})], ctx)
        for c in out:
            self.assertEqual(stage.admit(c, ctx), KEEP)

    def test_admit_drops_a_marked_memory_a_later_stage_added(self):
        store = old_new_store()
        stage = stages.Superseded()
        ctx = self.ctx(stores={"s": store})
        stage.prepare([cand("new", 0.8, store)], ctx)
        later = cand("old", 0.5, store, {MARK: "new"})  # `linked` or `date_range` brought it
        self.assertEqual(stage.admit(later, ctx), DROP)
        self.assertEqual(self.notes, ["superseded"])

    def test_admit_keeps_a_later_one_whose_replacement_is_gone(self):
        store = Scripted()
        store.put("text of old", ref="old", fields={MARK: "gone"})
        stage = stages.Superseded()
        ctx = self.ctx(stores={"s": store})
        stage.prepare([cand("new", 0.8, store)], ctx)
        self.assertEqual(stage.admit(cand("old", 0.5, store, {MARK: "gone"}), ctx), KEEP)

    def test_admit_asks_the_store_once_for_the_same_replacement(self):
        store = old_new_store()
        stage = stages.Superseded()
        ctx = self.ctx(stores={"s": store})
        stage.prepare([cand("x", 0.8, store)], ctx)
        for ref in ("o1", "o2", "o3"):
            self.assertEqual(stage.admit(cand(ref, 0.5, store, {MARK: "new"}), ctx), DROP)
        self.assertEqual(store.reads, ["new"])

    def test_admit_does_not_drop_when_the_lookup_fails(self):
        store = old_new_store(fail=True)
        stage = stages.Superseded()
        ctx = self.ctx(stores={"s": store})
        stage.prepare([cand("x", 0.8, store)], ctx)
        self.assertEqual(stage.admit(cand("old", 0.5, store, {MARK: "new"}), ctx), KEEP)
        self.assertEqual(self.notes, ["superseded-failed"])

    def test_admit_without_a_prepare_still_decides(self):
        store = old_new_store()
        ctx = self.ctx(stores={"s": store})
        self.assertEqual(stages.Superseded().admit(cand("old", 0.5, store, {MARK: "new"}), ctx), DROP)


# ------------------------------------------------------------------ mode "drop"

class DropTest(Case):
    def test_prepare_removes_the_marked_memory_and_adds_nothing(self):
        store = old_new_store()
        a, old, b = cand("a", 0.9, store), cand("old", 0.8, store, {MARK: "new"}), cand("b", 0.4, store)
        out, _ = self.prepare(stages.Superseded(mode="drop"), [a, old, b], stores={"s": store})
        self.assertEqual(self.ids(out), ["a", "b"])
        self.assertEqual((out[0], out[1]), (a, b))
        self.assertEqual((a.score, b.score), (0.9, 0.4))
        self.assertEqual(self.notes, ["superseded"])

    def test_the_newer_memory_stays_as_it_is_when_it_is_a_candidate(self):
        store = old_new_store()
        new = cand("new", 0.5, store)
        out, _ = self.prepare(stages.Superseded(mode="drop"),
                              [cand("old", 0.8, store, {MARK: "new"}), new], stores={"s": store})
        self.assertEqual((self.ids(out), out[0].score), (["new"], 0.5))

    def test_a_mark_whose_replacement_is_gone_does_not_drop(self):
        store = Scripted()
        cands = [cand("old", 0.8, store, {MARK: "gone"})]
        out, _ = self.prepare(stages.Superseded(mode="drop"), cands, stores={"s": store})
        self.assertEqual((self.ids(out), self.notes), (["old"], []))

    def test_a_failing_store_does_not_drop(self):
        store = old_new_store(fail=True)
        out, _ = self.prepare(stages.Superseded(mode="drop"), [cand("old", 0.8, store, {MARK: "new"})],
                              stores={"s": store})
        self.assertEqual((self.ids(out), self.notes), (["old"], ["superseded-failed"]))

    def test_a_chain_drops_every_memory_whose_replacement_exists(self):
        store = AfterTest.chain(self, 2)
        cands = [cand("m0", 0.5, store, {MARK: "m1"}), cand("m1", 0.6, store, {MARK: "m2"}), cand("m2", 0.4, store)]
        out, _ = self.prepare(stages.Superseded(mode="drop"), cands, stores={"s": store})
        self.assertEqual(self.ids(out), ["m2"])

    def test_admit_drops_a_marked_one_a_later_stage_added(self):
        store = old_new_store()
        stage = stages.Superseded(mode="drop")
        ctx = self.ctx(stores={"s": store})
        stage.prepare([cand("new", 0.8, store)], ctx)
        self.assertEqual(stage.admit(cand("old", 0.5, store, {MARK: "new"}), ctx), DROP)
        self.assertEqual(stage.admit(cand("fine", 0.5, store), ctx), KEEP)


# ------------------------------------------------------------------ inside the engine

class EngineTest(Case):
    def run_recall(self, store, stage_list, query="town", limit=8, **kw):
        ctx = RecallContext(query, limit, pool=self.pool, notes=[], deadline=time.monotonic() + 3.0, **kw)
        return recall({"s": store}, stage_list, ctx), ctx

    @staticmethod
    def pair_store(old_date="2026-01-01", new_date="2026-06-01"):
        store = InMemoryBackend()
        store.put("the owner lives in the south of town", ref="old", date=old_date, fields={"audience": "owner"})
        store.put("the owner moved to the north of town", ref="new", date=new_date, fields={"audience": "owner"})
        store.set_fields("old", {MARK: "new"})
        return store

    def defaults(self, **options):
        return [registry.create("recall_stage", {"type": n, **options.get(n, {})}) for n in stages.DEFAULT_STAGES]

    def test_the_newer_one_comes_first_and_the_older_one_is_still_there(self):
        store = self.pair_store()
        answer, _ = self.run_recall(store, self.defaults(), "south of town")
        self.assertEqual([r["id"] for r in answer["results"]], ["new", "old"])

    def test_without_the_mark_the_older_one_alone_matches(self):
        store = self.pair_store()
        store.set_fields("old", {MARK: None})
        answer, _ = self.run_recall(store, self.defaults(), "south of town")
        self.assertEqual([r["id"] for r in answer["results"]][0], "old")

    def test_forgetting_the_newer_memory_brings_the_older_one_back_by_itself(self):
        store = self.pair_store()
        store.delete("new")
        answer, _ = self.run_recall(store, self.defaults(), "town")
        self.assertEqual([r["id"] for r in answer["results"]], ["old"])
        self.assertEqual(answer["results"][0]["score"], store.find("town", 5)[0].score)

    def test_in_drop_mode_the_older_one_is_not_delivered(self):
        store = self.pair_store()
        answer, _ = self.run_recall(store, self.defaults(superseded={"mode": "drop"}), "town")
        self.assertEqual([r["id"] for r in answer["results"]], ["new"])

    def test_dedupe_keeps_the_newer_of_two_near_identical_texts(self):
        store = InMemoryBackend()
        store.put("the owner lives in the south of town", ref="old", date="2026-01-01", fields={"audience": "owner"})
        store.put("the owner lives in the south of town now", ref="new", date="2026-06-01",
                  fields={"audience": "owner"})
        store.set_fields("old", {MARK: "new"})
        answer, _ = self.run_recall(store, self.defaults(), "south of town")
        self.assertEqual([r["id"] for r in answer["results"]], ["new"])

    def test_newer_first_does_not_turn_the_pair_around_when_the_newer_one_has_the_later_date(self):
        store = self.pair_store("2026-01-01", "2026-06-01")
        answer, _ = self.run_recall(store, self.defaults(newer_first={"band": 0.3}), "south of town")
        self.assertEqual([r["id"] for r in answer["results"]], ["new", "old"])

    def test_the_mark_wins_over_newer_first_when_the_newer_one_carries_the_earlier_date(self):
        # A memory written later but dated earlier (a message with an old `time`): `newer_first` stands before this
        # stage and puts by date, then this stage puts the replacement directly before the older one: the mark is
        # what the owner or the writer said, the date only a guess.
        store = self.pair_store("2026-06-01", "2026-01-01")
        answer, _ = self.run_recall(store, self.defaults(newer_first={"band": 0.3}), "south of town")
        self.assertEqual([r["id"] for r in answer["results"]], ["new", "old"])

    def test_an_explained_recall_says_which_stage_added_the_newer_memory(self):
        store = self.pair_store()
        store.put("a plain unrelated town memory", ref="x", fields={"audience": "owner"})
        answer, _ = self.run_recall(store, self.defaults(), "south of town", trace=True)
        rows = {row["id"]: row for row in answer["candidates"]}
        self.assertIn("new", rows)
        self.assertEqual(answer["stages"][answer["stages"].index("linked") + 1], "superseded")

    def test_a_stage_that_raises_inside_never_fails_the_recall(self):
        store = self.pair_store()
        with mock.patch.object(stages.Superseded, "_prepared", side_effect=RuntimeError("boom")):
            answer, ctx = self.run_recall(store, self.defaults(), "south of town")
        self.assertEqual([r["id"] for r in answer["results"]][0], "old")
        self.assertIn("superseded-failed", ctx.notes)


# ------------------------------------------------------------------ the position: after `linked`

class LinkedBack(InMemoryBackend):
    """A store whose find() and neighbours() the test scripts: the query matches T strongly and O and N weakly, and O
    is a close neighbour of T. The marks and the texts are the store's own (record() and the fields of the hits)."""

    def __init__(self):
        super().__init__()
        self.put("the third memory the query matches", ref="t", fields={"audience": "owner"})
        self.put("text of new", ref="new", date="2026-06-01", fields={"audience": "owner"})
        self.put("text of old", ref="old", date="2026-01-01", fields={"audience": "owner", MARK: "new"})

    def find(self, query, limit, timeout=None, ctl=None):
        return [Hit(ref="t", score=0.9, text="the third memory the query matches", fields={"audience": "owner"}),
                Hit(ref="old", score=0.3, text="text of old", date="2026-01-01",
                    fields={"audience": "owner", MARK: "new"}),
                Hit(ref="new", score=0.3, text="text of new", date="2026-06-01", fields={"audience": "owner"})]

    def neighbours(self, ref, limit, timeout=None, ctl=None):
        if ref != "t":
            return []
        return [Hit(ref="old", score=0.8, text="text of old", date="2026-01-01",
                    fields={"audience": "owner", MARK: "new"})]


def built(*names):
    return [registry.create("recall_stage", n) for n in names]


class PositionTest(Case):
    def deliver(self, mode, trace=False):
        stage_list = [registry.create("recall_stage", {"type": name, **({"mode": mode} if name == "superseded" else {})})
                      for name in stages.DEFAULT_STAGES]
        ctx = RecallContext("the query", 8, pool=self.pool, notes=[], deadline=time.monotonic() + 3.0, trace=trace)
        return recall({"s": LinkedBack()}, stage_list, ctx)

    def ids(self, answer):
        return [r["id"] for r in answer["results"]]

    def test_a_marked_memory_that_linked_brings_back_comes_with_its_replacement(self):
        # O and N both fall under the score lines; `linked` brings O back as a neighbour of T. The stage stands after
        # `linked`, so it pairs them and the newer one is delivered directly before the older one.
        self.assertEqual(self.ids(self.deliver("after")), ["t", "new", "old"])

    def test_in_drop_mode_the_marked_memory_that_linked_brings_back_is_not_delivered(self):
        self.assertEqual(self.ids(self.deliver("drop")), ["t"])

    def test_the_default_stage_order(self):
        names = stages.DEFAULT_STAGES
        self.assertLess(names.index("linked"), names.index("superseded"))
        self.assertLess(names.index("superseded"), names.index("record_audience"))

    def test_the_stage_declares_what_it_must_follow(self):
        self.assertEqual(stages.Superseded.after, ("linked", "date_range", "mood"))

    def test_before_linked_or_date_range_it_is_reported_as_misplaced(self):
        self.assertEqual(stages.misplaced(built("min_score", "linked", "superseded", "record_audience")), [])
        self.assertEqual(stages.misplaced(built("min_score", "linked", "date_range", "superseded")), [])
        self.assertEqual(stages.misplaced(built("superseded", "min_score", "relative_score", "newer_first", "linked")),
                         ["superseded"])
        self.assertEqual(stages.misplaced(built("superseded", "date_range")), ["superseded"])
        self.assertEqual(stages.misplaced(built("min_score", "date_range", "superseded", "linked")), ["superseded"])
        self.assertEqual(stages.misplaced(built("min_score", "linked", "date_range", "mood", "superseded")), [])
        self.assertEqual(stages.misplaced(built("superseded", "mood")), ["superseded"])

    def test_a_list_without_linked_and_date_range_may_put_it_anywhere(self):
        self.assertEqual(stages.misplaced(built("superseded", "min_score", "relative_score")), [])
        self.assertEqual(stages.misplaced(built("min_score", "relative_score", "superseded")), [])

    def test_the_stages_array_of_an_explained_recall_has_it_after_linked(self):
        names = self.deliver("after", trace=True)["stages"]
        self.assertEqual(names[names.index("linked") + 1], "superseded")


# ------------------------------------------------------------------ through a gateway

TOML = """
[stores.private]
type = "inmemory"
audience = "public"

[clients.owner]
recall = ["private"]
write = "private"
rate_limit = 100000
fields = ["superseded_by"]

[clients.guest]
recall = ["private"]
audience = "public"
rate_limit = 100000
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
        self.store.put("the owner lives in the south of town", ref="old", date="2026-01-01",
                       fields={"audience": "owner"})
        self.store.put("the owner moved to the north of town", ref="new", date="2026-06-01",
                       fields={"audience": "owner"})
        self.store.set_fields("old", {MARK: "new"})

    def test_the_default_stage_is_built_after_linked_and_the_answer_puts_the_newer_one_first(self):
        names = [s.name for s in self.client.gateway.stages]
        self.assertEqual(names[names.index("linked") + 1], "superseded")
        detail = self.client.recall_detail("south of town")
        self.assertEqual([r["id"] for r in detail["results"]], ["new", "old"])

    def test_a_client_that_lists_the_field_sees_it_in_the_answer(self):
        detail = self.client.recall_detail("south of town")
        by_id = {r["id"]: r for r in detail["results"]}
        self.assertEqual(by_id["old"]["fields"], {"superseded_by": "new"})
        self.assertNotIn("fields", by_id["new"])

    def test_a_client_that_does_not_list_it_sees_no_fields(self):
        guest = self.client.for_client(client="guest")
        self.store.stamp_audience("owner")
        self.store.set_fields("new", {"audience": "public"})
        self.store.set_fields("old", {"audience": "public"})
        detail = guest.recall_detail("south of town")
        self.assertEqual([r["id"] for r in detail["results"]], ["new", "old"])
        self.assertTrue(all("fields" not in r for r in detail["results"]))
        self.assertNotIn("superseded", json.dumps(detail))

    def test_the_access_log_note_is_the_one_word_and_only_when_the_stage_did_something(self):
        gateway = self.client.gateway
        self.assertEqual(gateway.recall("owner", {"query": "south of town"}).note, "superseded")
        self.store.delete("new")
        self.assertEqual(gateway.recall("owner", {"query": "south of town"}).note, "")


if __name__ == "__main__":
    unittest.main()
