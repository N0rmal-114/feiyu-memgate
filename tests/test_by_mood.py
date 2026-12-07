"""The record field `mood` and the store capability `by_mood(mood, limit, timeout=None, ctl=None)`.

One set of checks (ByMoodChecks) runs against every store that offers it: sqlite, inmemory, embedding. The hybrid
store delegates to its vector child (HybridByMoodTest); openviking does not offer it.
"""
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from feiyu_memgate import model
from feiyu_memgate.backends import _sqlfile
from feiyu_memgate.backends.base import MemoryBackend
from feiyu_memgate.backends.embedding import EmbeddingBackend
from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.backends.openviking import OpenVikingBackend
from feiyu_memgate.backends.sqlite import SQLiteBackend
from feiyu_memgate.errors import BackendError
from feiyu_memgate.model import FIELDS, MOODS, REQUEST_FIELDS, Hit, valid_mood, valid_request_field

from tests.test_backend_embedding import EmbeddingTestBase, FakeCtl, FakeEmbeddingServer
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


class InMemoryByMoodTest(ByMoodChecks, unittest.TestCase):
    cancel_raises = False  # the in-memory store does not use `ctl`

    def store(self):
        return InMemoryBackend()

    def read_only(self, be):
        be.writable = False
        return be


class SQLiteByMoodTest(ByMoodChecks, unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
