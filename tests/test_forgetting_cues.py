"""A forgotten memory keeps its recall cues in the archive, and `restore` gives them back.

Before this the archive held the text, the date and the record fields only: a memory that was swept (or deleted
by `memories delete`) and then restored came back without the cues it had been found by."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from feiyu_memgate.backends.inmemory import InMemoryBackend
from feiyu_memgate.backends.sqlite import SQLiteBackend
from feiyu_memgate.forgetting.archive import Archive
from tests.test_forgetting_engine import DAY, T0, EngineCase, FakeStore, date_of

OLD_SCHEMA = """
CREATE TABLE archive (
    store TEXT NOT NULL, ref TEXT NOT NULL, text TEXT NOT NULL, date TEXT, uses INTEGER NOT NULL DEFAULT 0,
    forgotten_at REAL NOT NULL, expires_at REAL NOT NULL, fields TEXT, PRIMARY KEY (store, ref))
"""


class ArchiveCuesTests(unittest.TestCase):
    def setUp(self):
        self.archive = Archive(":memory:")
        self.addCleanup(self.archive.close)

    def test_cues_are_kept_in_their_order(self):
        self.archive.add("s", "r", "text", "2026-01-01", 0, 1.0, 2.0, cues=["hot weather", "after work"])
        self.assertEqual(self.archive.get("s", "r").cues, ["hot weather", "after work"])

    def test_a_memory_without_cues_has_an_empty_list(self):
        self.archive.add("s", "r", "text", "2026-01-01", 0, 1.0, 2.0)
        self.assertEqual(self.archive.get("s", "r").cues, [])
        self.archive.add("s", "q", "text", None, 0, 1.0, 2.0, fields={"kind": "event"}, cues=[])
        self.assertEqual(self.archive.get("s", "q").cues, [])
        self.assertEqual(self.archive.get("s", "q").fields, {"kind": "event"})

    def test_the_listing_carries_no_cues(self):
        self.archive.add("s", "r", "text", None, 0, 1.0, 2.0, cues=["a cue"])
        listed = self.archive.list()
        self.assertEqual([(r.ref, r.text, r.cues) for r in listed], [("r", None, [])])

    def test_a_file_from_before_the_column_gets_it_and_keeps_its_rows(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "archive.db"
            db = sqlite3.connect(str(path))
            db.execute(OLD_SCHEMA)
            db.execute("INSERT INTO archive VALUES ('s', 'old', 'old text', NULL, 3, 1.0, 2.0, '{\"kind\": \"event\"}')")
            db.commit()
            db.close()
            archive = Archive(path)
            try:
                old = archive.get("s", "old")
                self.assertEqual((old.text, old.uses, old.fields, old.cues), ("old text", 3, {"kind": "event"}, []))
                archive.add("s", "new", "new text", None, 0, 1.0, 2.0, cues=["a cue"])
                self.assertEqual(archive.get("s", "new").cues, ["a cue"])
            finally:
                archive.close()


class ForgetAndRestoreCuesTests(EngineCase):
    def test_a_swept_memory_comes_back_with_its_cues(self):
        store = SQLiteBackend(":memory:")
        self.addCleanup(store.close)
        store.put("old text", ref="old", date=date_of(T0 - 300 * DAY), fields={"audience": "owner"},
                  cues=["hot weather", "after work"])
        self.manage("private", store)
        self.engine.sweep({"private": store})
        with self.assertRaises(KeyError):
            store.record("old")
        self.assertEqual(self.archive.get("private", "old").cues, ["hot weather", "after work"])
        self.assertTrue(self.engine.restore("private", "old", store))
        self.assertEqual(store.record("old")["cues"], ["hot weather", "after work"])

    def test_a_memory_forgotten_by_name_comes_back_with_its_cues_and_is_found_by_them_again(self):
        store = InMemoryBackend()
        store.put("the owner loves ice cream", ref="k", date="2026-01-01", fields={"audience": "owner"},
                  cues=["sweltering afternoon"])
        self.assertEqual([hit.ref for hit in store.find("sweltering afternoon", 5)], ["k"])
        self.assertEqual(self.engine.forget_now("private", store, ["k"])["forgotten"], 1)
        self.assertEqual(store.find("sweltering afternoon", 5), [])
        self.assertTrue(self.engine.restore("private", "k", store))
        self.assertEqual(store.record("k")["cues"], ["sweltering afternoon"])
        self.assertEqual([hit.ref for hit in store.find("sweltering afternoon", 5)], ["k"])

    def test_a_memory_without_cues_is_archived_and_restored_as_before(self):
        store = SQLiteBackend(":memory:")
        self.addCleanup(store.close)
        store.put("plain text", ref="p", date="2026-01-01", fields={"audience": "owner"})
        self.engine.forget_now("private", store, ["p"])
        self.assertEqual(self.archive.get("private", "p").cues, [])
        self.assertTrue(self.engine.restore("private", "p", store))
        self.assertNotIn("cues", store.record("p"))

    def test_a_store_that_keeps_no_cues_is_restored_without_them(self):
        self.archive.add("private", "x", "x text", None, 0, T0, T0 + DAY, cues=["a cue"])
        store = FakeStore({})
        self.assertTrue(self.engine.restore("private", "x", store))
        self.assertEqual(store.items["x"][0], "x text")


if __name__ == "__main__":
    unittest.main()
