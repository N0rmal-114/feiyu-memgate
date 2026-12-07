"""The mood recall stage: a request that names the owner's mood (context["mood"]) gets the newest memories written for
that mood added, whatever its query shares with them (the store capability `by_mood`)."""
import os
import tempfile
import time
import unittest

from feiyu_memgate import registry
from feiyu_memgate.backends.base import MAX_NEAR, MemoryBackend
from feiyu_memgate.backends.embedding import EmbeddingBackend
from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.client import LocalClient
from feiyu_memgate.config import build_gateway
from feiyu_memgate.core import stages
from feiyu_memgate.core.pool import Pool
from feiyu_memgate.core.recall import RecallContext, recall
from feiyu_memgate.errors import ConfigError
from feiyu_memgate.gateway.app import Gateway
from feiyu_memgate.model import MOODS, Candidate, ClientPolicy, Hit

from tests.test_backend_embedding import FakeEmbeddingServer

MARK = "superseded_by"


def cand(ref, score, date=None, fields=None, source="s", store=None):
    return Candidate(score=score, source=source, store=store, ref=ref, text="text of " + ref, date=date,
                     fields=dict(fields or {}))


class MoodStore(InMemoryBackend):
    """An in-memory store whose find() returns what the test scripts, and whose by_mood() can fail or hang."""

    def __init__(self, found=(), fail=False, delay=0.0):
        super().__init__()
        self.found = list(found)
        self.fail, self.delay = fail, delay
        self.calls = []

    def find(self, query, limit, timeout=None, ctl=None):
        return list(self.found)

    def by_mood(self, mood, limit, timeout=None, ctl=None):
        self.calls.append((mood, limit))
        if self.delay:
            time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("boom")
        return super().by_mood(mood, limit, timeout, ctl)


class NoMood(MemoryBackend):
    """A store without the capability."""

    writable = False

    def find(self, query, limit, timeout=None, ctl=None):
        return []


class Garbage(NoMood):
    def by_mood(self, mood, limit, timeout=None, ctl=None):
        return "not a list"


class Liar(NoMood):
    """A store that lists memories of other moods, and a memory twice."""

    def by_mood(self, mood, limit, timeout=None, ctl=None):
        return [Hit(ref="wrong", score=0.0, text="t", date="2026-05-01", fields={"mood": "happy"}),
                Hit(ref="none", score=0.0, text="t", date="2026-05-02"),
                Hit(ref="ok", score=0.0, text="t", date="2026-05-03", fields={"mood": mood}),
                Hit(ref="ok", score=0.0, text="t", date="2026-05-03", fields={"mood": mood})]


WORDS = {1: "zebra quartz harbor", 2: "violet lantern meadow", 3: "copper orbit bridge", 4: "marble thunder window",
         5: "crimson pencil valley", 6: "golden whistle canyon"}  # far apart: `dedupe` must not merge any two


def tired_store(count=4, **options):
    """A store holding `count` tired memories (t1 oldest) and some of other moods and none."""
    store = MoodStore(**options)
    for n in range(1, count + 1):
        store.put(WORDS[n], ref="t%d" % n, date="2026-03-0%d" % n, fields={"mood": "tired"})
    store.put("a sad one", ref="sad", date="2026-03-09", fields={"mood": "sad"})
    store.put("no mood", ref="plain", date="2026-03-09")
    return store


class Case(unittest.TestCase):
    def setUp(self):
        self.pool = Pool()
        self.addCleanup(self.pool.close)

    def ctx(self, stores=None, limit=5, seconds=3.0, context=None, **kw):
        self.notes, self.lines = [], []
        ctx = RecallContext("a message that says what happened", limit, pool=self.pool, notes=self.notes,
                            context={"mood": "tired"} if context is None else context, log=self.lines.append,
                            deadline=time.monotonic() + seconds, **kw)
        ctx.stores = dict(stores or {})
        return ctx

    def prepare(self, stage, cands, stores=None, **kw):
        ctx = self.ctx(stores, **kw)
        return stage.prepare(cands, ctx), ctx

    @staticmethod
    def ids(items):
        return [c.ref for c in items]


class NearStore(MoodStore):
    """A store that can order the memories of a mood by similarity, as the test scripts it (`likeness`: ref -> score):
    it records every near it is given."""

    mood_near = True

    def __init__(self, likeness=None, **options):
        super().__init__(**options)
        self.likeness = dict(likeness or {})
        self.nears = []
        self.asked = []

    def by_mood(self, mood, limit, timeout=None, ctl=None, near=None):
        self.nears.append(near)
        self.asked.append(limit)
        hits = super().by_mood(mood, 50, timeout, ctl)
        if near is None:
            return hits[:limit]
        hits.sort(key=lambda h: -self.likeness.get(h.ref, 0.0))  # stable: a tie keeps the newest first
        return [Hit(ref=h.ref, score=self.likeness.get(h.ref, 0.0), text=h.text, date=h.date, fields=h.fields)
                for h in hits[:limit]]


def near_store(likeness=None, refs=("t1", "t2", "t3", "t4"), **options):
    """A NearStore holding the tired memories `refs` ("t<n>" is of day n of March)."""
    store = NearStore(likeness, **options)
    for ref in refs:
        n = int(ref[1:])
        store.put(WORDS[n], ref=ref, date="2026-03-0%d" % n, fields={"mood": "tired"})
    return store


# ------------------------------------------------------------------ options and registration

