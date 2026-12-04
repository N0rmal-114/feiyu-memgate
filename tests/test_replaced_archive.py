"""A memory that carries the mark `superseded_by` keeps it through the forgetting archive: forgotten (swept or deleted
by name) and then restored, it comes back marked, so a restored older memory stays behind the newer one."""
import unittest

from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.backends.sqlite import SQLiteBackend
from tests.test_forgetting_engine import DAY, T0, EngineCase, date_of


class MarkedAndArchivedTests(EngineCase):
    def test_a_swept_marked_memory_comes_back_with_its_mark(self):
        store = SQLiteBackend(":memory:")
        self.addCleanup(store.close)
        store.put("old text", ref="old", date=date_of(T0 - 300 * DAY), fields={"audience": "owner"})
        store.set_fields("old", {"superseded_by": "new"})
        self.manage("private", store)
        self.engine.sweep({"private": store})
        with self.assertRaises(KeyError):
            store.record("old")
        self.assertEqual(self.archive.get("private", "old").fields["superseded_by"], "new")
        self.assertTrue(self.engine.restore("private", "old", store))
        self.assertEqual(store.record("old")["fields"], {"audience": "owner", "superseded_by": "new"})

    def test_a_memory_forgotten_by_name_comes_back_with_its_mark(self):
        store = InMemoryBackend()
        store.put("old text", ref="k", date="2026-01-01", fields={"audience": "owner"})
        store.set_fields("k", {"superseded_by": "n"})
        self.assertEqual(self.engine.forget_now("private", store, ["k"])["forgotten"], 1)
        self.assertTrue(self.engine.restore("private", "k", store))
        self.assertEqual(store.record("k")["fields"], {"audience": "owner", "superseded_by": "n"})


if __name__ == "__main__":
    unittest.main()
