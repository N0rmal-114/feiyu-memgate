"""The record field `mood` and the store capability `by_mood(mood, limit, timeout=None, ctl=None)`.

One set of checks (ByMoodChecks) runs against every store that offers it: sqlite, inmemory, embedding. The hybrid
store delegates to its vector child (HybridByMoodTest); openviking does not offer it.
"""
import math
import os
import sqlite3
import tempfile
import time
import unittest
from unittest import mock

from feiyu_memgate import model
from feiyu_memgate.backends import _sqlfile
from feiyu_memgate.backends import embedding as embedding_module
from feiyu_memgate.backends.base import MAX_MOOD_SCAN, MAX_NEAR, MemoryBackend
from feiyu_memgate.backends.embedding import EmbeddingBackend
from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.backends.openviking import OpenVikingBackend
from feiyu_memgate.backends.sqlite import SQLiteBackend
from feiyu_memgate.errors import BackendError
from feiyu_memgate.model import FIELDS, MOODS, REQUEST_FIELDS, Hit, valid_mood, valid_request_field

from tests.test_backend_embedding import EmbeddingTestBase, FakeCtl, FakeEmbeddingServer, fake_vector
from tests.test_backend_hybrid import hybrid_of


def tired(**more):
    return dict({"mood": "tired"}, **more)


class ModelMoodTest(unittest.TestCase):
    def test_the_six_moods(self):
        self.assertEqual(MOODS, ("sad", "angry", "anxious", "tired", "lonely", "happy"))

    def test_valid_mood(self):
        for mood in MOODS:
            with self.subTest(mood=mood):
                self.assertTrue(valid_mood(mood))
        for bad in ("Tired", "tired ", "bored", "", None, 3, ["tired"], True):
            with self.subTest(mood=bad):
                self.assertFalse(valid_mood(bad))

    def test_mood_stands_after_kind_and_before_superseded_by(self):
        self.assertEqual(FIELDS[FIELDS.index("kind") + 1:], ("mood", "superseded_by"))

    def test_mood_is_the_last_request_field(self):
        self.assertEqual(REQUEST_FIELDS[-1], "mood")
        self.assertEqual(REQUEST_FIELDS[:-1], ("channel", "origin", "event_date", "kind", "audience"))

    def test_a_request_field_mood_is_valid_only_for_a_mood(self):
        for mood in MOODS:
            self.assertTrue(valid_request_field("mood", mood))
        for bad in ("bored", "", None, 1, "TIRED", ["sad"]):
            self.assertFalse(valid_request_field("mood", bad))

    def test_clean_fields_keeps_a_mood(self):
        self.assertEqual(model.clean_fields({"mood": "sad", "kind": "event"}), {"mood": "sad", "kind": "event"})


