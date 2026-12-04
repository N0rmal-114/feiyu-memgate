"""The store capability `dated(start, end, limit, timeout=None, ctl=None)`: the memories whose day lies in a range.

One set of checks (DatedChecks) runs against every store that offers it: sqlite, inmemory, embedding. The hybrid
store delegates to its vector child (HybridDatedTest); openviking does not offer it.
"""
import os
import tempfile
import unittest
from unittest import mock

from feiyu_memgate.backends.base import MemoryBackend
from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.backends.openviking import OpenVikingBackend
from feiyu_memgate.backends.sqlite import SQLiteBackend
from feiyu_memgate.errors import BackendError
from feiyu_memgate.model import Hit, memory_day

from tests.test_backend_embedding import EmbeddingTestBase, FakeCtl, FakeEmbeddingServer
from tests.test_backend_hybrid import hybrid_of


def ev(day):
    return {"event_date": day}


class MemoryDayTest(unittest.TestCase):
    def test_event_date_wins_when_it_is_a_real_date(self):
        self.assertEqual(memory_day("2026-03-20", {"event_date": "2026-03-02"}), "2026-03-02")

    def test_an_invalid_event_date_falls_back_to_the_date(self):
        for bad in ("2026-02-30", "garbage", "2026-3-2", "2026-03-02T10:00", "", "20260302"):
            with self.subTest(event_date=bad):
                self.assertEqual(memory_day("2026-03-20", {"event_date": bad}), "2026-03-20")

    def test_no_real_day_is_none(self):
        self.assertIsNone(memory_day(None, {}))
        self.assertIsNone(memory_day("yesterday", {"event_date": "nope"}))
        self.assertIsNone(memory_day("2026-13-01", None))
        self.assertIsNone(memory_day(None, {"event_date": 5}))
        self.assertIsNone(memory_day(20260302, {}))