class OptionsTest(unittest.TestCase):
    def test_the_defaults(self):
        stage = stages.Mood()
        self.assertEqual((stage.add, stage.when_full, stage.pick), (2, "replace", "newest"))

    def test_pick_is_newest_or_similar(self):
        for pick in ("newest", "similar"):
            self.assertEqual(stages.Mood(pick=pick).pick, pick)
        for bad in ("Similar", "oldest", "", None, 1, True, ["similar"], "newest "):
            with self.subTest(pick=bad), self.assertRaises(ConfigError):
                stages.Mood(pick=bad)
        stage = registry.create("recall_stage", {"type": "mood", "pick": "similar", "add": 1})
        self.assertEqual((stage.add, stage.pick), (1, "similar"))
        with self.assertRaises(ConfigError):
            registry.create("recall_stage", {"type": "mood", "pick": "random"})

    def test_the_cap_on_the_text_is_the_one_of_the_stores(self):
        self.assertEqual(stages.MOOD_MAX_NEAR, MAX_NEAR)

    def test_the_ranges(self):
        for options in ({"add": 0}, {"add": 4}, {"add": 2}, {"when_full": "skip"}, {"when_full": "replace"}):
            stages.Mood(**options)
        for options in ({"add": 5}, {"add": -1}, {"add": 1.5}, {"add": True}, {"add": "2"}, {"add": None},
                        {"when_full": "drop"}, {"when_full": None}, {"when_full": 1}, {"when_full": ["skip"]}):
            with self.subTest(options=options), self.assertRaises(ConfigError):
                stages.Mood(**options)

    def test_it_is_registered_by_name_and_with_options_and_is_not_a_default_stage(self):
        stage = registry.create("recall_stage", "mood")
        self.assertIsInstance(stage, stages.Mood)
        self.assertEqual(stage.name, "mood")
        stage = registry.create("recall_stage", {"type": "mood", "add": 3, "when_full": "skip"})
        self.assertEqual((stage.add, stage.when_full), (3, "skip"))
        self.assertNotIn("mood", stages.DEFAULT_STAGES)

    def test_it_acts_after_the_score_lines_and_placement_is_checked(self):
        self.assertEqual(stages.Mood.after, ("min_score", "relative_score", "date_range"))
        wrong = [registry.create("recall_stage", "mood"), registry.create("recall_stage", "min_score")]
        self.assertEqual(stages.misplaced(wrong), ["mood"])
        wrong = [registry.create("recall_stage", "relative_score"), registry.create("recall_stage", "min_score"),
                 registry.create("recall_stage", "mood")]
        self.assertEqual(stages.misplaced(wrong), [])
        right = [registry.create("recall_stage", n) for n in ("min_score", "relative_score", "mood")]
        self.assertEqual(stages.misplaced(right), [])

    def test_it_comes_after_date_range_when_both_are_configured(self):
        self.assertIn("date_range", stages.Mood.after)
        names = ("min_score", "relative_score", "mood", "date_range")
        wrong = [registry.create("recall_stage", n) for n in names]
        self.assertEqual(stages.misplaced(wrong), ["mood"])
        right = [registry.create("recall_stage", n) for n in ("min_score", "relative_score", "date_range", "mood")]
        self.assertEqual(stages.misplaced(right), [])

    def test_superseded_must_follow_it(self):
        self.assertIn("mood", stages.Superseded.after)
        built = [registry.create("recall_stage", n) for n in ("superseded", "mood")]
        self.assertEqual(stages.misplaced(built), ["superseded"])
        built = [registry.create("recall_stage", n) for n in ("min_score", "mood", "superseded")]
        self.assertEqual(stages.misplaced(built), [])

    def test_a_bad_option_in_a_configuration_is_refused(self):
        cfg = {"stores": {"private": {"type": "inmemory"}},
               "clients": {"owner": {"recall": ["private"], "write": "private"}},
               "recall": {"stages": ["min_score", {"type": "mood", "add": 9}]}}
        with self.assertRaises(ConfigError):
            build_gateway(cfg, env={}, log=lambda line: None)
        cfg["recall"]["stages"] = ["min_score", {"type": "mood", "when_full": "x"}]
        with self.assertRaises(ConfigError):
            build_gateway(cfg, env={}, log=lambda line: None)


# ------------------------------------------------------------------ no mood

class NoMoodTest(Case):
    def cands(self):
        return [cand("a", 0.9, "2026-11-24"), cand("b", 0.7, "2026-12-01"), cand("c", 0.5)]

    def assert_untouched(self, context, **kw):
        store = tired_store()
        cands = self.cands()
        before = [(c, c.score, dict(c.meta), c.text, c.date, dict(c.fields)) for c in cands]
        out, _ = self.prepare(stages.Mood(), cands, stores={"s": store}, context=context, **kw)
        self.assertIs(out, cands)
        self.assertEqual([(c, c.score, dict(c.meta), c.text, c.date, dict(c.fields)) for c in out], before)
        self.assertEqual(self.notes, [])
        self.assertEqual(self.lines, [])
        self.assertEqual(store.calls, [])  # nothing was listed

    def test_a_context_without_the_key(self):
        for context in ({}, {"channel": "x"}, {"today": "2026-12-04"}):
            with self.subTest(context=context):
                self.assert_untouched(context)

    def test_a_value_that_is_not_a_mood(self):
        for value in ("bored", "", "Tired", "tired ", None, 5, True, ["tired"], {"tired": 1}, 1.5):
            with self.subTest(value=value):
                self.assert_untouched({"mood": value})

    def test_no_context_at_all(self):
        for context in (None, [], "tired", 5):
            with self.subTest(context=context):
                ctx = self.ctx({"s": tired_store()})
                ctx.context = context
                cands = self.cands()
                self.assertIs(stages.Mood().prepare(cands, ctx), cands)
                self.assertEqual((self.notes, self.lines), ([], []))

    def test_a_context_object_the_stage_has_never_heard_of(self):
        ctx = self.ctx({"s": tired_store()})
        del ctx.context
        cands = self.cands()
        self.assertIs(stages.Mood().prepare(cands, ctx), cands)

    def test_the_whole_default_pipeline_answers_the_same_with_and_without_the_stage(self):
        def build(with_stage):
            names = list(stages.DEFAULT_STAGES)
            if with_stage:
                names.insert(names.index("newer_first"), "mood")
            return [registry.create("recall_stage", n) for n in names]

        def answer(stage_list, query, context):
            store = tired_store()
            store.put("主人喜欢吃冰淇淋", ref="a", date="2026-11-24")
            store.put("写代码调试程序", ref="c", date="2026-11-01")
            ctx = RecallContext(query, 5, pool=self.pool, notes=[], context=context)
            return recall({"s": store}, stage_list, ctx), ctx.notes

        for query in ("主人喜欢吃什么冰淇淋", "写代码", "完全无关的一句话", "tired memory"):
            for context in (None, {}, {"channel": "x"}, {"mood": "bored"}, {"mood": 3}):
                with self.subTest(query=query, context=context):
                    self.assertEqual(answer(build(True), query, context), answer(build(False), query, context))


# ------------------------------------------------------------------ adding