class ByMoodChecks:
    """What every store that offers `by_mood` must do. A subclass gives store() (a new empty writable store, closed
    when the test ends) and, when the store can be opened read-only over the same data, read_only(store).
    `cancel_raises` is False for a store that does no slow work and does not use `ctl` (the in-memory one)."""

    cancel_raises = True

    def store(self):
        raise NotImplementedError

    def read_only(self, be):
        return None

    def filled(self):
        be = self.store()
        be.put("tired old", ref="r1", date="2026-03-01", fields=tired())
        be.put("tired middle", ref="r5", date="2026-03-05", fields=tired())
        be.put("tired new", ref="r10", date="2026-03-10", fields=tired())
        be.put("sad one", ref="s1", date="2026-03-11", fields={"mood": "sad"})
        be.put("no mood", ref="n1", date="2026-03-12")
        return be

    @staticmethod
    def refs(hits):
        return [h.ref for h in hits]

    def test_the_store_offers_it(self):
        self.assertTrue(callable(getattr(self.store(), "by_mood", None)))

    def test_only_the_asked_mood_newest_day_first(self):
        be = self.filled()
        self.assertEqual(self.refs(be.by_mood("tired", 10)), ["r10", "r5", "r1"])
        self.assertEqual(self.refs(be.by_mood("sad", 10)), ["s1"])
        self.assertEqual(self.refs(be.by_mood("happy", 10)), [])

    def test_limit_cuts_the_oldest(self):
        be = self.filled()
        self.assertEqual(self.refs(be.by_mood("tired", 2)), ["r10", "r5"])
        self.assertEqual(self.refs(be.by_mood("tired", 1)), ["r10"])
        self.assertEqual(len(be.by_mood("tired", 50)), 3)

    def test_a_memory_without_a_day_comes_after_those_with_one_in_the_order_of_the_ref(self):
        be = self.store()
        be.put("no day b", ref="b", fields=tired())
        be.put("dated", ref="d", date="2026-01-01", fields=tired())
        be.put("no day a", ref="a", date="not a day", fields=tired())
        be.put("event day", ref="e", date="2026-05-01", fields=tired(event_date="2025-01-01"))
        self.assertEqual(self.refs(be.by_mood("tired", 10)), ["d", "e", "a", "b"])

    def test_a_tie_is_in_the_order_of_the_ref(self):
        be = self.store()
        for ref in ("b", "c", "a", "d"):
            be.put("text " + ref, ref=ref, date="2026-03-05", fields=tired())
        self.assertEqual(self.refs(be.by_mood("tired", 10)), ["a", "b", "c", "d"])

    def test_event_date_decides_the_day(self):
        be = self.store()
        be.put("said late, about early", ref="e", date="2026-03-20", fields=tired(event_date="2026-03-02"))
        be.put("middle", ref="m", date="2026-03-10", fields=tired())
        self.assertEqual(self.refs(be.by_mood("tired", 10)), ["m", "e"])

    def test_limit_is_one_to_fifty(self):
        be = self.filled()
        for bad in (0, -1, 51, 1.5, None, True, "3"):
            with self.subTest(limit=bad), self.assertRaises(ValueError):
                be.by_mood("tired", bad)

    def test_the_mood_must_be_one_of_the_moods(self):
        be = self.filled()
        for bad in ("bored", "", None, 3, "Tired", ["tired"]):
            with self.subTest(mood=bad), self.assertRaises(ValueError):
                be.by_mood(bad, 5)

    def test_the_hit_has_ref_text_date_fields_a_zero_score_and_no_similarity(self):
        be = self.store()
        be.put("text of it", ref="m", date="2026-03-20", fields={"mood": "lonely", "speaker": "owner", "kind": "plan"})
        (hit,) = be.by_mood("lonely", 5)
        self.assertIsInstance(hit, Hit)
        self.assertEqual((hit.ref, hit.text, hit.date), ("m", "text of it", "2026-03-20"))
        self.assertEqual(hit.fields, {"mood": "lonely", "speaker": "owner", "kind": "plan"})
        self.assertEqual(hit.score, 0.0)
        self.assertEqual(hit.meta, {})

    def test_an_empty_store_gives_nothing(self):
        self.assertEqual(self.store().by_mood("tired", 5), [])

    def test_find_and_record_carry_the_mood(self):
        be = self.store()
        be.put("worn out today", ref="m", fields=tired())
        self.assertEqual(be.record("m")["fields"], {"mood": "tired"})
        self.assertEqual(be.find("worn out today", 3)[0].fields, {"mood": "tired"})

    def test_the_mood_can_be_set_and_removed_afterwards(self):
        be = self.store()
        be.put("worn out today", ref="m", date="2026-03-02")
        self.assertEqual(be.by_mood("tired", 5), [])
        be.set_fields("m", {"mood": "tired"})
        self.assertEqual(self.refs(be.by_mood("tired", 5)), ["m"])
        be.set_fields("m", {"mood": None})
        self.assertEqual(be.by_mood("tired", 5), [])

    def test_deleted_and_replaced_memories_follow(self):
        be = self.filled()
        be.delete("r5")
        be.put("moved", ref="r1", date="2026-04-01", fields={"mood": "happy"})
        self.assertEqual(self.refs(be.by_mood("tired", 10)), ["r10"])
        self.assertEqual(self.refs(be.by_mood("happy", 10)), ["r1"])

    def test_a_read_only_store_answers(self):
        be = self.filled()
        ro = self.read_only(be)
        if ro is None:
            self.skipTest("this store has no read-only form over the same data")
        self.assertEqual(self.refs(ro.by_mood("tired", 10)), ["r10", "r5", "r1"])
        with self.assertRaises(PermissionError):
            ro.put("x", ref="x", date="2026-03-02")

    def test_near_is_none_or_a_string_of_one_to_max_near_characters(self):
        be = self.filled()
        for good in (None, "x", "a message " * 3, "y" * MAX_NEAR):
            with self.subTest(near=good if good is None else len(good)):
                be.by_mood("tired", 5, near=good)
        secret = "secret-near-text"
        for bad in ("", "z" * (MAX_NEAR + 1), 5, 1.5, True, b"bytes", ["x"], {"a": 1}, (secret,)):
            with self.subTest(near=type(bad).__name__), self.assertRaises(ValueError) as caught:
                be.by_mood("tired", 5, near=bad)
            self.assertNotIn(secret, str(caught.exception))

    def test_a_cancelled_call_raises_instead_of_answering_partly(self):
        be = self.filled()
        ctl = FakeCtl()
        ctl.cancelled = True
        if self.cancel_raises:
            with self.assertRaises(BackendError):
                be.by_mood("tired", 10, ctl=ctl)
            return
        try:
            hits = be.by_mood("tired", 10, ctl=ctl)
        except BackendError:
            return
        self.assertEqual(self.refs(hits), ["r10", "r5", "r1"])