class DatedChecks:
    """What every store that offers `dated` must do. A subclass gives store() (a new empty writable store, closed
    when the test ends) and, when the store can be opened read-only over the same data, read_only(store)."""

    def store(self):
        raise NotImplementedError

    def read_only(self, be):
        return None

    def filled(self):
        be = self.store()
        be.put("on the first", ref="r1", date="2026-03-01")
        be.put("on the fifth", ref="r5", date="2026-03-05")
        be.put("on the tenth", ref="r10", date="2026-03-10")
        be.put("on the eleventh", ref="r11", date="2026-03-11")
        be.put("before", ref="r0", date="2026-02-28")
        return be

    @staticmethod
    def refs(hits):
        return [h.ref for h in hits]

    def test_the_store_offers_it(self):
        self.assertTrue(callable(getattr(self.store(), "dated", None)))

    def test_both_ends_are_included(self):
        be = self.filled()
        self.assertEqual(self.refs(be.dated("2026-03-01", "2026-03-10", 10)), ["r10", "r5", "r1"])
        self.assertEqual(self.refs(be.dated("2026-03-05", "2026-03-05", 10)), ["r5"])
        self.assertEqual(self.refs(be.dated("2026-02-28", "2026-03-01", 10)), ["r1", "r0"])
        self.assertEqual(self.refs(be.dated("2026-03-06", "2026-03-09", 10)), [])

    def test_an_end_before_the_start_is_nothing(self):
        self.assertEqual(self.filled().dated("2026-03-10", "2026-03-01", 10), [])

    def test_newest_day_first(self):
        self.assertEqual(self.refs(self.filled().dated("2026-01-01", "2026-12-31", 10)), ["r11", "r10", "r5", "r1", "r0"])

    def test_a_tie_is_in_the_order_of_the_ref(self):
        be = self.store()
        for ref in ("b", "c", "a", "d"):
            be.put("text " + ref, ref=ref, date="2026-03-05")
        be.put("newer", ref="z", date="2026-03-06")
        self.assertEqual(self.refs(be.dated("2026-03-01", "2026-03-31", 10)), ["z", "a", "b", "c", "d"])

    def test_limit_cuts_the_oldest(self):
        be = self.filled()
        self.assertEqual(self.refs(be.dated("2026-01-01", "2026-12-31", 2)), ["r11", "r10"])
        self.assertEqual(self.refs(be.dated("2026-01-01", "2026-12-31", 1)), ["r11"])
        self.assertEqual(len(be.dated("2026-01-01", "2026-12-31", 50)), 5)

    def test_limit_is_one_to_fifty(self):
        be = self.filled()
        for bad in (0, -1, 51, 1.5, None, True, "3"):
            with self.subTest(limit=bad), self.assertRaises(ValueError):
                be.dated("2026-01-01", "2026-12-31", bad)

    def test_the_days_must_be_real_iso_days(self):
        be = self.filled()
        for start, end in (("2026-3-1", "2026-03-10"), ("2026-03-01", "2026-02-30"), ("x", "2026-03-10"),
                           ("2026-03-01", None), (None, "2026-03-10"), ("2026-03-01T00:00", "2026-03-10"), (20260301, "2026-03-10")):
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                be.dated(start, end, 5)

    def test_event_date_wins_over_date(self):
        be = self.store()
        be.put("said late, about early March", ref="e", date="2026-03-20", fields=ev("2026-03-02"))
        self.assertEqual(self.refs(be.dated("2026-03-01", "2026-03-05", 5)), ["e"])
        self.assertEqual(self.refs(be.dated("2026-03-15", "2026-03-25", 5)), [])

    def test_an_invalid_event_date_falls_back_to_the_date(self):
        be = self.store()
        be.put("a", ref="a", date="2026-03-02", fields=ev("2026-02-30"))
        be.put("b", ref="b", date="2026-03-03", fields=ev("garbage"))
        be.put("c", ref="c", date="2026-03-04", fields=ev("2026-03-04T10:00"))
        self.assertEqual(self.refs(be.dated("2026-03-01", "2026-03-31", 5)), ["c", "b", "a"])
        self.assertEqual(self.refs(be.dated("2026-02-28", "2026-02-28", 5)), [])

    def test_a_memory_with_an_event_date_and_no_date_is_listed_with_no_date(self):
        be = self.store()
        be.put("only an event date", ref="e", fields=ev("2026-03-02"))
        hits = be.dated("2026-03-01", "2026-03-05", 5)
        self.assertEqual(self.refs(hits), ["e"])
        self.assertIsNone(hits[0].date)

    def test_a_memory_with_no_day_is_never_returned(self):
        be = self.store()
        be.put("no date at all", ref="n")
        be.put("a date that is not one", ref="w", date="last tuesday")
        be.put("two bad ones", ref="x", date="2026-02-30", fields=ev("also bad"))
        be.put("a datetime in the date column", ref="t", date="2026-03-02T10:00:00")
        be.put("a good one", ref="g", date="2026-03-02")
        self.assertEqual(self.refs(be.dated("1900-01-01", "2199-12-31", 50)), ["g"])

    def test_the_hit_has_ref_text_date_fields_a_zero_score_and_no_similarity(self):
        be = self.store()
        be.put("text of it", ref="m", date="2026-03-20", fields={"event_date": "2026-03-02", "speaker": "owner", "kind": "fact"})
        (hit,) = be.dated("2026-03-01", "2026-03-05", 5)
        self.assertIsInstance(hit, Hit)
        self.assertEqual((hit.ref, hit.text, hit.date), ("m", "text of it", "2026-03-20"))
        self.assertEqual(hit.fields, {"event_date": "2026-03-02", "speaker": "owner", "kind": "fact"})
        self.assertEqual(hit.score, 0.0)
        self.assertEqual(hit.meta, {})

    def test_a_memory_without_fields_has_empty_fields(self):
        be = self.store()
        be.put("plain", ref="p", date="2026-03-02")
        self.assertEqual(be.dated("2026-03-01", "2026-03-05", 5)[0].fields, {})

    def test_an_empty_store_gives_nothing(self):
        self.assertEqual(self.store().dated("2026-03-01", "2026-03-05", 5), [])

    def test_deleted_and_replaced_memories_follow(self):
        be = self.filled()
        be.delete("r5")
        be.put("moved", ref="r1", date="2026-04-01")
        self.assertEqual(self.refs(be.dated("2026-03-01", "2026-03-31", 10)), ["r11", "r10"])
        self.assertEqual(self.refs(be.dated("2026-04-01", "2026-04-01", 10)), ["r1"])

    def test_a_read_only_store_answers(self):
        be = self.filled()
        ro = self.read_only(be)
        if ro is None:
            self.skipTest("this store has no read-only form over the same data")
        self.assertEqual(self.refs(ro.dated("2026-03-01", "2026-03-10", 10)), ["r10", "r5", "r1"])
        with self.assertRaises(PermissionError):
            ro.put("x", ref="x", date="2026-03-02")

    def test_a_cancelled_call_raises_instead_of_answering_partly(self):
        be = self.filled()
        ctl = FakeCtl()
        ctl.cancelled = True
        try:
            hits = be.dated("2026-03-01", "2026-03-10", 10, ctl=ctl)
        except BackendError:
            return
        # a store that does no slow work may simply answer: then it must answer in full
        self.assertEqual(self.refs(hits), ["r10", "r5", "r1"])

    def test_every_day_of_a_year_boundary_and_a_leap_day(self):
        be = self.store()
        be.put("new year's eve", ref="a", date="2025-12-31")
        be.put("new year", ref="b", date="2026-01-01")
        be.put("leap day", ref="c", date="2024-02-29")
        self.assertEqual(self.refs(be.dated("2025-12-31", "2026-01-01", 5)), ["b", "a"])
        self.assertEqual(self.refs(be.dated("2024-02-29", "2024-02-29", 5)), ["c"])
        self.assertEqual(self.refs(be.dated("2024-03-01", "2025-12-30", 5)), [])