class AddTest(Case):
    def test_a_mood_adds_the_newest_two_by_default(self):
        store = tired_store()
        o = cand("o", 0.8, "2026-12-01")
        out, _ = self.prepare(stages.Mood(), [o], stores={"s": store})
        self.assertEqual(self.ids(out), ["o", "t4", "t3"])
        self.assertIs(out[0], o)
        self.assertEqual(store.calls, [("tired", 3)])  # room + the candidates already there

    def test_an_added_candidate_is_the_memory_of_the_store_it_came_from(self):
        store = MoodStore()
        store.put("said on the 24th", ref="m", date="2026-11-24",
                  fields={"speaker": "owner", "mood": "tired", "event_date": "2026-11-25"})
        (added,) = self.prepare(stages.Mood(), [], stores={"here": store})[0]
        self.assertEqual((added.source, added.store, added.ref, added.text, added.date),
                         ("here", store, "m", "said on the 24th", "2026-11-24"))
        self.assertEqual(added.fields, {"speaker": "owner", "mood": "tired", "event_date": "2026-11-25"})
        self.assertEqual(added.meta, {"by_mood": True})

    def test_the_meta_of_a_hit_is_kept_beside_the_mark(self):
        class WithMeta(MoodStore):
            def by_mood(self, mood, limit, timeout=None, ctl=None):
                return [Hit(ref="m", score=0.0, text="t", date="2026-01-01", meta={"x": 1}, fields={"mood": mood})]

        (added,) = self.prepare(stages.Mood(), [], stores={"s": WithMeta()})[0]
        self.assertEqual(added.meta, {"x": 1, "by_mood": True})

    def test_the_note_is_one_word_without_the_mood_and_is_written_once(self):
        _, _ = self.prepare(stages.Mood(), [cand("o", 0.5)], stores={"a": tired_store(), "b": tired_store()})
        self.assertEqual(self.notes, ["mood"])
        for mood in MOODS:
            self.prepare(stages.Mood(), [], stores={"s": tired_store()}, context={"mood": mood})
            self.assertEqual(self.notes, ["mood"])
            self.assertNotIn(mood, " ".join(self.notes + self.lines))

    def test_each_mood_lists_its_own_memories(self):
        store = tired_store()
        out, _ = self.prepare(stages.Mood(), [], stores={"s": store}, context={"mood": "sad"})
        self.assertEqual(self.ids(out), ["sad"])
        out, _ = self.prepare(stages.Mood(), [], stores={"s": store}, context={"mood": "happy"})
        self.assertEqual(out, [])

    def test_it_acts_with_no_candidate_at_all(self):
        out, _ = self.prepare(stages.Mood(add=3), [], stores={"s": tired_store()})
        self.assertEqual(self.ids(out), ["t4", "t3", "t2"])
        self.assertEqual(self.notes, ["mood"])

    def test_add_is_the_most_added_and_zero_adds_nothing(self):
        for add in (1, 2, 3, 4):
            out, _ = self.prepare(stages.Mood(add=add), [], stores={"s": tired_store(count=6)})
            self.assertEqual(self.ids(out), ["t6", "t5", "t4", "t3"][:add])
        store = tired_store()
        cands = [cand("o", 0.5)]
        out, _ = self.prepare(stages.Mood(add=0), cands, stores={"s": store})
        self.assertIs(out, cands)
        self.assertEqual(store.calls, [])  # nothing to list
        self.assertEqual(self.lines, [])

    def test_a_memory_that_is_a_candidate_already_is_not_added(self):
        store = tired_store()
        inside = cand("t4", 0.9, "2026-03-04", store=store)
        out, _ = self.prepare(stages.Mood(), [inside], stores={"s": store})
        self.assertEqual(self.ids(out), ["t4", "t3", "t2"])
        self.assertIs(out[0], inside)
        self.assertNotIn("by_mood", inside.meta)

    def test_a_candidate_of_another_source_with_the_same_ref_does_not_block_it(self):
        out, _ = self.prepare(stages.Mood(), [cand("t4", 0.9, source="other")], stores={"s": tired_store()})
        self.assertEqual(self.ids(out), ["t4", "t4", "t3"])

    def test_newest_day_first_across_stores_a_tie_in_the_order_of_the_stores_then_the_stores_own(self):
        a, b = MoodStore(), MoodStore()
        a.put("x", ref="a-new", date="2026-03-05", fields={"mood": "tired"})
        a.put("x", ref="a-old", date="2026-03-01", fields={"mood": "tired"})
        a.put("x", ref="a-b", date="2026-03-03", fields={"mood": "tired"})
        a.put("x", ref="a-a", date="2026-03-03", fields={"mood": "tired"})
        b.put("x", ref="b-same", date="2026-03-03", fields={"mood": "tired"})
        b.put("x", ref="b-nodate", fields={"mood": "tired"})
        out, _ = self.prepare(stages.Mood(add=4), [], stores={"a": a, "b": b})
        # a's own order inside a day is the order of the ref (a-a before a-b); a's memories come before b's
        self.assertEqual(self.ids(out), ["a-new", "a-a", "a-b", "b-same"])
        out, _ = self.prepare(stages.Mood(add=4), [], stores={"b": b, "a": a})
        self.assertEqual(self.ids(out), ["a-new", "b-same", "a-a", "a-b"])

    def test_a_memory_without_a_day_comes_after_those_with_one(self):
        store = MoodStore()
        store.put("x", ref="nodate", fields={"mood": "tired"})
        store.put("x", ref="dated", date="2020-01-01", fields={"mood": "tired"})
        out, _ = self.prepare(stages.Mood(), [], stores={"s": store})
        self.assertEqual(self.ids(out), ["dated", "nodate"])

    def test_the_event_date_decides_the_day(self):
        store = MoodStore()
        store.put("x", ref="said-late", date="2026-06-01", fields={"mood": "tired", "event_date": "2020-01-01"})
        store.put("x", ref="middle", date="2026-03-01", fields={"mood": "tired"})
        out, _ = self.prepare(stages.Mood(add=2), [], stores={"s": store, "t": MoodStore()})
        self.assertEqual(self.ids(out), ["middle", "said-late"])

    def test_a_hit_with_the_wrong_mood_or_a_repeat_is_not_believed(self):
        out, _ = self.prepare(stages.Mood(add=4), [], stores={"s": Liar()})
        self.assertEqual(self.ids(out), ["ok"])

    def test_a_store_without_the_capability_is_left_alone_without_a_word(self):
        out, _ = self.prepare(stages.Mood(), [cand("o", 0.5)], stores={"n": NoMood(), "s": tired_store()})
        self.assertEqual(self.ids(out), ["o", "t4", "t3"])
        self.assertEqual(self.notes, ["mood"])
        self.assertEqual(self.lines, [])

    def test_with_no_store_at_all_nothing_is_added(self):
        for stores in ({}, None):
            out, _ = self.prepare(stages.Mood(), [cand("o", 0.5)], stores=stores)
            self.assertEqual(self.ids(out), ["o"])
        ctx = self.ctx()
        del ctx.stores
        self.assertEqual(self.ids(stages.Mood().prepare([cand("o", 0.5)], ctx)), ["o"])

    def test_a_store_attribute_that_is_not_callable_is_not_a_capability(self):
        class Odd(NoMood):
            by_mood = "not a function"

        out, _ = self.prepare(stages.Mood(), [cand("o", 0.5)], stores={"s": Odd()})
        self.assertEqual(self.ids(out), ["o"])
        self.assertEqual(self.lines, [])


# ------------------------------------------------------------------ the limit