class NearIgnoredChecks:
    """The stores that cannot order by similarity take `near`, check it and ignore it."""

    def test_the_store_does_not_offer_the_similarity_order(self):
        self.assertIs(self.store().mood_near, False)

    def test_near_changes_nothing(self):
        be = self.filled()
        plain = be.by_mood("tired", 10)
        near = be.by_mood("tired", 10, near="tired new")
        self.assertEqual([(h.ref, h.score, h.text, h.date, h.fields, h.meta) for h in near],
                         [(h.ref, h.score, h.text, h.date, h.fields, h.meta) for h in plain])
        self.assertEqual([h.score for h in near], [0.0, 0.0, 0.0])


class InMemoryByMoodTest(NearIgnoredChecks, ByMoodChecks, unittest.TestCase):
    cancel_raises = False  # the in-memory store does not use `ctl`

    def store(self):
        return InMemoryBackend()

    def read_only(self, be):
        be.writable = False
        return be


class SQLiteByMoodTest(NearIgnoredChecks, ByMoodChecks, unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = os.path.join(self._tmp.name, "mem.db")
        self.opened = []

    def tearDown(self):
        for be in self.opened:
            be.close()

    def store(self):
        be = SQLiteBackend(self.path)
        self.opened.append(be)
        return be

    def read_only(self, be):
        be.close()
        ro = SQLiteBackend(self.path, writable=False)
        self.opened.append(ro)
        return ro

    def test_it_is_one_query_over_the_mood_column(self):
        be = SQLiteBackend(":memory:")
        self.addCleanup(be.close)
        be.put("one", ref="a", date="2026-03-02", fields=tired())
        statements = []
        be._db.set_trace_callback(statements.append)
        try:
            be.by_mood("tired", 5)
        finally:
            be._db.set_trace_callback(None)
        selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
        self.assertEqual(len(selects), 1)
        self.assertIn("mood", selects[0])
        self.assertNotIn("terms", selects[0])
        self.assertNotIn("LIKE", selects[0].upper())

    def test_a_closed_store_raises_backend_error(self):
        be = self.filled()
        be.close()
        with self.assertRaises(BackendError):
            be.by_mood("tired", 5)

    def test_an_out_of_time_call_raises_backend_error(self):
        be = self.filled()
        with self.assertRaises(BackendError):
            be.by_mood("tired", 5, timeout=0.0)

    def test_no_time_at_all_is_out_of_time_even_when_the_clock_has_not_moved(self):
        be = self.filled()
        with mock.patch("feiyu_memgate.backends._sqlfile.time.monotonic", return_value=1000.0):
            with self.assertRaises(BackendError):
                be.by_mood("tired", 5, timeout=0.0)
            with self.assertRaises(BackendError):
                be.by_mood("tired", 5, timeout=-1)
            self.assertEqual(len(be.by_mood("tired", 5, timeout=5.0)), len(be.by_mood("tired", 5)))


class EmbeddingByMoodTest(EmbeddingTestBase, ByMoodChecks):
    def store(self):
        return self.open()

    def read_only(self, be):
        be.close()
        return self.open(writable=False)

    def test_no_embeddings_request_is_made(self):
        be = self.filled()
        before = len(self.server.requests)
        be.by_mood("tired", 5)
        self.assertEqual(len(self.server.requests), before)

    def test_a_closed_store_raises_backend_error(self):
        be = self.filled()
        be.close()
        with self.assertRaises(BackendError):
            be.by_mood("tired", 5)


def _cosine(a, b):
    """The cosine of the fake vectors of two texts."""
    va, vb = fake_vector(a), fake_vector(b)
    return sum(x * y for x, y in zip(va, vb)) / (math.sqrt(sum(x * x for x in va)) * math.sqrt(sum(y * y for y in vb)))


QUERY = "after a night shift I could hardly stand"
CLOSE = "after a night shift I could hardly stand up"
MIDDLE = "a long day of questions from relatives"
FAR = "quartz harbor zebra window"


class EmbeddingNearTest(EmbeddingTestBase):
    """by_mood(..., near=text): the memories of the mood, the closest to the text first."""

    def open(self, **options):
        options.setdefault("floor", 0.0)
        options.setdefault("ceil", 1.0)
        options.setdefault("cue_margin", 0.05)
        return super().open(**options)

    def filled(self, **options):
        be = self.open(**options)
        be.put(CLOSE, ref="old-close", date="2026-01-01", fields=tired())
        be.put(MIDDLE, ref="mid", date="2026-02-01", fields=tired())
        be.put(FAR, ref="new-far", date="2026-03-01", fields=tired())
        be.put(QUERY, ref="other-mood", date="2026-03-05", fields={"mood": "sad"})
        be.put(QUERY, ref="no-mood", date="2026-03-06")
        return be

    @staticmethod
    def refs(hits):
        return [h.ref for h in hits]

    def test_the_store_offers_the_similarity_order(self):
        self.assertIs(self.open().mood_near, True)
        self.assertIs(MemoryBackend.mood_near, False)

    def test_the_memories_come_in_the_order_of_their_similarity_not_of_their_day(self):
        be = self.filled()
        by_day = self.refs(be.by_mood("tired", 10))
        self.assertEqual(by_day, ["new-far", "mid", "old-close"])
        hits = be.by_mood("tired", 10, near=QUERY)
        cosines = {"old-close": _cosine(QUERY, CLOSE), "mid": _cosine(QUERY, MIDDLE), "new-far": _cosine(QUERY, FAR)}
        self.assertEqual(self.refs(hits), sorted(cosines, key=lambda ref: -cosines[ref]))
        self.assertEqual(self.refs(hits)[0], "old-close")
        self.assertEqual(self.refs(be.by_mood("tired", 1, near=QUERY)), ["old-close"])
        self.assertEqual(self.refs(be.by_mood("tired", 2, near=QUERY)), self.refs(hits)[:2])

    def test_the_score_is_the_one_find_gives(self):
        be = self.filled()
        hits = be.by_mood("tired", 10, near=QUERY)
        found = {h.ref: h for h in be.find(QUERY, 20)}
        for hit in hits:
            expected = found[hit.ref].score if hit.ref in found else 0.0
            self.assertAlmostEqual(hit.score, expected, places=9)
            self.assertTrue(0.0 <= hit.score <= 1.0)
        self.assertGreater(hits[0].score, 0.5)
        self.assertEqual(hits[0].fields, tired())
        self.assertEqual((hits[0].text, hits[0].date), (CLOSE, "2026-01-01"))

    def test_the_score_is_clamped_like_find_clamps_it(self):
        be = self.open(floor=0.3, ceil=0.6)
        be.put(QUERY, ref="same", date="2026-01-01", fields=tired())
        be.put(FAR, ref="far", date="2026-01-02", fields=tired())
        hits = be.by_mood("tired", 10, near=QUERY)
        self.assertEqual(hits[0].ref, "same")
        self.assertEqual(hits[0].score, 1.0)
        self.assertTrue(all(0.0 <= h.score <= 1.0 for h in hits))

    def test_below_the_floor_the_order_is_still_the_similarity(self):
        # A message that only tells what happened is often further from every memory of the mood than find() would
        # deliver; the closest of them is still the one that fits.
        closer, further = sorted([MIDDLE, FAR], key=lambda text: -_cosine(QUERY, text))
        floor = _cosine(QUERY, closer) + 0.01
        self.assertLess(_cosine(QUERY, further), _cosine(QUERY, closer))
        self.assertLess(floor, 1.0)
        be = self.open(floor=floor, ceil=1.0)
        be.put(closer, ref="old-closer", date="2026-01-01", fields=tired())
        be.put(further, ref="new-further", date="2026-03-01", fields=tired())
        hits = be.by_mood("tired", 10, near=QUERY)
        self.assertEqual(self.refs(hits), ["old-closer", "new-further"])
        self.assertEqual([h.score for h in hits], [0.0, 0.0])
        self.assertEqual(self.refs(be.by_mood("tired", 1, near=QUERY)), ["old-closer"])

    def test_a_tie_is_the_newest_day_first_then_the_ref(self):
        be = self.open()
        be.put(MIDDLE, ref="b", date="2026-02-01", fields=tired())
        be.put(MIDDLE, ref="a", date="2026-02-01", fields=tired())
        be.put(MIDDLE, ref="newer", date="2026-02-09", fields=tired())
        be.put(MIDDLE, ref="undated", fields=tired())
        be.put(MIDDLE, ref="event", date="2025-01-01", fields=tired(event_date="2026-03-01"))
        be.put(QUERY, ref="best", date="2020-01-01", fields=tired())
        self.assertEqual(self.refs(be.by_mood("tired", 10, near=QUERY)),
                         ["best", "event", "newer", "a", "b", "undated"])

    def test_without_near_the_answer_and_its_zero_scores_are_what_they_were(self):
        be = self.filled()
        before = self.server.requests
        plain = be.by_mood("tired", 10)
        self.assertEqual(self.refs(plain), ["new-far", "mid", "old-close"])
        self.assertEqual([h.score for h in plain], [0.0, 0.0, 0.0])
        self.assertEqual(be.by_mood("tired", 10, near=None), plain)
        self.assertEqual(len(self.server.requests), len(before))

    def test_a_memory_found_through_its_cues_counts_when_the_store_searches_by_cues(self):
        for use_cues in (True, False):
            with self.subTest(use_cues=use_cues):
                be = self.open(path=":memory:", use_cues=use_cues)
                be.put(FAR, ref="cued", date="2026-01-01", fields=tired(), cues=[QUERY])
                be.put(MIDDLE, ref="plain", date="2026-01-02", fields=tired())
                hits = be.by_mood("tired", 10, near=QUERY)
                found = {h.ref: h for h in be.find(QUERY, 10)}
                by_ref = {h.ref: h for h in hits}
                if use_cues:
                    self.assertEqual(self.refs(hits)[0], "cued")
                    self.assertGreater(by_ref["cued"].score, 0.8)
                    self.assertAlmostEqual(by_ref["cued"].score, found["cued"].score, places=9)
                else:
                    self.assertAlmostEqual(by_ref["cued"].score, max(0.0, _cosine(QUERY, FAR)), places=6)
                    self.assertLess(by_ref["cued"].score, 0.8)

    def test_the_cue_bar_rises_with_the_cues_beyond_the_third_as_in_find(self):
        be = self.open(path=":memory:", cue_margin=0.0, cue_margin_step=0.1)
        be.put(FAR, ref="many", date="2026-01-01", fields=tired(), cues=[QUERY, "one", "two", "three", "four"])
        found = {h.ref: h for h in be.find(QUERY, 10)}
        hit = be.by_mood("tired", 10, near=QUERY)[0]
        self.assertAlmostEqual(hit.score, found["many"].score, places=9)

    def test_a_query_just_searched_for_costs_no_second_embeddings_call(self):
        be = self.filled()
        be.find(QUERY, 5)
        calls = len(self.server.requests)
        be.by_mood("tired", 10, near=QUERY)
        self.assertEqual(len(self.server.requests), calls)
        be.by_mood("tired", 10, near="a different message")
        self.assertEqual(len(self.server.requests), calls + 1)
        be.by_mood("tired", 10, near="a different message")  # and its vector is kept too
        self.assertEqual(len(self.server.requests), calls + 1)
        be.find("a different message", 5)
        self.assertEqual(len(self.server.requests), calls + 1)

    def test_a_failing_endpoint_raises_backend_error(self):
        be = self.filled()
        self.server.set("error")
        with self.assertRaises(BackendError):
            be.by_mood("tired", 10, near="never embedded before")
        self.server.set("garbage")
        with self.assertRaises(BackendError):
            be.by_mood("tired", 10, near="never embedded before either")
        self.server.set("ok")
        self.assertEqual(len(be.by_mood("tired", 10, near="never embedded before")), 3)

    def test_no_time_and_a_cancelled_call_raise_backend_error(self):
        be = self.filled()
        with self.assertRaises(BackendError):
            be.by_mood("tired", 10, timeout=0.0, near=QUERY)
        ctl = FakeCtl()
        ctl.cancelled = True
        with self.assertRaises(BackendError):
            be.by_mood("tired", 10, ctl=ctl, near=QUERY)
        with self.assertRaises(BackendError):
            be.by_mood("tired", 10, ctl=ctl, near="something else")

    def test_a_call_cancelled_after_the_listing_raises_backend_error(self):
        be = self.filled()
        ctl = FakeCtl()
        ctl.cancelled = False
        real = be._loaded

        def loaded_then_cancelled(deadline, cues):
            out = real(deadline, cues)
            ctl.cancelled = True
            return out

        with mock.patch.object(be, "_loaded", loaded_then_cancelled):
            with self.assertRaises(BackendError):
                be.by_mood("tired", 10, ctl=ctl, near=QUERY)

    def test_a_budget_spent_after_the_listing_raises_backend_error(self):
        real = _sqlfile.mood_rows

        def listed_then_late(*args, **kwargs):
            out = real(*args, **kwargs)
            time.sleep(0.15)
            return out

        be = self.filled()
        be.by_mood("tired", 10, near=QUERY)  # the query vector is cached now: no embeddings request can fail first
        with mock.patch.object(_sqlfile, "mood_rows", listed_then_late), \
                mock.patch.object(be, "_loaded", side_effect=AssertionError("loaded after the budget was spent")):
            with self.assertRaises(BackendError):
                be.by_mood("tired", 10, timeout=0.05, near=QUERY)

    def test_a_budget_spent_while_the_vectors_load_raises_backend_error(self):
        be = self.filled()
        real = be._loaded

        def loaded_then_late(deadline, cues):
            out = real(deadline, cues)
            time.sleep(0.15)
            return out

        with mock.patch.object(be, "_loaded", loaded_then_late):
            with self.assertRaises(BackendError):
                be.by_mood("tired", 10, timeout=0.1, near=QUERY)

    def test_a_vector_of_another_size_raises_backend_error_as_find_does(self):
        be = self.filled()
        self.server.set(dims=8)
        with self.assertRaises(BackendError):
            be.by_mood("tired", 10, near="a query of another size")

    def test_only_the_newest_max_mood_scan_memories_are_scored(self):
        self.assertEqual(MAX_MOOD_SCAN, 1000)
        be = self.filled()
        with mock.patch.object(embedding_module, "MAX_MOOD_SCAN", 2):
            hits = be.by_mood("tired", 10, near=QUERY)
        self.assertEqual(sorted(self.refs(hits)), ["mid", "new-far"])  # the closest one is the oldest: out of the scan
        self.assertEqual(self.refs(hits)[0], "mid")

    def test_a_memory_whose_vector_is_missing_comes_last(self):
        be = self.filled()
        real = be._loaded

        def without(deadline, cues):
            snapshot, owned, version = real(deadline, cues)
            return [(ref, vec) for ref, vec in snapshot if ref != "old-close"], owned, version

        with mock.patch.object(be, "_loaded", without):
            hits = be.by_mood("tired", 10, near=QUERY)
        self.assertEqual(self.refs(hits)[-1], "old-close")
        self.assertEqual(len(hits), 3)
        self.assertEqual(hits[-1].score, 0.0)

    def test_one_statement_lists_the_memories_with_the_scan_limit_and_no_vector_is_read_from_the_file(self):
        be = self.filled()
        be.by_mood("tired", 10, near=QUERY)  # loads the cache
        calls = []
        real = embedding_module._sqlfile.mood_rows

        def spy(read, stored, mood, limit, budget, ctl):
            calls.append((mood, limit))
            return real(read, stored, mood, limit, budget, ctl)

        with mock.patch.object(embedding_module._sqlfile, "mood_rows", spy):
            be.by_mood("tired", 3, near=QUERY)
            be.by_mood("tired", 3)
        self.assertEqual(calls, [("tired", MAX_MOOD_SCAN), ("tired", 3)])

    def test_a_write_by_another_connection_is_seen(self):
        be = self.filled()
        be.by_mood("tired", 10, near=QUERY)
        other = self.open(path=self.path)
        other.put(QUERY, ref="fresh", date="2026-01-02", fields=tired())
        self.assertEqual(self.refs(be.by_mood("tired", 10, near=QUERY))[0], "fresh")

    def test_a_whitespace_only_near_is_asked_for_nothing_and_answers_newest_first(self):
        be = self.filled()
        before = len(self.server.requests)
        hits = be.by_mood("tired", 10, near="   ")
        self.assertEqual(self.refs(hits), ["new-far", "mid", "old-close"])
        self.assertEqual(len(self.server.requests), before)

    def test_a_read_only_store_answers_by_similarity_too(self):
        be = self.filled()
        be.close()
        ro = self.open(writable=False)
        self.assertEqual(self.refs(ro.by_mood("tired", 1, near=QUERY)), ["old-close"])


class _FileWithoutMood:
    """A store file as it was before the column `mood` existed: every field column but that one."""

    def make(self, open_store):
        be = open_store()
        be.put("worn out", ref="old", date="2026-03-02", fields={"kind": "event", "superseded_by": "x"})
        be.close()
        db = sqlite3.connect(self.path)
        db.execute("ALTER TABLE memories DROP COLUMN mood")
        db.execute("DELETE FROM info WHERE key = 'record_version'")
        db.commit()
        db.close()

    def columns(self):
        db = sqlite3.connect(self.path)
        try:
            return [row[1] for row in db.execute("PRAGMA table_info(memories)").fetchall()]
        finally:
            db.close()


class SQLiteOldFileTest(_FileWithoutMood, unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = os.path.join(self._tmp.name, "old.db")

    def test_a_file_that_lacks_only_mood_is_upgraded_when_opened_writable(self):
        self.make(lambda: SQLiteBackend(self.path))
        self.assertNotIn("mood", self.columns())
        be = SQLiteBackend(self.path)
        self.addCleanup(be.close)
        self.assertEqual(sorted(self.columns()[4:]), sorted(FIELDS))  # the new column is added at the end
        self.assertEqual(be.record("old")["fields"], {"kind": "event", "superseded_by": "x"})
        self.assertEqual(be.by_mood("tired", 5), [])
        be.put("tired now", ref="new", fields=tired())
        self.assertEqual([h.ref for h in be.by_mood("tired", 5)], ["new"])
        self.assertEqual(be.record("old")["fields"], {"kind": "event", "superseded_by": "x"})

    def test_a_read_only_open_changes_nothing_reads_what_is_there_and_has_no_moods(self):
        self.make(lambda: SQLiteBackend(self.path))
        before = self.columns()
        ro = SQLiteBackend(self.path, writable=False)
        self.addCleanup(ro.close)
        self.assertEqual(self.columns(), before)
        self.assertEqual(ro.record("old")["fields"], {"kind": "event", "superseded_by": "x"})
        self.assertEqual(ro.find("worn out", 3)[0].fields, {"kind": "event", "superseded_by": "x"})
        self.assertEqual(ro.by_mood("tired", 5), [])
        self.assertEqual(self.columns(), before)

    def test_a_file_made_before_any_field_answers_with_an_empty_list(self):
        db = sqlite3.connect(self.path)
        db.executescript("""CREATE TABLE memories (ref TEXT PRIMARY KEY, text TEXT NOT NULL, created_at INTEGER NOT NULL,
                            date TEXT);
                            CREATE TABLE info (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                            INSERT INTO memories VALUES ('old', 'an old memory', 1, '2026-03-02');""")
        db.commit()
        db.close()
        ro = SQLiteBackend(self.path, writable=False)
        self.addCleanup(ro.close)
        self.assertEqual(ro.by_mood("tired", 5), [])

    def test_the_sql_helper_answers_an_empty_list_for_a_table_without_the_column(self):
        db = sqlite3.connect(":memory:")
        db.executescript("CREATE TABLE memories (ref TEXT PRIMARY KEY, text TEXT NOT NULL, created_at INTEGER NOT NULL,"
                         " date TEXT, kind TEXT); INSERT INTO memories VALUES ('a', 't', 1, '2026-03-02', 'event');")
        from contextlib import contextmanager

        @contextmanager
        def read(deadline=None):
            yield db
        self.assertEqual(_sqlfile.mood_rows(read, ("kind",), "tired", 5, 5.0, None), [])


class EmbeddingOldFileTest(_FileWithoutMood, EmbeddingTestBase):
    def open_it(self, **options):
        options.setdefault("url", self.server.url)
        options.setdefault("model", "fake-model")
        be = EmbeddingBackend(self.path, **options)
        self.addCleanup(be.close)
        return be

    def test_a_file_that_lacks_only_mood_is_upgraded_when_opened_writable(self):
        self.make(self.open_it)
        self.assertNotIn("mood", self.columns())
        be = self.open_it()
        self.assertEqual(sorted(self.columns()[4:]), sorted(["vector"] + list(FIELDS)))
        self.assertEqual(be.record("old")["fields"], {"kind": "event", "superseded_by": "x"})
        self.assertEqual(be.by_mood("tired", 5), [])
        be.put("tired now", ref="new", fields=tired())
        self.assertEqual([h.ref for h in be.by_mood("tired", 5)], ["new"])

    def test_a_read_only_open_changes_nothing_and_has_no_moods(self):
        self.make(self.open_it)
        before = self.columns()
        ro = self.open_it(writable=False)
        self.assertEqual(self.columns(), before)
        self.assertEqual(ro.record("old")["fields"], {"kind": "event", "superseded_by": "x"})
        self.assertEqual(ro.by_mood("tired", 5), [])
        self.assertEqual(self.columns(), before)


class OpenVikingByMoodTest(unittest.TestCase):
    def test_the_store_does_not_offer_it(self):
        self.assertFalse(hasattr(OpenVikingBackend, "by_mood"))


class Moody(MemoryBackend):
    """A child that offers `by_mood` and records how it was called."""

    def __init__(self, cue_search=None, fail=False):
        self.cue_search = cue_search
        self.fail = fail
        self.calls = []

    def find(self, query, limit, timeout=None, ctl=None):
        return []

    def search_by_cues(self, on):
        pass

    def by_mood(self, mood, limit, timeout=None, ctl=None):
        self.calls.append((mood, limit, timeout, ctl))
        if self.fail:
            raise BackendError("boom")
        return [Hit(ref="from-" + str(self.cue_search), score=0.0, text="t", date="2026-03-01")]


class Plain(MemoryBackend):
    """A child with no `by_mood`."""

    def find(self, query, limit, timeout=None, ctl=None):
        return []


class NearMoody(Moody):
    """A child that can order by similarity and records the `near` it was given."""

    mood_near = True

    def by_mood(self, mood, limit, timeout=None, ctl=None, near=None):
        self.calls.append((mood, limit, timeout, ctl, near))
        return [Hit(ref="near-" + str(self.cue_search), score=0.5 if near else 0.0, text="t", date="2026-03-01")]


class HybridByMoodTest(unittest.TestCase):
    def test_it_asks_the_vector_child(self):
        keyword, vector = Moody("keyword"), Moody("vector")
        be = hybrid_of(keyword, vector, writable=False)
        hits = be.by_mood("tired", 3)
        self.assertEqual([h.ref for h in hits], ["from-vector"])
        self.assertEqual(len(vector.calls), 1)
        self.assertEqual(keyword.calls, [])
        self.assertEqual(vector.calls[0][:2], ("tired", 3))

    def test_with_no_vector_child_the_first_child_that_offers_it_answers(self):
        plain, first, second = Plain(), Moody("keyword"), Moody("other")
        be = hybrid_of(plain, first, second, writable=False)
        self.assertEqual([h.ref for h in be.by_mood("tired", 3)], ["from-keyword"])
        self.assertEqual(second.calls, [])

    def test_the_timeout_and_the_control_object_go_through(self):
        vector = Moody("vector")
        be = hybrid_of(Plain(), vector, writable=False)
        ctl = FakeCtl()
        be.by_mood("tired", 3, timeout=1.5, ctl=ctl)
        self.assertEqual(vector.calls[0][2], 1.5)
        self.assertIs(vector.calls[0][3], ctl)

    def test_a_child_that_fails_makes_it_fail(self):
        be = hybrid_of(Moody("vector", fail=True), writable=False)
        with self.assertRaises(BackendError):
            be.by_mood("tired", 3)

    def test_without_a_child_that_offers_it_the_hybrid_does_not_either(self):
        be = hybrid_of(Plain(), Plain(), writable=False)
        self.assertFalse(hasattr(be, "by_mood"))
        self.assertIsNone(getattr(be, "by_mood", None))

    def test_a_cancelled_call_raises_through_a_hybrid_over_sql_stores(self):
        server = FakeEmbeddingServer()
        self.addCleanup(server.stop)
        from feiyu_memgate import registry
        be = registry.create("backend", {"type": "hybrid", "children": [
            {"type": "sqlite", "path": ":memory:"},
            {"type": "embedding", "path": ":memory:", "url": server.url, "model": "fake-model"}]})
        self.addCleanup(be.close)
        be.put("in March", ref="m", date="2026-03-05", fields=tired())
        ctl = FakeCtl()
        ctl.cancelled = True
        with self.assertRaises(BackendError):
            be.by_mood("tired", 5, ctl=ctl)

    def test_a_hybrid_of_a_keyword_and_a_vector_store_lists_by_mood(self):
        server = FakeEmbeddingServer()
        self.addCleanup(server.stop)
        from feiyu_memgate import registry
        be = registry.create("backend", {"type": "hybrid", "children": [
            {"type": "sqlite", "path": ":memory:"},
            {"type": "embedding", "path": ":memory:", "url": server.url, "model": "fake-model"}]})
        self.addCleanup(be.close)
        be.put("in March", ref="m", date="2026-03-05", fields=tired())
        be.put("in April", ref="a", date="2026-04-05", fields=tired())
        be.put("another", ref="o", date="2026-04-06", fields={"mood": "sad"})
        self.assertEqual([h.ref for h in be.by_mood("tired", 5)], ["a", "m"])


class HybridNearTest(unittest.TestCase):
    def test_it_passes_near_on_to_a_vector_child_that_has_the_similarity_order(self):
        keyword, vector = Moody("keyword"), NearMoody("vector")
        be = hybrid_of(keyword, vector, writable=False)
        self.assertIs(be.mood_near, True)
        hits = be.by_mood("tired", 3, near="a message")
        self.assertEqual([(h.ref, h.score) for h in hits], [("near-vector", 0.5)])
        self.assertEqual(vector.calls[0][4], "a message")
        self.assertEqual(keyword.calls, [])
        be.by_mood("tired", 3)
        self.assertIsNone(vector.calls[1][4])

    def test_it_asks_a_child_without_the_similarity_order_without_near(self):
        child = Moody("vector")  # its by_mood has no `near` parameter at all
        be = hybrid_of(Plain(), child, writable=False)
        self.assertIs(be.mood_near, False)
        hits = be.by_mood("tired", 3, near="a message")
        self.assertEqual([h.ref for h in hits], ["from-vector"])
        self.assertEqual(child.calls[0][:2], ("tired", 3))

    def test_it_takes_mood_near_from_the_child_it_delegates_to(self):
        be = hybrid_of(NearMoody("keyword"), Moody("vector"), writable=False)
        self.assertIs(be.mood_near, False)  # the vector child answers, and it cannot
        be = hybrid_of(Plain(), NearMoody("first"), Moody("second"), writable=False)
        self.assertIs(be.mood_near, True)
        be = hybrid_of(Plain(), writable=False)
        self.assertFalse(getattr(be, "mood_near", False))

    def test_a_bad_near_is_a_value_error_before_any_child_is_asked(self):
        vector = NearMoody("vector")
        be = hybrid_of(vector, writable=False)
        for bad in ("", "x" * (MAX_NEAR + 1), 3, ["x"]):
            with self.assertRaises(ValueError):
                be.by_mood("tired", 3, near=bad)
        self.assertEqual(vector.calls, [])

    def test_a_hybrid_of_a_keyword_and_a_vector_store_orders_by_similarity(self):
        server = FakeEmbeddingServer()
        self.addCleanup(server.stop)
        from feiyu_memgate import registry
        be = registry.create("backend", {"type": "hybrid", "children": [
            {"type": "sqlite", "path": ":memory:"},
            {"type": "embedding", "path": ":memory:", "url": server.url, "model": "fake-model",
             "floor": 0.0, "ceil": 1.0}]})
        self.addCleanup(be.close)
        be.put(CLOSE, ref="old", date="2026-01-01", fields=tired())
        be.put(FAR, ref="new", date="2026-04-01", fields=tired())
        self.assertIs(be.mood_near, True)
        self.assertEqual([h.ref for h in be.by_mood("tired", 5)], ["new", "old"])
        self.assertEqual([h.ref for h in be.by_mood("tired", 5, near=QUERY)], ["old", "new"])


if __name__ == "__main__":
    unittest.main()