class InMemoryDatedTest(DatedChecks, unittest.TestCase):
    def store(self):
        return InMemoryBackend()

    def read_only(self, be):
        be.writable = False
        return be


class SQLiteDatedTest(DatedChecks, unittest.TestCase):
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

    def test_it_is_one_query_over_the_day_columns_and_never_reads_the_texts_by_term(self):
        be = SQLiteBackend(":memory:")
        self.addCleanup(be.close)
        be.put("one", ref="a", date="2026-03-02")
        be.put("two", ref="b", date="2026-03-03", fields={"event_date": "2026-03-04"})
        statements = []
        be._db.set_trace_callback(statements.append)
        try:
            be.dated("2026-03-01", "2026-03-31", 5)
        finally:
            be._db.set_trace_callback(None)
        selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
        self.assertEqual(len(selects), 1)
        self.assertNotIn("terms", selects[0])
        self.assertNotIn("LIKE", selects[0].upper())

    def test_a_read_only_store_made_before_the_fields_existed_uses_the_date(self):
        import sqlite3
        db = sqlite3.connect(self.path)
        db.executescript("""CREATE TABLE memories (ref TEXT PRIMARY KEY, text TEXT NOT NULL, created_at INTEGER NOT NULL,
                            date TEXT);
                            CREATE TABLE info (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                            INSERT INTO memories VALUES ('old', 'an old memory', 1, '2026-03-02');
                            INSERT INTO memories VALUES ('none', 'no date', 1, NULL);""")
        db.commit()
        db.close()
        ro = SQLiteBackend(self.path, writable=False)
        self.addCleanup(ro.close)
        self.assertEqual(self.refs(ro.dated("2026-03-01", "2026-03-05", 5)), ["old"])
        self.assertEqual(ro.dated("2026-03-01", "2026-03-05", 5)[0].fields, {})

    def test_a_closed_store_raises_backend_error(self):
        be = self.filled()
        be.close()
        with self.assertRaises(BackendError):
            be.dated("2026-03-01", "2026-03-10", 5)

    def test_an_out_of_time_call_raises_backend_error(self):
        be = self.filled()
        with self.assertRaises(BackendError):
            be.dated("2026-03-01", "2026-03-10", 5, timeout=0.0)

    def test_no_time_at_all_is_out_of_time_even_when_the_clock_has_not_moved(self):
        # Before Python 3.13 the monotonic clock on Windows moves in steps of about 16 ms, so "now" can still
        # equal the deadline when the call starts. A budget of zero is out of time whatever the clock says.
        be = self.filled()
        with mock.patch("feiyu_memgate.backends._sqlfile.time.monotonic", return_value=1000.0):
            with self.assertRaises(BackendError):
                be.dated("2026-03-01", "2026-03-10", 5, timeout=0.0)
            with self.assertRaises(BackendError):
                be.dated("2026-03-01", "2026-03-10", 5, timeout=-1)
            self.assertEqual(len(be.dated("2026-03-01", "2026-03-10", 5, timeout=5.0)),
                             len(be.dated("2026-03-01", "2026-03-10", 5)))