class LimitTest(Case):
    def full(self):
        return [cand("c1", 0.9), cand("c2", 0.8), cand("c3", 0.7), cand("c4", 0.6), cand("c5", 0.5)]

    def test_replace_takes_the_last_places_inside_the_limit(self):
        out, _ = self.prepare(stages.Mood(), self.full(), stores={"s": tired_store()}, limit=5)
        self.assertEqual(self.ids(out), ["c1", "c2", "c3", "t4", "t3", "c4", "c5"])
        self.assertEqual([c.score for c in out[:3]], [0.9, 0.8, 0.7])  # nobody that was there changed
        self.assertEqual([c.score for c in out[5:]], [0.6, 0.5])
        self.assertAlmostEqual(out[3].score, 0.7 - 0.1 / 3)  # spread between 0.7 and 0.6
        self.assertAlmostEqual(out[4].score, 0.7 - 0.2 / 3)

    def test_replace_ranks_the_candidates_by_score_whatever_order_they_come_in(self):
        cands = [cand("lo", 0.2), cand("hi", 0.9), cand("mid", 0.5)]
        out, _ = self.prepare(stages.Mood(), cands, stores={"s": tired_store()}, limit=3)
        self.assertEqual(self.ids(out), ["hi", "t4", "t3", "mid", "lo"])
        self.assertEqual({c.ref: c.score for c in out if c.ref in ("hi", "mid", "lo")},
                         {"hi": 0.9, "mid": 0.5, "lo": 0.2})

    def test_replace_keeps_the_delivered_order_of_equal_scores(self):
        cands = [cand("a", 0.5), cand("b", 0.5), cand("c", 0.5), cand("d", 0.5)]
        out, _ = self.prepare(stages.Mood(), cands, stores={"s": tired_store()}, limit=3)
        self.assertEqual(self.ids(out), ["a", "t4", "t3", "b", "c", "d"])
        self.assertEqual([c.score for c in out], [0.5] * 6)  # no room to spread: all the same

    def test_replace_with_room_left_displaces_nobody(self):
        cands = [cand("a", 0.9), cand("b", 0.5)]
        out, _ = self.prepare(stages.Mood(), cands, stores={"s": tired_store()}, limit=5)
        self.assertEqual(self.ids(out), ["a", "b", "t4", "t3"])
        self.assertAlmostEqual(out[2].score, 0.5 - 0.5 / 3)
        self.assertAlmostEqual(out[3].score, 0.5 - 1.0 / 3)

    def test_replace_with_a_limit_below_add_adds_no_more_than_the_limit(self):
        out, _ = self.prepare(stages.Mood(add=3), self.full()[:2], stores={"s": tired_store()}, limit=1)
        self.assertEqual(self.ids(out), ["t4", "c1", "c2"])
        self.assertEqual(len(out[:1]), 1)
        self.assertGreater(out[0].score, out[1].score)

    def tired(self, ref, score, store):
        return cand(ref, score, "2026-03-0%s" % ref[1], {"mood": "tired"}, store=store)

    def test_replace_moves_up_a_memory_of_the_mood_that_stood_behind_the_limit(self):
        # the search found it, but too far down to be delivered: it is moved, not listed a second time
        store = tired_store()
        far = self.tired("t4", 0.3, store)
        out, _ = self.prepare(stages.Mood(), self.full() + [far], stores={"s": store}, limit=5)
        self.assertEqual(self.ids(out), ["c1", "c2", "c3", "t4", "t3", "c4", "c5"])
        self.assertIs(out[3], far)
        self.assertAlmostEqual(far.score, 0.7 - 0.1 / 3)
        self.assertIs(far.meta.get("by_mood"), True)
        self.assertEqual({c.ref: c.score for c in out if c.ref.startswith("c")},
                         {"c1": 0.9, "c2": 0.8, "c3": 0.7, "c4": 0.6, "c5": 0.5})

    def test_replace_leaves_a_memory_of_the_mood_in_the_last_places_and_fills_only_the_others(self):
        store = tired_store()
        there = self.tired("t2", 0.6, store)
        cands = [cand("c1", 0.9), cand("c2", 0.8), cand("c3", 0.7), there, cand("c5", 0.5)]
        out, _ = self.prepare(stages.Mood(), cands, stores={"s": store}, limit=5)
        self.assertEqual(self.ids(out), ["c1", "c2", "c3", "t2", "t4", "c5"])  # one place was free: t4, not t3 too
        self.assertIs(out[3], there)
        self.assertNotIn("by_mood", there.meta)  # the search found it and it stays delivered: nothing was added
        self.assertTrue(0.7 >= out[3].score >= out[4].score >= 0.5)

    def test_replace_with_the_last_places_already_the_moods_changes_nothing(self):
        store = tired_store()
        cands = [cand("c1", 0.9), cand("c2", 0.8), cand("c3", 0.7), self.tired("t1", 0.6, store),
                 self.tired("t2", 0.5, store)]
        out, _ = self.prepare(stages.Mood(), cands, stores={"s": store}, limit=5)
        self.assertIs(out, cands)
        self.assertEqual(store.calls, [])
        self.assertEqual([c.score for c in out], [0.9, 0.8, 0.7, 0.6, 0.5])

    def test_replace_does_not_count_a_memory_of_the_mood_in_front_of_the_last_places(self):
        store = tired_store()
        first = self.tired("t4", 0.95, store)
        out, _ = self.prepare(stages.Mood(), [first] + self.full()[:4], stores={"s": store}, limit=5)
        self.assertEqual(self.ids(out), ["t4", "c1", "c2", "t3", "t2", "c3", "c4"])
        self.assertEqual(first.score, 0.95)

    def test_skip_adds_only_what_the_limit_leaves(self):
        stage = stages.Mood(when_full="skip")
        out, _ = self.prepare(stage, self.full(), stores={"s": tired_store()}, limit=5)
        self.assertEqual(self.ids(out), self.ids(self.full()))
        out, _ = self.prepare(stage, self.full()[:4], stores={"s": tired_store()}, limit=5)
        self.assertEqual(self.ids(out), ["c1", "c2", "c3", "c4", "t4"])
        self.assertAlmostEqual(out[4].score, 0.3)  # between the lowest candidate (0.6) and 0.0, one place
        out, _ = self.prepare(stage, self.full()[:3], stores={"s": tired_store()}, limit=5)
        self.assertEqual(self.ids(out), ["c1", "c2", "c3", "t4", "t3"])
        self.assertAlmostEqual(out[3].score, 0.7 * 2 / 3)
        self.assertAlmostEqual(out[4].score, 0.7 / 3)

    def test_a_limit_of_one_with_no_candidates_gives_the_newest_memory(self):
        out, _ = self.prepare(stages.Mood(), [], stores={"s": tired_store()}, limit=1)
        self.assertEqual(self.ids(out), ["t4"])

    def test_skip_with_a_full_list_does_not_ask_the_stores(self):
        store = tired_store()
        cands = self.full()
        out, _ = self.prepare(stages.Mood(when_full="skip"), cands, stores={"s": store}, limit=5)
        self.assertIs(out, cands)
        self.assertEqual(store.calls, [])
        out, _ = self.prepare(stages.Mood(when_full="skip"), cands + [cand("c6", 0.4)], stores={"s": store}, limit=5)
        self.assertEqual(store.calls, [])  # more candidates than the limit: never below zero

    def test_skip_with_no_candidate_adds_up_to_add(self):
        out, _ = self.prepare(stages.Mood(when_full="skip"), [], stores={"s": tired_store()})
        self.assertEqual(self.ids(out), ["t4", "t3"])
        self.assertAlmostEqual(out[0].score, 2 / 3)
        self.assertAlmostEqual(out[1].score, 1 / 3)

    def test_no_score_leaves_zero_to_one(self):
        for cands in ([], [cand("a", 1.0)], [cand("a", 0.0)], [cand("a", 0.0), cand("b", 0.0)], self.full()):
            for when_full in ("replace", "skip"):
                out, _ = self.prepare(stages.Mood(add=4, when_full=when_full), cands, stores={"s": tired_store(6)})
                self.assertTrue(all(0.0 <= c.score <= 1.0 for c in out), (when_full, cands))

    def test_the_recalls_own_sort_puts_them_where_the_rule_says(self):
        for when_full, expected in (("replace", ["c1", "c2", "c3", "t4", "t3", "c4", "c5"]),
                                    ("skip", ["c1", "c2", "c3", "c4", "c5"])):
            with self.subTest(when_full=when_full):
                out, _ = self.prepare(stages.Mood(when_full=when_full), self.full(), stores={"s": tired_store()})
                self.assertEqual(self.ids(sorted(out, key=lambda c: -c.score)), expected)


# ------------------------------------------------------------------ failures

class FailureTest(Case):
    def test_a_store_that_raises_is_a_fault_and_the_others_are_still_listed(self):
        good = MoodStore()
        good.put("t", ref="g", date="2026-03-01", fields={"mood": "tired"})
        out, _ = self.prepare(stages.Mood(), [cand("o", 0.5)], stores={"bad": tired_store(fail=True), "good": good})
        self.assertEqual(self.ids(out), ["o", "g"])
        self.assertEqual(self.notes, ["mood", "mood-failed"])
        self.assertEqual(self.lines, ["piece-error client=- mood-failed stage=mood where=by_mood error=RuntimeError"])

    def test_nothing_logged_holds_the_mood_a_text_a_date_or_an_id(self):
        self.prepare(stages.Mood(), [cand("secret-ref", 0.5)], stores={"s": tired_store(fail=True)})
        line = " ".join(self.lines + self.notes)
        for word in ("tired", "text of", "secret-ref", "t4", "2026", "-03-", "a message"):
            self.assertNotIn(word, line)

    def test_a_store_that_answers_with_rubbish_is_a_fault(self):
        out, _ = self.prepare(stages.Mood(), [cand("o", 0.5)], stores={"g": Garbage()})
        self.assertEqual(self.ids(out), ["o"])
        self.assertEqual(self.notes, ["mood", "mood-failed"])
        self.assertEqual(self.lines, ["piece-error client=- mood-failed stage=mood where=by_mood error=bad-result"])

    def test_a_store_that_hangs_costs_one_second_at_most_and_nothing_else(self):
        started = time.monotonic()
        out, _ = self.prepare(stages.Mood(), [cand("o", 0.5)], stores={"s": tired_store(delay=1.3)})
        self.assertLess(time.monotonic() - started, 1.25)
        self.assertEqual(self.ids(out), ["o"])
        self.assertEqual(self.notes, ["mood", "mood-failed"])
        self.assertEqual(self.lines, ["piece-error client=- mood-failed stage=mood where=by_mood error=no-result"])

    def test_all_the_listings_of_one_request_share_one_budget(self):
        stores = {"a": tired_store(delay=1.3), "b": tired_store(delay=1.3), "c": tired_store(delay=1.3)}
        started = time.monotonic()
        out, _ = self.prepare(stages.Mood(), [cand("o", 0.5)], stores=stores)
        self.assertLess(time.monotonic() - started, 1.25)
        self.assertEqual(self.ids(out), ["o"])
        self.assertEqual(len(stores["b"].calls) + len(stores["c"].calls), 0)

    def test_a_few_milliseconds_left_do_not_start_another_listing(self):
        now = [1000.0]

        class Late(MoodStore):
            def by_mood(self, mood, limit, timeout=None, ctl=None):
                self.calls.append((mood, limit))
                now[0] += 0.99
                return []

        stores = {"a": Late(), "b": tired_store()}
        self.notes, self.lines = [], []
        ctx = RecallContext("q", 5, pool=self.pool, notes=self.notes, context={"mood": "tired"},
                            log=self.lines.append, clock=lambda: now[0], deadline=1003.0)
        ctx.stores = stores
        out = stages.Mood().prepare([cand("o", 0.5)], ctx)
        self.assertEqual(len(stores["a"].calls), 1)
        self.assertEqual(stores["b"].calls, [])
        self.assertEqual(self.ids(out), ["o"])

    def test_the_budget_is_at_most_half_of_what_is_left(self):
        started = time.monotonic()
        out, _ = self.prepare(stages.Mood(), [cand("o", 0.5)], stores={"s": tired_store(delay=1.0)}, seconds=0.8)
        self.assertLess(time.monotonic() - started, 0.7)
        self.assertEqual(self.ids(out), ["o"])

    def test_an_exception_inside_the_stage_is_a_fault_and_the_candidates_come_back_as_they_were(self):
        cands = [cand("a", 0.9, "2026-12-01"), cand("b", 0.5, "2026-11-24")]
        stage = stages.Mood()
        stage._listed = None  # not callable: the stage must not fail the recall
        out, _ = self.prepare(stage, cands, stores={"s": tired_store()})
        self.assertIs(out, cands)
        self.assertEqual([(c.ref, c.score, c.meta) for c in out], [("a", 0.9, {}), ("b", 0.5, {})])
        self.assertEqual(self.notes, ["mood", "mood-failed"])
        self.assertEqual(self.lines, ["piece-error client=- mood-failed stage=mood where=prepare error=TypeError"])

    def test_a_context_whose_get_raises_is_a_fault_not_a_failure(self):
        class Angry(dict):
            def get(self, key, default=None):
                raise RuntimeError("boom")

        cands = [cand("a", 0.9)]
        ctx = self.ctx({"s": tired_store()})
        ctx.context = Angry(mood="tired")
        self.assertIs(stages.Mood().prepare(cands, ctx), cands)
        self.assertEqual(self.notes, ["mood-failed"])
        self.assertEqual(self.lines, ["piece-error client=- mood-failed stage=mood where=prepare error=RuntimeError"])


# ------------------------------------------------------------------ in a recall