class EmbeddingDatedTest(EmbeddingTestBase, DatedChecks):
    def store(self):
        return self.open()

    def read_only(self, be):
        be.close()
        return self.open(writable=False)

    def test_no_embeddings_request_is_made(self):
        be = self.filled()
        before = len(self.server.requests) if hasattr(self.server, "requests") else None
        be.dated("2026-03-01", "2026-03-10", 5)
        if before is not None:
            self.assertEqual(len(self.server.requests), before)

    def test_a_closed_store_raises_backend_error(self):
        be = self.filled()
        be.close()
        with self.assertRaises(BackendError):
            be.dated("2026-03-01", "2026-03-10", 5)


class OpenVikingDatedTest(unittest.TestCase):
    def test_the_store_does_not_offer_it(self):
        self.assertFalse(hasattr(OpenVikingBackend, "dated"))


class Datable(MemoryBackend):
    """A child that offers `dated` and records how it was called."""

    def __init__(self, cue_search=None, fail=False):
        self.cue_search = cue_search
        self.fail = fail
        self.calls = []

    def find(self, query, limit, timeout=None, ctl=None):
        return []

    def search_by_cues(self, on):
        pass

    def dated(self, start, end, limit, timeout=None, ctl=None):
        self.calls.append((start, end, limit, timeout, ctl))
        if self.fail:
            raise BackendError("boom")
        return [Hit(ref="from-" + str(self.cue_search), score=0.0, text="t", date=start)]


class Plain(MemoryBackend):
    """A child with no `dated`."""

    def find(self, query, limit, timeout=None, ctl=None):
        return []


class HybridDatedTest(unittest.TestCase):
    def test_it_asks_the_vector_child(self):
        keyword, vector = Datable("keyword"), Datable("vector")
        be = hybrid_of(keyword, vector, writable=False)
        hits = be.dated("2026-03-01", "2026-03-05", 3)
        self.assertEqual([h.ref for h in hits], ["from-vector"])
        self.assertEqual(len(vector.calls), 1)
        self.assertEqual(keyword.calls, [])
        self.assertEqual(vector.calls[0][:3], ("2026-03-01", "2026-03-05", 3))

    def test_with_no_vector_child_the_first_child_that_offers_it_answers(self):
        plain, first, second = Plain(), Datable("keyword"), Datable("other")
        be = hybrid_of(plain, first, second, writable=False)
        self.assertEqual([h.ref for h in be.dated("2026-03-01", "2026-03-05", 3)], ["from-keyword"])
        self.assertEqual(second.calls, [])

    def test_the_timeout_and_the_control_object_go_through(self):
        vector = Datable("vector")
        be = hybrid_of(Plain(), vector, writable=False)
        ctl = FakeCtl()
        be.dated("2026-03-01", "2026-03-05", 3, timeout=1.5, ctl=ctl)
        self.assertEqual(vector.calls[0][3], 1.5)
        self.assertIs(vector.calls[0][4], ctl)

    def test_a_child_that_fails_makes_it_fail(self):
        be = hybrid_of(Datable("vector", fail=True), writable=False)
        with self.assertRaises(BackendError):
            be.dated("2026-03-01", "2026-03-05", 3)

    def test_without_a_child_that_offers_it_the_hybrid_does_not_either(self):
        be = hybrid_of(Plain(), Plain(), writable=False)
        self.assertFalse(hasattr(be, "dated"))
        self.assertIsNone(getattr(be, "dated", None))

    def test_a_hybrid_of_a_keyword_and_a_vector_store_lists_by_day(self):
        server = FakeEmbeddingServer()
        self.addCleanup(server.stop)
        from feiyu_memgate import registry
        be = registry.create("backend", {"type": "hybrid", "children": [
            {"type": "sqlite", "path": ":memory:"},
            {"type": "embedding", "path": ":memory:", "url": server.url, "model": "fake-model"}]})
        self.addCleanup(be.close)
        be.put("in March", ref="m", date="2026-03-05")
        be.put("in April", ref="a", date="2026-04-05", fields={"event_date": "2026-03-06"})
        self.assertEqual([h.ref for h in be.dated("2026-03-01", "2026-03-31", 5)], ["a", "m"])


if __name__ == "__main__":
    unittest.main()