class PickTest(Case):
    def test_newest_never_passes_near_to_any_store(self):
        for stage in (stages.Mood(), stages.Mood(pick="newest")):
            store = near_store({"t1": 0.9, "t2": 0.8})
            out, _ = self.prepare(stage, [], stores={"s": store})
            self.assertEqual(self.ids(out), ["t4", "t3"])
            self.assertEqual(store.nears, [None])

    def test_similar_passes_the_query_of_the_request_to_a_store_that_can_use_it(self):
        near, plain = near_store({"t1": 0.9}), tired_store()
        out, _ = self.prepare(stages.Mood(pick="similar"), [], stores={"near": near, "plain": plain})
        self.assertEqual(near.nears, ["a message that says what happened"])
        self.assertEqual(plain.calls, [("tired", 2)])
        self.assertEqual(self.notes, ["mood"])  # the plain store was asked as always: no fault
        self.assertEqual(self.lines, [])
        self.assertEqual(len(out), 2)

    def test_a_store_without_mood_near_is_asked_as_it_is_today(self):
        # MoodStore.by_mood takes no `near` at all: passing one would be a TypeError, so a fault
        store = tired_store(3)
        out, _ = self.prepare(stages.Mood(pick="similar"), [], stores={"s": store})
        self.assertEqual(self.ids(out), ["t3", "t2"])
        self.assertEqual(self.lines, [])

    def test_a_store_whose_mood_near_is_not_true_is_not_given_near(self):
        store = tired_store(3)
        store.mood_near = "yes"
        out, _ = self.prepare(stages.Mood(pick="similar"), [], stores={"s": store})
        self.assertEqual(self.ids(out), ["t3", "t2"])
        self.assertEqual(self.lines, [])

    def test_with_one_store_that_orders_by_similarity_the_two_most_similar_are_added_even_when_oldest(self):
        store = near_store({"t1": 0.9, "t2": 0.8, "t3": 0.1, "t4": 0.05})
        out, _ = self.prepare(stages.Mood(pick="similar"), [], stores={"s": store})
        self.assertEqual(self.ids(out), ["t1", "t2"])
        self.assertEqual(self.ids(self.prepare(stages.Mood(), [], stores={"s": tired_store()})[0]), ["t4", "t3"])

    def test_the_stores_are_asked_for_as_many_as_before(self):
        store = near_store({"t1": 0.9})
        self.prepare(stages.Mood(pick="similar"), [cand("o", 0.5)], stores={"s": store})
        self.assertEqual(store.asked, [3])  # add 2 + the 1 candidate of the answer, as with "newest"

    def test_those_that_came_with_a_similarity_first_then_the_others_newest_day_first(self):
        near = near_store({"t1": 0.2, "t2": 0.9}, refs=("t1", "t2"))
        plain = MoodStore()
        plain.put("new one", ref="p-new", date="2026-04-01", fields={"mood": "tired"})
        plain.put("old one", ref="p-old", date="2026-01-01", fields={"mood": "tired"})
        for stores in ({"plain": plain, "near": near}, {"near": near, "plain": plain}):  # the order of the stores
            out, _ = self.prepare(stages.Mood(add=4, pick="similar"), [], stores=stores)
            self.assertEqual(self.ids(out), ["t2", "t1", "p-new", "p-old"])
        out, _ = self.prepare(stages.Mood(add=4, pick="similar"), [], stores={"plain": plain})
        self.assertEqual(self.ids(out), ["p-new", "p-old"])
        out, _ = self.prepare(stages.Mood(add=3, pick="similar"), [], stores={"plain": plain, "near": near})
        self.assertEqual(self.ids(out), ["t2", "t1", "p-new"])

    def test_a_hit_of_a_near_call_with_a_zero_score_is_still_one_that_came_with_a_similarity(self):
        near = near_store({"t1": 0.2}, refs=("t1", "t2"))  # t2: no likeness told, score 0.0
        plain = MoodStore()
        plain.put("new one", ref="p-new", date="2026-04-01", fields={"mood": "tired"})
        out, _ = self.prepare(stages.Mood(add=3, pick="similar"), [], stores={"plain": plain, "near": near})
        self.assertEqual(self.ids(out), ["t1", "t2", "p-new"])

    def test_a_tie_of_similarity_keeps_the_order_of_the_stores_then_the_stores_own(self):
        first = near_store({"t1": 0.5, "t2": 0.5}, refs=("t1", "t2"))
        second = near_store({"t3": 0.5, "t4": 0.5}, refs=("t3", "t4"))
        for stores, expected in (({"a": first, "b": second}, ["t2", "t1", "t4", "t3"]),
                                 ({"b": second, "a": first}, ["t4", "t3", "t2", "t1"])):
            out, _ = self.prepare(stages.Mood(add=4, pick="similar"), [], stores=stores)
            self.assertEqual(self.ids(out), expected)

    def test_a_tie_among_the_others_is_the_order_of_the_stores_then_the_stores_own(self):
        a, b = MoodStore(), MoodStore()
        for store, refs in ((a, ("a1", "a2")), (b, ("b1", "b2"))):
            for ref in refs:
                store.put(ref, ref=ref, date="2026-03-01", fields={"mood": "tired"})
        out, _ = self.prepare(stages.Mood(add=4, pick="similar"), [], stores={"b": b, "a": a})
        self.assertEqual(self.ids(out), ["b1", "b2", "a1", "a2"])

    def test_the_added_candidates_get_the_spread_scores_not_the_similarity(self):
        store = near_store({"t1": 0.9, "t2": 0.8})
        out, _ = self.prepare(stages.Mood(pick="similar"), [cand("o", 0.6), cand("p", 0.4)], stores={"s": store},
                              limit=3)
        scores = {c.ref: c.score for c in out}
        self.assertEqual([c.ref for c in sorted(out, key=lambda c: -c.score)], ["o", "t1", "t2", "p"])
        self.assertNotIn(0.9, scores.values())
        self.assertNotIn(0.8, scores.values())
        self.assertTrue(all(0.0 <= s <= 1.0 for s in scores.values()))
        added = {c.ref: c for c in out if c.meta.get("by_mood")}
        self.assertEqual(sorted(added), ["t1", "t2"])
        self.assertTrue(scores["t1"] > scores["t2"])

    def test_a_candidate_in_the_answer_is_not_added_and_one_behind_the_limit_is_moved_up(self):
        store = near_store({"t1": 0.9, "t2": 0.8, "t3": 0.7})
        tired = {"mood": "tired"}
        behind = cand("t3", 0.1, fields=tired)
        cands = [cand("t1", 0.9, fields=tired), cand("x", 0.5), cand("y", 0.4), behind]
        out, _ = self.prepare(stages.Mood(pick="similar"), cands, stores={"s": store}, limit=3)
        self.assertEqual(self.ids(out), ["t1", "t2", "t3", "x", "y"])
        self.assertIs(out[2], behind)
        self.assertEqual([c.ref for c in out if c.meta.get("by_mood")], ["t2", "t3"])

    def test_a_near_call_that_raises_is_a_fault_and_the_answer_still_comes(self):
        bad = near_store({"t1": 0.9}, fail=True)
        good = MoodStore()
        good.put("t", ref="g", date="2026-03-01", fields={"mood": "tired"})
        out, _ = self.prepare(stages.Mood(pick="similar"), [cand("o", 0.5)], stores={"bad": bad, "good": good})
        self.assertEqual(self.ids(out), ["o", "g"])
        self.assertEqual(self.notes, ["mood", "mood-failed"])
        self.assertEqual(self.lines, ["piece-error client=- mood-failed stage=mood where=by_mood error=RuntimeError"])
        self.assertEqual(bad.nears, ["a message that says what happened"])

    def test_a_query_that_is_empty_blank_too_long_or_not_a_string_is_asked_without_near(self):
        for query in ("", "   ", "x" * (MAX_NEAR + 1), None, 5):
            with self.subTest(query=query if not isinstance(query, str) else len(query)):
                store = near_store({"t1": 0.9, "t2": 0.8})
                ctx = self.ctx({"s": store})
                ctx.query = query
                out = stages.Mood(pick="similar").prepare([], ctx)
                self.assertEqual(self.ids(out), ["t4", "t3"])
                self.assertEqual(store.nears, [None])
                self.assertEqual(self.lines, [])

    def test_a_query_of_the_most_characters_is_passed(self):
        store = near_store({"t1": 0.9, "t2": 0.8})
        ctx = self.ctx({"s": store})
        ctx.query = "q" * MAX_NEAR
        out = stages.Mood(pick="similar").prepare([], ctx)
        self.assertEqual(self.ids(out), ["t1", "t2"])
        self.assertEqual(store.nears, ["q" * MAX_NEAR])

    def test_a_request_without_a_mood_calls_no_store_whatever_the_pick(self):
        store = near_store({"t1": 0.9})
        for context in ({}, {"mood": "bored"}):
            out, _ = self.prepare(stages.Mood(pick="similar"), [cand("o", 0.5)], stores={"s": store}, context=context)
            self.assertEqual(self.ids(out), ["o"])
        self.assertEqual((store.nears, store.asked), ([], []))

    def test_a_hit_that_is_of_another_mood_is_still_not_believed(self):
        class Wrong(NearStore):
            def by_mood(self, mood, limit, timeout=None, ctl=None, near=None):
                return [Hit(ref="w", score=0.99, text="t", date="2026-05-01", fields={"mood": "happy"}),
                        Hit(ref="r", score=0.5, text="t", date="2026-05-01", fields={"mood": mood})]

        out, _ = self.prepare(stages.Mood(pick="similar"), [], stores={"s": Wrong()})
        self.assertEqual(self.ids(out), ["r"])

    def test_a_near_store_whose_score_is_not_a_number_is_a_fault_like_any_bad_answer(self):
        class Odd(NearStore):
            def by_mood(self, mood, limit, timeout=None, ctl=None, near=None):
                return [Hit(ref="a", score=float("nan"), text="t", date="2026-05-01", fields={"mood": mood})]

        good = tired_store(2)
        out, _ = self.prepare(stages.Mood(pick="similar"), [], stores={"odd": Odd(), "good": good})
        self.assertEqual(self.ids(out), ["t2", "t1"])
        self.assertEqual(self.lines, ["piece-error client=- mood-failed stage=mood where=by_mood error=bad-result"])


class PickRecallTest(unittest.TestCase):
    """A real recall over a real EmbeddingBackend and a fake embeddings endpoint."""

    QUERY = "after a night shift I could hardly stand"
    CLOSE = "after a night shift I could hardly stand up"
    OTHER = {"t2": "quartz harbor zebra window", "t3": "violet lantern meadow", "t4": "copper orbit bridge"}

    def setUp(self):
        self.pool = Pool()
        self.addCleanup(self.pool.close)
        self.server = FakeEmbeddingServer()
        self.addCleanup(self.server.stop)
        self.store = EmbeddingBackend(":memory:", url=self.server.url, model="fake-model", floor=0.0, ceil=1.0)
        self.addCleanup(self.store.close)
        self.store.put(self.CLOSE, ref="t1", date="2026-01-01", fields={"mood": "tired"})  # the oldest, the closest
        for n, (ref, text) in enumerate(sorted(self.OTHER.items()), start=2):
            self.store.put(text, ref=ref, date="2026-03-0%d" % n, fields={"mood": "tired"})
        self.store.put("gloomy rain on the harbor", ref="sad", date="2026-04-01", fields={"mood": "sad"})

    def delivered(self, **options):
        # a line no memory reaches on its own: what the mood stage adds is all there is to deliver
        names = [{"type": "min_score", "value": 0.999}, registry.create("recall_stage", dict(options, type="mood")),
                 "record_audience", "fill_text", "redact", "dedupe", "budget"]
        stage_list = [registry.create("recall_stage", n) if isinstance(n, (str, dict)) else n for n in names]
        ctx = RecallContext(self.QUERY, 5, pool=self.pool, context={"mood": "tired"}, notes=[])
        out = recall({"s": self.store}, stage_list, ctx)
        return [r["text"] for r in out["results"]]

    def test_the_oldest_memory_that_is_closest_to_the_message_is_delivered_with_similar_only(self):
        newest = self.delivered(pick="newest")
        similar = self.delivered(pick="similar")
        self.assertEqual(newest, ["copper orbit bridge", "violet lantern meadow"])
        self.assertEqual(self.delivered(), newest)
        self.assertNotIn(self.CLOSE, newest)
        self.assertEqual(similar[0], self.CLOSE)
        self.assertEqual(len(similar), 2)
        self.assertNotIn("gloomy rain on the harbor", similar)  # the memory of another mood

    def test_the_message_costs_one_embeddings_request_for_the_search_and_the_mood_together(self):
        before = len(self.server.requests)
        self.delivered(pick="similar")
        self.assertEqual(len(self.server.requests) - before, 1)


class RecallTest(Case):
    def pipeline(self, *extra, **options):
        names = ["min_score", "relative_score", registry.create("recall_stage", dict(options, type="mood"))]
        names += list(extra) or ["record_audience", "fill_text", "drop_oversize", "redact", "dedupe", "budget"]
        return [registry.create("recall_stage", n) if isinstance(n, str) else n for n in names]

    def test_a_request_whose_finds_return_nothing_gets_the_memories_for_the_mood(self):
        store = tired_store()
        for context, expected in (({"mood": "tired"}, [WORDS[4], WORDS[3]]), ({}, []),
                                  ({"mood": "happy"}, [])):
            with self.subTest(context=context):
                ctx = RecallContext("something no memory shares", 5, pool=self.pool, context=context, notes=[])
                out = recall({"s": store}, self.pipeline(), ctx)
                self.assertEqual([r["text"] for r in out["results"]], expected)

    def test_the_added_memories_are_read_cleaned_and_counted_like_any_other(self):
        class Marker(stages.RecallStage):
            def prepare(self, candidates, ctx):
                self.seen = [(c.ref, c.meta.get("by_mood")) for c in candidates]
                return candidates

        marker = Marker()
        ctx = RecallContext("q", 5, pool=self.pool, context={"mood": "tired"}, notes=[])
        out = recall({"s": tired_store()}, self.pipeline(marker, "fill_text", "redact", "budget"), ctx)
        self.assertEqual(marker.seen, [("t4", True), ("t3", True)])
        self.assertEqual([r["text"] for r in out["results"]], [WORDS[4], WORDS[3]])
        small = self.pipeline(registry.create("recall_stage", {"type": "budget", "max_chars": 30}))
        ctx = RecallContext("q", 5, pool=self.pool, context={"mood": "tired"}, notes=[])
        out = recall({"s": tired_store()}, small, ctx)
        self.assertEqual(len(out["results"]), 1)
        self.assertEqual(out["more"], 1)

    def test_an_explained_recall_shows_them_as_added_by_the_stage(self):
        ctx = RecallContext("q", 5, pool=self.pool, context={"mood": "tired"}, trace=True)
        out = recall({"s": tired_store()}, self.pipeline("fill_text"), ctx)
        rows = {row["id"]: row for row in out["candidates"]}
        self.assertEqual((rows["t4"]["added_by"], rows["t3"]["added_by"]), ("mood", "mood"))
        self.assertEqual(rows["t4"]["outcome"], "delivered")
        self.assertEqual(out["stages"], ["min_score", "relative_score", "mood", "fill_text"])

    def test_with_a_full_list_the_delivered_order_is_the_rule_of_the_option(self):
        store = MoodStore(found=[Hit(ref="f%d" % n, score=1.0 - n / 10, text="found %d" % n, date="2026-01-01")
                                 for n in range(1, 4)])
        for n in range(1, 4):
            store.put(WORDS[n], ref="t%d" % n, date="2026-03-0%d" % n, fields={"mood": "tired"})
        expected = {"replace": ["found 1", WORDS[3], WORDS[2]], "skip": ["found 1", "found 2",
                                                                                       "found 3"]}
        for when_full, texts in expected.items():
            with self.subTest(when_full=when_full):
                stage_list = [registry.create("recall_stage", {"type": "mood", "when_full": when_full}),
                              registry.create("recall_stage", "fill_text")]
                ctx = RecallContext("q", 3, pool=self.pool, context={"mood": "tired"}, notes=[])
                out = recall({"s": store}, stage_list, ctx)
                self.assertEqual([r["text"] for r in out["results"]], texts)

    def test_a_memory_of_the_mood_the_search_ranked_behind_the_limit_is_delivered(self):
        store = MoodStore()
        store.put(WORDS[1], ref="t1", date="2026-03-01", fields={"mood": "tired"})
        store.found = [Hit(ref="f%d" % n, score=1.0 - n / 10, text="found %d" % n, date="2026-01-01")
                       for n in range(1, 4)]
        store.found.append(Hit(ref="t1", score=0.2, text=WORDS[1], date="2026-03-01", fields={"mood": "tired"}))
        for context, texts in (({"mood": "tired"}, ["found 1", "found 2", WORDS[1]]),
                               ({}, ["found 1", "found 2", "found 3"])):
            with self.subTest(context=context):
                ctx = RecallContext("q", 3, pool=self.pool, context=context, notes=[])
                out = recall({"s": store}, [registry.create("recall_stage", "mood"),
                                            registry.create("recall_stage", "fill_text")], ctx)
                self.assertEqual([r["text"] for r in out["results"]], texts)

    def test_add_zero_changes_nothing_of_the_answer(self):
        store = tired_store()
        store.found = [Hit(ref="x", score=0.9, text="found", date=None)]
        ctx = RecallContext("q", 5, pool=self.pool, context={"mood": "tired"}, notes=[])
        out = recall({"s": store}, self.pipeline(add=0), ctx)
        self.assertEqual([r["id"] for r in out["results"]], ["x"])

    def test_a_failing_store_is_a_fault_and_the_answer_still_comes(self):
        store = tired_store(fail=True)
        store.found = [Hit(ref="x", score=0.9, text="found", date=None)]
        ctx = RecallContext("q", 5, pool=self.pool, context={"mood": "tired"}, notes=[])
        out = recall({"s": store}, self.pipeline(), ctx)
        self.assertEqual([r["id"] for r in out["results"]], ["x"])
        self.assertIn("mood-failed", ctx.notes)

    def test_a_superseded_memory_added_by_mood_is_put_behind_its_replacement(self):
        store = MoodStore()
        store.put("text of new", ref="new", date="2026-06-01", fields={"audience": "owner"})
        store.put("text of old", ref="old", date="2026-01-01",
                  fields={"audience": "owner", "mood": "tired", MARK: "new"})
        ctx = RecallContext("q", 5, pool=self.pool, context={"mood": "tired"}, notes=[])
        stage_list = [registry.create("recall_stage", n) for n in ("min_score", "relative_score", "mood",
                                                                    "superseded", "fill_text")]
        out = recall({"s": store}, stage_list, ctx)
        self.assertEqual([r["id"] for r in out["results"]], ["new", "old"])
        self.assertEqual(stages.misplaced(stage_list), [])
        # in mode "drop" the older memory is left out
        stage_list[3] = registry.create("recall_stage", {"type": "superseded", "mode": "drop"})
        ctx = RecallContext("q", 5, pool=self.pool, context={"mood": "tired"}, notes=[])
        out = recall({"s": store}, stage_list, ctx)
        self.assertEqual([r["id"] for r in out["results"]], [])

    def test_a_memory_added_by_mood_that_the_client_may_not_see_is_dropped_by_record_audience(self):
        store = MoodStore()
        store.put("a public one", ref="pub", date="2026-03-02", fields={"audience": "public", "mood": "tired"})
        store.put("a private one", ref="priv", date="2026-03-03", fields={"audience": "owner", "mood": "tired"})
        store.put("one with no audience", ref="none", date="2026-03-04", fields={"mood": "tired"})
        store.stamp_audience("owner")
        self.assertTrue(store.checks_audience)
        for audience, expected in (("public", ["pub"]), ("owner", ["none", "priv", "pub"])):
            with self.subTest(audience=audience):
                ctx = RecallContext("q", 8, pool=self.pool, context={"mood": "tired"}, audience=audience,
                                    public=audience != "owner", notes=[])
                out = recall({"s": store}, self.pipeline(add=4), ctx)
                self.assertEqual(sorted(r["id"] for r in out["results"]), expected)


# ------------------------------------------------------------------ through a gateway

WORN = "when the owner is worn out, do not ask about work, let them lie down for half an hour"
SAID = "three nights without real sleep and the forms are still not checked"
LUNCH = "the owner likes noodles for lunch"
KEY = ("tok-mood-").ljust(40, "0")


def gateway(stage_names):
    store = InMemoryBackend()
    policies = {"owner": ClientPolicy("owner", write="s", recall=("s",), daily_writes=50)}
    gw = Gateway({"s": store}, policies, {"owner": KEY}, log=lambda line: None,
                 stages=[registry.create("recall_stage", n) for n in stage_names])
    return gw, store


def remember(gw, *messages):
    reply = gw.remember("owner", {"messages": [dict({"role": "user"}, **m) for m in messages]})
    assert reply.status == 200, reply.body
    return reply


def texts(gw, query, **body):
    reply = gw.recall("owner", dict(body, query=query))
    assert reply.status == 200, reply.body
    return [item["text"] for item in reply.body["results"]]


MOOD_STAGES = ["min_score", "relative_score", "mood", "record_audience", "fill_text", "redact", "dedupe", "budget"]
PLAIN_STAGES = ["min_score", "relative_score", "record_audience", "fill_text", "redact", "dedupe", "budget"]


class EndToEndTest(unittest.TestCase):
    def filled(self, stage_names):
        gw, store = gateway(stage_names)
        self.addCleanup(gw.close)
        remember(gw, {"content": WORN, "mood": "tired"}, {"content": LUNCH})
        return gw, store

    def test_a_message_that_shares_no_word_with_the_memory_finds_it_with_the_mood(self):
        gw, store = self.filled(MOOD_STAGES)
        self.assertEqual(sorted(r["fields"]["mood"] for r in store.records() if "mood" in r["fields"]), ["tired"])
        self.assertEqual(texts(gw, SAID, context={"mood": "tired"}), [WORN])

    def test_the_same_request_without_the_context_key_is_answered_as_before(self):
        gw, _ = self.filled(MOOD_STAGES)
        self.assertEqual(texts(gw, SAID), [])
        self.assertEqual(texts(gw, SAID, context={"channel": "chat"}), [])
        self.assertEqual(texts(gw, SAID, context={"mood": "sad"}), [])  # nothing is for sad

    def test_a_gateway_without_the_stage_does_not_use_the_mood(self):
        gw, _ = self.filled(PLAIN_STAGES)
        self.assertEqual(texts(gw, SAID, context={"mood": "tired"}), [])

    def test_the_answer_of_a_request_without_a_mood_is_the_same_with_and_without_the_stage(self):
        with_stage, _ = self.filled(MOOD_STAGES)
        without, _ = self.filled(PLAIN_STAGES)
        for query in (SAID, "noodles for lunch", "lie down", "an unrelated question"):
            for body in ({}, {"context": {"channel": "x"}}, {"context": {"mood": "bored"}}):
                with self.subTest(query=query, body=body):
                    a = with_stage.recall("owner", dict(body, query=query))
                    b = without.recall("owner", dict(body, query=query))
                    self.assertEqual(a.status, b.status)
                    self.assertEqual([{k: v for k, v in r.items() if k != "id"} for r in a.body["results"]],
                                     [{k: v for k, v in r.items() if k != "id"} for r in b.body["results"]])
                    self.assertEqual({k: v for k, v in a.body.items() if k != "results"},
                                     {k: v for k, v in b.body.items() if k != "results"})

    def test_a_real_recall_still_finds_what_the_words_find_and_adds_the_mood_memory(self):
        gw, _ = self.filled(MOOD_STAGES)
        self.assertEqual(texts(gw, "noodles for lunch", context={"mood": "tired"}), [LUNCH, WORN])

    def test_a_bad_mood_in_a_remember_request_is_refused_as_a_bad_kind_is(self):
        gw, store = gateway(MOOD_STAGES)
        self.addCleanup(gw.close)
        bad = gw.remember("owner", {"messages": [{"role": "user", "content": "x", "mood": "bored"}]})
        wrong_kind = gw.remember("owner", {"messages": [{"role": "user", "content": "x", "kind": "bored"}]})
        self.assertEqual((bad.status, bad.body), (wrong_kind.status, wrong_kind.body))
        self.assertEqual(bad.status, 400)
        self.assertEqual(store.refs(), [])

    def test_it_works_through_a_gateway_built_from_a_file_and_a_local_client(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, "gateway.toml")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("""
[stores.private]
type = "inmemory"

[clients.owner]
recall = ["private"]
write = "private"
rate_limit = 100000

[recall]
stages = ["min_score", "relative_score", {type = "mood", add = 1}, "record_audience", "fill_text", "redact",
          "dedupe", "budget"]
""")
        client = LocalClient.from_config(path, client="owner", env={}, log=lambda line: None)
        self.addCleanup(client.close)
        self.assertTrue(client.remember(WORN, mood="tired"))
        self.assertEqual([r["text"] for r in client.recall_detail(SAID, context={"mood": "tired"})["results"]], [WORN])
        self.assertEqual(client.recall_detail(SAID)["results"], [])
        stage = next(s for s in client.gateway.stages if s.name == "mood")
        self.assertEqual(stage.add, 1)


if __name__ == "__main__":
    unittest.main()
